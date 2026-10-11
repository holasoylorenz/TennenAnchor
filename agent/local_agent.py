"""
Interactive Local Agent for TennenAnchor.
Bridges local llama-server models (Gemma 2 2B / Llama 3.2 3B) directly to TennenAnchor
via the structured single-pass Method Orchestrator pattern (0 token bloat, resident VRAM execution).
"""

from __future__ import annotations

import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.request

HARNESS_ROOT = Path(__file__).resolve().parent.parent
if str(HARNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT))

from agent.orchestrator import MethodOrchestrator

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("local_agent")

DEFAULT_SERVER_URL = "http://127.0.0.1:8080/v1/chat/completions"


class LocalLlamaClient:
    """
    Local llama-server client implementing the Method-Style invocation interface.
    Operates at $0.00 token cost with resident VRAM execution.
    """

    def __init__(
        self,
        api_url: str = DEFAULT_SERVER_URL,
        model: Optional[str] = None,
        timeout_sec: float = 60.0,
    ) -> None:
        self.api_url = api_url
        self.model = model or "local-model"
        self.timeout_sec = timeout_sec
        self.last_usage: Dict[str, Any] = {}

    def is_configured(self) -> bool:
        """Returns True if local llama-server is reachable."""
        models_url = self.api_url.replace("/chat/completions", "/models")
        try:
            req = urllib.request.Request(models_url, headers={"User-Agent": "TennenAnchor/1.0"})
            with urllib.request.urlopen(req, timeout=2) as resp:
                return resp.status == 200
        except Exception:
            return False

    def call(
        self,
        messages: List[Dict[str, str]],
        temperature: float = 0.1,
        response_format: Optional[Dict[str, Any]] = None,
        max_tokens: int = 512,
    ) -> Dict[str, Any]:
        """Queries local llama-server over standard OpenAI-compatible API."""
        payload: Dict[str, Any] = {
            "messages": messages,
            "temperature": temperature,
            "max_tokens": max_tokens,
        }
        if response_format:
            payload["response_format"] = response_format

        data = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            self.api_url,
            data=data,
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=self.timeout_sec) as resp:
            res = json.loads(resp.read().decode("utf-8"))

        usage = res.get("usage", {})
        prompt_tok = usage.get("prompt_tokens", 0)
        compl_tok = usage.get("completion_tokens", 0)
        self.last_usage = {
            "model": self.model,
            "prompt_tokens": prompt_tok,
            "completion_tokens": compl_tok,
            "total_tokens": prompt_tok + compl_tok,
            "estimated_cost_usd": 0.0,
        }

        choices = res.get("choices", [])
        if not choices:
            raise RuntimeError("llama-server returned no choices.")
        return choices[0].get("message", {})

    def plan_eda_goal(self, user_prompt: str) -> Dict[str, Any]:
        """Single-pass circuit planning using resident local model weights."""
        system_prompt = (
            "You are an expert EDA Circuit Synthesis Planner for TennenAnchor.\n"
            "Given a user's request, extract the target circuit topology, component parameters, "
            "and execution strategy.\n"
            "Supported circuit_type values:\n"
            "- 'sallen_key_hpf' (high-pass filter: r1_kohm, r2_kohm, c1_nf, c2_nf)\n"
            "- 'bandpass_filter' (bandpass: r1_kohm, r2_kohm, c1_nf, c2_nf)\n"
            "- 'rc_filter' (low-pass filter: r_kohm, c_nf)\n"
            "- 'buck_boost' (inverting converter: r_load_ohm, ind_uh, c_out_uf, v_in, duty_cycle)\n"
            "- 'cmos_ota' (differential OTA: w_diff_um, l_diff_um, w_mirror_um, l_mirror_um, i_bias_ua)\n"
            "- 'small_signal_ota' (Miller OTA: r_load_kohm, c_load_pf, c_comp_pf)\n"
            "- 'voltage_reference' (bandgap/Zener reference)\n"
            "- 'bjt_amplifier' (common-emitter amplifier)\n"
            "- 'hierarchical_filter' (modular subcircuit filter)\n\n"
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
        messages = [
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_prompt},
        ]
        resp = self.call(
            messages=messages,
            temperature=0.1,
            response_format={"type": "json_object"},
            max_tokens=512,
        )
        content = resp.get("content", "{}").strip()
        if content.startswith("```"):
            lines = content.splitlines()
            if lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip() == "```":
                lines = lines[:-1]
            content = "\n".join(lines).strip()
        try:
            return json.loads(content)
        except json.JSONDecodeError:
            m = re.search(r"(\{.*\})", content, re.DOTALL)
            if m:
                return json.loads(m.group(1))
            raise


class LocalMCPAgent:
    """Turn-by-turn agent executing autonomous desktop actions via local llama-server."""

    def __init__(self, api_url: str = DEFAULT_SERVER_URL):
        self.api_url = api_url
        self.client = LocalLlamaClient(api_url=api_url)
        self.orchestrator = MethodOrchestrator(client=self.client)
        self.system_prompt = (
            "You are TennenAnchor Local Agent, an autonomous desktop assistant running on Windows.\n"
            "You have direct access to desktop automation recipes for circuit design, DRC verification, and LTspice."
        )

    def check_connection(self) -> str:
        """Verifies connection to llama-server and returns the loaded model name."""
        models_url = self.api_url.replace("/chat/completions", "/models")
        try:
            req = urllib.request.Request(models_url, headers={"User-Agent": "TennenAnchor/1.0"})
            with urllib.request.urlopen(req, timeout=3) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                models = data.get("data", []) or data.get("models", [])
                if models:
                    name = models[0].get("id") or models[0].get("name", "local-model")
                    self.client.model = name
                    return name
                return "local-model"
        except Exception as e:
            raise ConnectionError(f"Cannot connect to llama-server at {models_url}") from e

    def ensure_server_running(self) -> str:
        """Verifies or auto-launches llama-server with optimal CPU/GPU parameters for this PC."""
        try:
            return self.check_connection()
        except ConnectionError:
            pass

        print("[TennenAnchor] llama-server not detected on port 8080. Starting automatically...")
        llama_exe_env = os.environ.get("LLAMA_SERVER_PATH")
        model_path_env = os.environ.get("LLAMA_MODEL_PATH")
        llama_exe = Path(llama_exe_env) if llama_exe_env else Path(r"C:\llama.cpp\llama-server.exe")
        model_path = Path(model_path_env) if model_path_env else Path(r"C:\llama.cpp\models\gemma-4-E4B-it-Q4_K_M.gguf")

        if not llama_exe.exists() and shutil.which("llama-server"):
            llama_exe = Path(shutil.which("llama-server"))

        if not llama_exe.exists() or not model_path.exists():
            raise FileNotFoundError(
                f"llama-server ({llama_exe}) or model ({model_path}) not found. "
                "Set LLAMA_SERVER_PATH and LLAMA_MODEL_PATH or ensure llama-server is installed."
            )

        cmd = [
            str(llama_exe),
            "-m", str(model_path),
            "-c", "4096",
            "--port", "8080",
            "-ngl", "28",
            "-t", "6",
            "-np", "1",
        ]
        subprocess.Popen(
            cmd,
            cwd=str(llama_exe.parent),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0),
        )

        t0 = time.time()
        while time.time() - t0 < 30:
            time.sleep(1.0)
            try:
                name = self.check_connection()
                print(f"[TennenAnchor] llama-server ready and listening! Model: {name}")
                return name
            except ConnectionError:
                pass

        raise TimeoutError("llama-server failed to initialize within 30 seconds.")

    def run_turn(
        self,
        user_text: str,
        conversation_history: Optional[List[Dict[str, Any]]] = None,
        max_steps: int = 30,
    ) -> Dict[str, Any]:
        """Runs a user request via the single-pass Method Orchestrator pattern."""
        if conversation_history is not None:
            conversation_history.append({"role": "user", "content": user_text})
        res = self.orchestrator.run_goal(user_text)
        if conversation_history is not None:
            conversation_history.append({"role": "assistant", "content": f"Execution status: {res.get('status')}"})
        return res


def main() -> None:
    agent = LocalMCPAgent()
    try:
        model_name = agent.ensure_server_running()
    except Exception as e:
        print(f"\n[Error] {e}")
        return

    print("=" * 65)
    print("  TennenAnchor Local Agent - Method Orchestrator Mode")
    print(f"  Active Model: {model_name} (0 Token Bloat / Resident VRAM)")
    print("=" * 65)
    print("Type your circuit request below (or 'exit' to quit):\n")

    if len(sys.argv) > 1:
        user_input = " ".join(sys.argv[1:])
        agent.run_turn(user_input)
        return

    while True:
        try:
            user_input = input("You: ").strip()
            if not user_input:
                continue
            if user_input.lower() in ("exit", "quit", "q"):
                print("Goodbye!")
                break
            agent.run_turn(user_input)
            print()
        except (KeyboardInterrupt, EOFError):
            print("\nExiting.")
            break


if __name__ == "__main__":
    main()
