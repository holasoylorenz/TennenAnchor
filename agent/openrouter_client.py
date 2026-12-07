"""
OpenRouter API Client for TennenAnchor.
Provides structured, method-style invocations without multi-turn token bloat.
Supports strict JSON outputs, token & cost tracking, and model selection.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.request

logger = logging.getLogger("tennenanchor.openrouter")

# Default model: Ultra-fast, high intelligence, first-class JSON schema adherence, <$0.10/M tokens
DEFAULT_MODEL = "google/gemini-2.5-flash"
OPENROUTER_API_URL = "https://openrouter.ai/api/v1/chat/completions"
OPENROUTER_DECISIONS_URL = "https://openrouter.ai/api/alpha/decisions"
JEV_MODEL = "~typesafe/jev-latest"

# Canonical EDA Circuit Synthesis Planner prompt shared by OpenRouterClient and LocalLlamaClient
EDA_PLANNER_SYSTEM_PROMPT = (
    "You are an expert EDA Circuit Synthesis Planner for TennenAnchor.\n"
    "Given a user's request, extract the target circuit topology, component parameters, "
    "and execution strategy.\n"
    "Supported circuit_type values and exact parameters:\n"
    "- 'sallen_key_hpf' (high-pass filter: r_kohm, c_nf, fc_khz, q)\n"
    "- 'bandpass_filter' (MFB bandpass: f0_khz, q, gain)\n"
    "- 'rc_filter' (low-pass filter: r_kohm, c_nf, ac_mag)\n"
    "- 'buck_boost' (inverting converter: vin_v, duty_cycle, f_sw_khz, l_uh, c_uf, r_load_ohm, t_sim_ms)\n"
    "- 'cmos_ota' (differential OTA: cc_pf, target_gbw_mhz, cl_pf, ibias_ua, vdd_v)\n"
    "- 'small_signal_ota' (Miller OTA: gm1_mho, r1_ohm, c1_pf, cc_pf, gm2_mho, r2_ohm, cl_pf)\n"
    "- 'voltage_reference' (Zener reference: vin_v, vref_v)\n"
    "- 'bjt_amplifier' (common-emitter amplifier: vcc_v, r_c_kohm, r_e_ohm)\n"
    "- 'hierarchical_filter' (modular subcircuit filter: r_in_k, r_fb_k, c_fb_pf)\n"
    "- 'pipelined_adc' (3-level hierarchical 5-bit 3x 1.5-bit/stage + 2-bit flash pipelined ADC: f_clk_khz, f_sig_khz, v_amp, v_ref)\n\n"
    "Return a strictly valid JSON object matching this schema:\n"
    "{\n"
    '  "circuit_type": "<circuit_type>",\n'
    '  "params": { "<key>": <numeric_value> },\n'
    '  "output_path": "outputs/<name>.asc",\n'
    '  "run_simulation": true,\n'
    '  "plot_trace": "V(vout)",\n'
    '  "reasoning": "<short 1-sentence design rationale>"\n'
    "}"
)


def parse_llm_json(raw_content: str) -> Dict[str, Any]:
    """Strips optional Markdown code fences and parses a JSON object from LLM text output."""
    content = (raw_content or "{}").strip()
    if content.startswith("```"):
        lines = content.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        content = "\n".join(lines).strip()
    try:
        return json.loads(content)
    except json.JSONDecodeError:
        match = re.search(r"(\{.*\})", content, re.DOTALL)
        if match:
            return json.loads(match.group(1))
        raise

# Approximate pricing per 1M tokens (USD) for cost tracking
MODEL_PRICING_ESTIMATES = {
    "google/gemini-2.5-flash": {"prompt": 0.075, "completion": 0.30},
    "google/gemini-flash-1.5": {"prompt": 0.075, "completion": 0.30},
    "deepseek/deepseek-chat": {"prompt": 0.14, "completion": 0.28},
    "deepseek/deepseek-v3": {"prompt": 0.14, "completion": 0.28},
    "anthropic/claude-3.5-haiku": {"prompt": 0.80, "completion": 4.00},
    "anthropic/claude-3.7-sonnet": {"prompt": 3.00, "completion": 15.00},
}


def load_api_key_from_env_or_file() -> Optional[str]:
    """Finds OPENROUTER_API_KEY from environment or local .env file."""
    key = os.environ.get("OPENROUTER_API_KEY")
    if key and key.strip():
        return key.strip()

    # Check .env in repository root
    repo_root = Path(__file__).resolve().parent.parent
    env_file = repo_root / ".env"
    if env_file.exists():
        try:
            for line in env_file.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if line.startswith("OPENROUTER_API_KEY="):
                    val = line.split("=", 1)[1].strip().strip('"').strip("'")
                    if val:
                        return val
        except Exception:
            pass

    return None


class OpenRouterClient:
    """
    Lean, method-driven OpenRouter client.
    Invokes models as isolated, single-pass decision methods rather than open-ended tool loops.
    """

    def __init__(
        self,
        api_key: Optional[str] = None,
        model: Optional[str] = None,
        timeout_sec: float = 30.0,
    ) -> None:
        if api_key is None:
            self.api_key = load_api_key_from_env_or_file()
        else:
            self.api_key = api_key
        self.model = model or os.environ.get("OPENROUTER_MODEL") or DEFAULT_MODEL
        self.timeout_sec = timeout_sec
        self.total_prompt_tokens = 0
        self.total_completion_tokens = 0
        self.last_usage: Dict[str, Any] = {}

    def is_configured(self) -> bool:
        """Returns True if an API key is available."""
        return bool(self.api_key and len(self.api_key) > 5)

    def _call(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.0,
        response_format: Optional[Dict[str, Any]] = None,
        max_tokens: int = 1024,
    ) -> Dict[str, Any]:
        """Performs a single HTTPS POST request to OpenRouter."""
        if not self.is_configured():
            raise ValueError(
                "OPENROUTER_API_KEY is not set. Please set the environment variable "
                "or place OPENROUTER_API_KEY=sk-or-v1-... in your .env file."
            )

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/holasoylorenz/TennenAnchor",
            "X-Title": "TennenAnchor EDA Automation",
        }

        payload: Dict[str, Any] = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }

        if response_format:
            payload["response_format"] = response_format

        data_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(OPENROUTER_API_URL, data=data_bytes, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                raw_response = resp.read().decode("utf-8")
                res = json.loads(raw_response)
        except urllib.error.HTTPError as e:
            err_msg = e.read().decode("utf-8", errors="replace")
            logger.error("OpenRouter HTTP Error %d: %s", e.code, err_msg)
            raise RuntimeError(f"OpenRouter API error ({e.code}): {err_msg}") from e
        except Exception as e:
            logger.error("OpenRouter request failed: %s", e)
            raise RuntimeError(f"Failed to connect to OpenRouter: {e}") from e

        usage = res.get("usage", {})
        prompt_tok = usage.get("prompt_tokens", 0)
        compl_tok = usage.get("completion_tokens", 0)
        self.total_prompt_tokens += prompt_tok
        self.total_completion_tokens += compl_tok

        rates = MODEL_PRICING_ESTIMATES.get(self.model, {"prompt": 0.10, "completion": 0.30})
        cost = (prompt_tok * rates["prompt"] + compl_tok * rates["completion"]) / 1_000_000.0

        self.last_usage = {
            "model": self.model,
            "prompt_tokens": prompt_tok,
            "completion_tokens": compl_tok,
            "total_tokens": prompt_tok + compl_tok,
            "estimated_cost_usd": round(cost, 6),
        }

        choices = res.get("choices", [])
        if not choices:
            raise RuntimeError("OpenRouter returned no choices.")

        return choices[0].get("message", {})

    def plan_eda_goal(self, user_prompt: str) -> Dict[str, Any]:
        """
        Method-Style Invocation: Maps natural language user requests directly
        into a typed circuit synthesis and execution plan in a single turn (~300 tokens).
        """
        messages = [
            {"role": "system", "content": EDA_PLANNER_SYSTEM_PROMPT},
            {"role": "user", "content": user_prompt},
        ]

        resp = self._call(
            messages=messages,
            temperature=0.0,
            response_format={"type": "json_object"},
            max_tokens=512,
        )

        content = resp.get("content", "{}")
        try:
            return parse_llm_json(content)
        except json.JSONDecodeError as e:
            logger.error("Failed to parse JSON from OpenRouter response: %s", content)
            raise ValueError(f"Invalid JSON received from OpenRouter: {e}") from e

    def call_jev(
        self,
        state: Dict[str, Any],
        questions: Dict[str, Any],
        model: str = JEV_MODEL,
    ) -> Dict[str, Any]:
        """
        Direct invocation of TypeSafe Jev via OpenRouter's decisions endpoint.
        Returns typed answers with calibrated RLCD probabilities in a single forward pass.
        Cost: $0.042/M tokens, $0 output tokens.
        """
        if not self.is_configured():
            raise ValueError("OPENROUTER_API_KEY is not configured.")

        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://github.com/holasoylorenz/TennenAnchor",
            "X-Title": "TennenAnchor EDA Automation",
        }

        payload = {
            "model": model,
            "state": state,
            "questions": questions,
        }

        data_bytes = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(OPENROUTER_DECISIONS_URL, data=data_bytes, headers=headers, method="POST")

        try:
            with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
                res = json.loads(resp.read().decode("utf-8"))
        except Exception as e:
            logger.warning("Jev decisions API call failed: %s", e)
            raise

        usage = res.get("usage", {})
        cost = usage.get("cost", 0.0)
        self.last_usage = {
            "model": res.get("model", model),
            "prompt_tokens": usage.get("input_tokens", 0),
            "completion_tokens": usage.get("output_tokens", 0),
            "total_tokens": usage.get("input_tokens", 0) + usage.get("output_tokens", 0),
            "estimated_cost_usd": round(cost, 6),
        }
        return res

    def decide_action_and_stopping(
        self,
        state: Dict[str, Any],
        choices: Dict[str, str],
        goal_description: str,
        choice_instructions: str = "Select the best candidate action to achieve the goal",
    ) -> Dict[str, Any]:
        """
        Bundles choice selection (choice) and stopping verification (noul) into a single 80ms forward pass.
        Returns:
            {
                "choice": str,
                "confidence": float,
                "probabilities": dict,
                "is_goal_reached": bool,
                "cost_usd": float,
            }
        """
        questions = {
            "is_goal_reached": {
                "type": "noul",
                "instructions": f"Has the goal been completely reached? Goal: {goal_description}",
            },
            "selected_action": {
                "type": "choice",
                "instructions": choice_instructions,
                "criteria": choices,
            },
        }
        res = self.call_jev(state=state, questions=questions)
        answers = res.get("answers", {})
        noul_ans = answers.get("is_goal_reached", {})
        choice_ans = answers.get("selected_action", {})

        return {
            "choice": choice_ans.get("choice") or (list(choices.keys())[0] if choices else None),
            "confidence": choice_ans.get("confidence", 1.0),
            "probabilities": choice_ans.get("probabilities", {}),
            "is_goal_reached": bool(noul_ans.get("answer", False)),
            "cost_usd": res.get("usage", {}).get("cost", 0.0),
        }

    def classify_ui_state(
        self,
        window_name: str,
        controls: List[str],
        possible_states: Dict[str, str],
    ) -> Dict[str, Any]:
        """
        Uses TypeSafe Jev (RLCD) to classify the active UI state with calibrated probabilities.
        """
        state_payload = {
            "window": window_name,
            "controls": controls[:20],
        }
        questions = {
            "state": {
                "type": "choice",
                "instructions": "Which UI state is the active application currently in?",
                "criteria": possible_states,
            }
        }
        try:
            res = self.call_jev(state_payload, questions)
            ans = res.get("answers", {}).get("state", {})
            return {
                "state": ans.get("choice"),
                "confidence": ans.get("confidence", 1.0),
                "probabilities": ans.get("probabilities", {}),
                "model": res.get("model", JEV_MODEL),
                "cost": res.get("usage", {}).get("cost", 0.0),
            }
        except Exception as e:
            logger.warning("Jev state classification fallback: %s", e)
            fallback_state = next(iter(possible_states.keys()), None)
            return {"state": fallback_state, "confidence": 0.5, "probabilities": {}}

    def triage_failure(
        self,
        step_name: str,
        error_context: str,
        available_options: List[str],
    ) -> Dict[str, Any]:
        """
        Uses TypeSafe Jev to triage unexpected errors with calibrated confidence scores.
        Falls back to standard JSON completion if Jev decisions endpoint is unavailable.
        """
        # Primary: Fast, calibrated decision via TypeSafe Jev (~100ms, $0.00001)
        try:
            state_payload = {
                "failed_step": step_name,
                "error_context": error_context,
            }
            questions = {
                "action": {
                    "type": "choice",
                    "instructions": f"Choose the optimal recovery action after failure in step '{step_name}'.",
                    "criteria": {opt: f"Execute recovery strategy: {opt}" for opt in available_options},
                }
            }
            res = self.call_jev(state_payload, questions)
            ans = res.get("answers", {}).get("action", {})
            choice = ans.get("choice")
            if choice in available_options:
                return {
                    "selected_action": choice,
                    "confidence": ans.get("confidence", 0.9),
                    "probabilities": ans.get("probabilities", {}),
                    "model": res.get("model", JEV_MODEL),
                }
        except Exception as e:
            logger.info("Jev decisions endpoint unavailable, using standard LLM fallback: %s", e)

        # Fallback: Chat completion JSON
        system_prompt = (
            "You are an automated desktop recovery triage engine.\n"
            "A step in the automation pipeline encountered an unexpected state or error.\n"
            "Choose the optimal recovery action from the available options.\n"
            "Return JSON: {\"selected_action\": \"<choice>\", \"confidence\": <0.0-1.0>, \"rationale\": \"...\"}"
        )

        prompt_body = (
            f"Step: {step_name}\n"
            f"Error / UI Context:\n{error_context}\n"
            f"Available Options: {json.dumps(available_options)}"
        )

        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": prompt_body},
        ]

        resp = self._call(
            messages=messages,
            temperature=0.0,
            response_format={"type": "json_object"},
            max_tokens=256,
        )

        content = resp.get("content", "{}")
        try:
            return parse_llm_json(content)
        except json.JSONDecodeError:
            return {
                "selected_action": available_options[0] if available_options else "abort",
                "confidence": 0.5,
                "rationale": "Fallback due to parse error",
            }
