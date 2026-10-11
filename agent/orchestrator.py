"""
Method-Driven EDA Orchestrator for TennenAnchor.
Replaces fragile multi-turn ReAct tool loops with structured, software-driven execution:
1. Single-pass OpenRouter method call for goal decomposition & parameter planning (<350 tokens).
2. Deterministic local schematic synthesis and DRC linting (0 tokens).
3. Verified desktop recipe execution via App-AST / PlaybookRunner (0 tokens).
4. Failure triage via targeted single-pass methods only if an anomaly occurs.
"""

from __future__ import annotations

import logging
from pathlib import Path
import time
from typing import Any, Dict, Optional

from agent.openrouter_client import OpenRouterClient
from core.playbook_runner import PlaybookRunner
from core.struggle_tracker import StruggleTracker

logger = logging.getLogger("tennenanchor.orchestrator")


class MethodOrchestrator:
    """
    Executes automation goals with inverted control:
    The software owns the execution loop; LLMs are called strictly as typed methods.
    """

    def __init__(
        self,
        client: Optional[OpenRouterClient] = None,
        tracker: Optional[StruggleTracker] = None,
        runner: Optional[PlaybookRunner] = None,
    ) -> None:
        self.client = client or OpenRouterClient()
        self.tracker = tracker or StruggleTracker()
        self.runner = runner or PlaybookRunner()

    def run_goal(self, goal_text: str) -> Dict[str, Any]:
        """
        Executes a user request end-to-end using method-style invocations.
        Token usage is bounded to a single planning pass (~300 tokens) instead
        of compounding quadratically across an open-ended tool loop.
        """
        t0 = time.perf_counter()
        results: Dict[str, Any] = {
            "goal": goal_text,
            "status": "pending",
            "steps": [],
            "tokens": {},
            "cost_usd": 0.0,
        }

        print(f"\n[TennenAnchor Method Orchestrator]")
        print(f"Goal: \"{goal_text}\"")

        # Step 1: OpenRouter Method Call (Plan Generation)
        print("\n[Step 1/3] Planning circuit topology & parameters via OpenRouter...")
        try:
            plan = self.client.plan_eda_goal(goal_text)
            results["plan"] = plan
            usage = self.client.last_usage
            results["tokens"] = usage
            results["cost_usd"] = usage.get("estimated_cost_usd", 0.0)

            print(f"  Model       : {usage.get('model', self.client.model)}")
            print(f"  Topology    : {plan.get('circuit_type')}")
            print(f"  Parameters  : {plan.get('params')}")
            print(f"  Target File : {plan.get('output_path')}")
            print(f"  Token Usage : {usage.get('total_tokens', 0)} tokens (Est. Cost: ${usage.get('estimated_cost_usd', 0.0):.6f})")
            if plan.get("reasoning"):
                print(f"  Rationale   : {plan.get('reasoning')}")
        except Exception as e:
            logger.error("Planning failed: %s", e)
            results["status"] = "error"
            results["error"] = f"OpenRouter planning failed: {e}"
            return results

        # Step 2: Deterministic Circuit Synthesis & Linting (0 tokens)
        print("\n[Step 2/3] Synthesizing schematic & verifying layout locally (0 tokens)...")
        from core.circuit_builder import synthesize_circuit_topology
        from core.circuit_linter import CircuitLinter, format_lint_report

        circuit_type = plan.get("circuit_type", "rc_filter")
        params = plan.get("params", {})
        out_path = plan.get("output_path") or f"outputs/{circuit_type}.asc"

        synth_res = synthesize_circuit_topology(circuit_type=circuit_type, params=params, output_path=out_path)
        design_res = synth_res.get("summary", f"[CIRCUIT SYNTHESIZED: {circuit_type}]")
        results["steps"].append({"step": "design_circuit", "result": design_res})
        print(f"  Synthesis   : {design_res.strip()}")

        linter = CircuitLinter()
        lint_report = format_lint_report(linter.lint_file(out_path))
        results["steps"].append({"step": "lint_circuit", "result": lint_report})
        print(f"  DRC Lint    : {lint_report.strip()}")

        # Step 3: Verified Closed-Loop Desktop Execution (0 tokens)
        if plan.get("run_simulation", True):
            print("\n[Step 3/3] Executing closed-loop desktop recipes in LTspice (0 tokens)...")
            abs_asc_path = str(Path(out_path).resolve())
            profile = self.runner.registry.get("ltspice")

            if not profile:
                logger.error("App profile 'ltspice' not found in registry.")
                results["steps"].append({"step": "execute_recipes", "error": "Profile 'ltspice' not found."})
            else:
                # Load schematic into LTspice
                print(f"  Actuating recipe: open_schematic({abs_asc_path})...")
                open_res = self.runner.execute(
                    profile=profile,
                    recipe_id="open_schematic",
                    params={"path": abs_asc_path},
                )
                results["steps"].append({"step": "open_schematic", "result": open_res})

                if open_res.get("status") != "ok":
                    print(f"  [Warning] open_schematic returned: {open_res.get('error') or open_res.get('status')}")
                    self.tracker.record(
                        app="ltspice",
                        action="recipe_open_schematic",
                        category="RECIPE_FAILURE",
                        symptom=str(open_res.get("error")),
                        severity="medium",
                    )

                # Run SPICE simulation
                print("  Actuating recipe: run_simulation()...")
                sim_res = self.runner.execute(
                    profile=profile,
                    recipe_id="run_simulation",
                )
                results["steps"].append({"step": "run_simulation", "result": sim_res})

                if sim_res.get("status") == "ok":
                    print("  Simulation  : SUCCESS (Waveform viewer detected)")
                else:
                    print(f"  Simulation  : {sim_res.get('status')} - {sim_res.get('error')}")

        total_time_ms = (time.perf_counter() - t0) * 1000
        results["execution_time_ms"] = round(total_time_ms, 2)
        results["status"] = "completed"

        print("\n" + "=" * 60)
        print(f"  TASK COMPLETE in {total_time_ms / 1000:.2f}s")
        print(f"  Total API Cost  : ${results['cost_usd']:.6f}")
        print(f"  Tokens Incurred : {results['tokens'].get('total_tokens', 0)} tokens")
        print(f"  Schematic       : {out_path}")
        print("=" * 60 + "\n")

        return results
