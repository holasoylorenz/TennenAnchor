"""
TennenAnchor Cross-Domain Surveillance & Bottleneck Benchmark Harness.
Runs ordinary desktop automation tasks across 3 key domains:
1. Windows Notepad: Window lifecycle, text buffer editing, and Win32 modal dialog handling (#32770).
2. Google Chrome: Zero-typing physical hyperlink navigation, Chromium UIA crawl, and settle time.
3. LTspice EDA: High-precision circuit synthesis, DRC linting, schematic loading, and simulation verification.

Measures microsecond-accurate latency, perception speed, token cost, and friction points.
"""

from __future__ import annotations

import argparse
import ctypes
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from actuation.controller import DesktopController
from core.app_ast import ProfileRegistry
from core.circuit_builder import synthesize_circuit_topology
from core.circuit_linter import CircuitLinter, format_lint_report
from core.dpi import init_dpi_awareness
from core.interruption_handler import UniversalDialogResolver
from core.lifecycle import AppLifecycleBroker
from core.playbook_runner import PlaybookRunner
from perception.edge_parser import EdgeUIAParser

logging.basicConfig(level=logging.INFO, format="%(message)s")
logger = logging.getLogger("surveillance_benchmark")

user32 = ctypes.windll.user32


class SurveillanceBenchmark:
    """Orchestrates and instruments cross-domain desktop tasks with granular latency and bottleneck telemetry."""

    def __init__(self) -> None:
        init_dpi_awareness()
        self.controller = DesktopController()
        self.parser = EdgeUIAParser()
        self.registry = ProfileRegistry()
        self.broker = AppLifecycleBroker()
        self.runner = PlaybookRunner(controller=self.controller, parser=self.parser, registry=self.registry)
        self.dialog_resolver = UniversalDialogResolver(controller=self.controller)

    # -------------------------------------------------------------------------
    # BENCHMARK 1: NOTEPAD (Document Lifecycle & Win32 Modal Dialog)
    # -------------------------------------------------------------------------
    def run_notepad_benchmark(self) -> Dict[str, Any]:
        print("\n" + "=" * 70)
        print("  [BENCHMARK 1/3] WINDOWS NOTEPAD (Office / Document Domain)")
        print("=" * 70)

        profile = self.registry.get("notepad")
        if not profile:
            raise RuntimeError("App profile 'notepad' not found in registry.")

        telemetry: Dict[str, Any] = {"domain": "notepad", "steps": {}, "bottlenecks": []}
        t_total = time.perf_counter()

        # Step 1: Cold-Start Launch / Focus
        t0 = time.perf_counter()
        hwnd = self.broker.ensure_running(profile)
        launch_ms = (time.perf_counter() - t0) * 1000
        telemetry["steps"]["launch_and_focus_ms"] = round(launch_ms, 1)
        print(f"  1. Launch & Focus HWND {hwnd}: {launch_ms:.1f}ms")
        if launch_ms > 1500:
            telemetry["bottlenecks"].append(f"Slow launch: WinUI 3 process start took {launch_ms:.0f}ms")

        time.sleep(0.3)
        self.controller.force_focus_window(hwnd)

        # Step 2: Open New Clean Tab / Document
        t0 = time.perf_counter()
        self.controller.hotkey(["ctrl", "n"], target_hwnd=hwnd)
        time.sleep(0.3)
        telemetry["steps"]["new_document_tab_ms"] = round((time.perf_counter() - t0) * 1000, 1)
        print(f"  2. Open Clean Tab (Ctrl+N): {telemetry['steps']['new_document_tab_ms']:.1f}ms")

        # Step 3: Fast Text Injection (SendInput)
        bench_text = f"TennenAnchor Autonomous Operator Benchmark\nTimestamp: {time.strftime('%Y-%m-%d %H:%M:%S')}\nStatus: Active\n"
        t0 = time.perf_counter()
        type_res = self.controller.type_text(bench_text, target_hwnd=hwnd)
        type_ms = (time.perf_counter() - t0) * 1000
        telemetry["steps"]["type_text_ms"] = round(type_ms, 1)
        telemetry["steps"]["typing_throughput_cps"] = round(len(bench_text) / max(0.001, type_ms / 1000), 1)
        print(f"  3. Type Buffer ({len(bench_text)} chars): {type_ms:.1f}ms (~{telemetry['steps']['typing_throughput_cps']} chars/s)")

        # Step 4: Tier 1 UIA Inspection
        t0 = time.perf_counter()
        inspect_res = self.parser.parse_active_window()
        inspect_ms = (time.perf_counter() - t0) * 1000
        telemetry["steps"]["uia_inspection_ms"] = round(inspect_ms, 1)
        telemetry["steps"]["uia_elements_found"] = len(inspect_res.get("elements", []))
        print(f"  4. Tier 1 UIA Crawl: {inspect_ms:.1f}ms ({telemetry['steps']['uia_elements_found']} controls mapped)")
        if inspect_ms > 50:
            telemetry["bottlenecks"].append(f"UIA lag: Tree query took {inspect_ms:.1f}ms")

        # Step 5: Trigger Close Tab (Ctrl+W) to provoke Win32 Modal Dialog
        print("  5. Triggering Close Tab (Ctrl+W) to provoke modal save prompt...")
        t0 = time.perf_counter()
        self.controller.hotkey(["ctrl", "w"], target_hwnd=hwnd)
        time.sleep(0.4)

        # Step 6: Modal Dialog Interception & Resolution
        dialog = self.dialog_resolver.detect_modal_dialog()
        modal_detect_ms = (time.perf_counter() - t0) * 1000
        telemetry["steps"]["modal_detection_ms"] = round(modal_detect_ms, 1)

        if dialog:
            print(f"     -> Modal Dialog Detected: \"{dialog.title}\" (Class: {dialog.class_name})")
            print(f"     -> Prompt: \"{dialog.prompt_text}\"")
            print(f"     -> Action Buttons: {dialog.button_texts}")
            t_res = time.perf_counter()
            resolved = self.dialog_resolver.resolve_dialog(dialog, intent="discard")
            resolve_ms = (time.perf_counter() - t_res) * 1000
            telemetry["steps"]["modal_resolution_ms"] = round(resolve_ms, 1)
            telemetry["steps"]["modal_resolved"] = resolved
            print(f"     -> Resolved with intent 'discard' in {resolve_ms:.1f}ms (Success: {resolved})")
        else:
            print("     -> No modal prompt triggered (tab closed or auto-saved).")
            telemetry["steps"]["modal_resolved"] = True

        total_ms = (time.perf_counter() - t_total) * 1000
        telemetry["total_duration_ms"] = round(total_ms, 1)
        telemetry["status"] = "ok"
        print(f"  Notepad Benchmark Completed in {total_ms:.1f}ms.")
        return telemetry

    # -------------------------------------------------------------------------
    # BENCHMARK 2: CHROME WIKIRACE (Physical Click-Only Web Navigation)
    # -------------------------------------------------------------------------
    def run_chrome_wikirace_benchmark(self, max_hops: int = 1) -> Dict[str, Any]:
        print("\n" + "=" * 70)
        print(f"  [BENCHMARK 2/3] GOOGLE CHROME (Physical Click-Only Web Navigation, {max_hops} Hop)")
        print("=" * 70)

        from scripts.wikirace import WikiRacer
        telemetry: Dict[str, Any] = {"domain": "chrome", "steps": {}, "bottlenecks": []}
        t_total = time.perf_counter()

        racer = WikiRacer()
        racer.max_hops = max_hops

        # Run 1-hop race from Python (programming language) -> Computer programming
        res = racer.run(start_title="Python (programming language)", target_title="Computer programming")

        total_ms = (time.perf_counter() - t_total) * 1000
        telemetry["total_duration_ms"] = round(total_ms, 1)
        telemetry["hops"] = res.get("hops", 0)
        telemetry["trajectory"] = res.get("trajectory", [])
        telemetry["cost_usd"] = res.get("total_cost_usd", 0.0)
        telemetry["success"] = res.get("success", False)

        print(f"  Chrome Navigation Completed in {total_ms / 1000:.2f}s.")
        print(f"  Trajectory: {' -> '.join(telemetry['trajectory'])}")
        print(f"  Total API Cost: ${telemetry['cost_usd']:.6f}")

        if total_ms > 30000:
            telemetry["bottlenecks"].append(f"Web render settle time high: total {total_ms / 1000:.1f}s")

        return telemetry

    # -------------------------------------------------------------------------
    # BENCHMARK 3: LTSPICE EDA (Deterministic Synthesis & Closed-Loop Simulation)
    # -------------------------------------------------------------------------
    def run_ltspice_benchmark(self) -> Dict[str, Any]:
        print("\n" + "=" * 70)
        print("  [BENCHMARK 3/3] LTSPICE EDA (Synthesis, DRC Linting, Simulation)")
        print("=" * 70)

        telemetry: Dict[str, Any] = {"domain": "ltspice", "steps": {}, "bottlenecks": []}
        t_total = time.perf_counter()

        out_path = "outputs/benchmark_rc_filter.asc"
        abs_path = str(Path(out_path).resolve())

        # Step 1: Deterministic Netlist Synthesis (0 tokens)
        t0 = time.perf_counter()
        synth_res = synthesize_circuit_topology(
            circuit_type="rc_filter",
            params={"r_kohm": 10, "c_nf": 100},
            output_path=out_path,
        )
        synth_ms = (time.perf_counter() - t0) * 1000
        telemetry["steps"]["synthesis_ms"] = round(synth_ms, 1)
        print(f"  1. Netlist Synthesis: {synth_ms:.1f}ms (Status: {synth_res.get('status')})")

        # Step 2: DRC Schematic Linting (0 tokens)
        t0 = time.perf_counter()
        linter = CircuitLinter()
        lint_res = linter.lint_file(out_path)
        lint_ms = (time.perf_counter() - t0) * 1000
        telemetry["steps"]["drc_lint_ms"] = round(lint_ms, 1)
        telemetry["steps"]["drc_score"] = lint_res.get("quality_score", 0)
        print(f"  2. DRC Lint Verification: {lint_ms:.1f}ms (Quality Score: {telemetry['steps']['drc_score']}/100)")

        profile = self.registry.get("ltspice")
        if not profile:
            raise RuntimeError("App profile 'ltspice' not found in registry.")

        # Step 3: Actuate open_schematic Recipe
        t0 = time.perf_counter()
        open_res = self.runner.execute(
            profile=profile,
            recipe_id="open_schematic",
            params={"path": abs_path},
        )
        open_ms = (time.perf_counter() - t0) * 1000
        telemetry["steps"]["open_schematic_ms"] = round(open_ms, 1)
        telemetry["steps"]["open_schematic_status"] = open_res.get("status")
        print(f"  3. Recipe 'open_schematic': {open_ms:.1f}ms (Status: {open_res.get('status')})")

        # Step 4: Actuate run_simulation Recipe
        t0 = time.perf_counter()
        sim_res = self.runner.execute(
            profile=profile,
            recipe_id="run_simulation",
            hwnd=open_res.get("pinned_hwnd"),
        )
        sim_ms = (time.perf_counter() - t0) * 1000
        telemetry["steps"]["run_simulation_ms"] = round(sim_ms, 1)
        telemetry["steps"]["run_simulation_status"] = sim_res.get("status")
        print(f"  4. Recipe 'run_simulation': {sim_ms:.1f}ms (Final State: {sim_res.get('final_state')})")

        # Step 5: Channel B Artifact Parity Check
        raw_file = Path(out_path).with_suffix(".raw")
        channel_b_found = raw_file.exists()
        telemetry["steps"]["raw_file_created"] = channel_b_found
        print(f"  5. Channel B Artifact Check: {raw_file.name} exists = {channel_b_found}")

        total_ms = (time.perf_counter() - t_total) * 1000
        telemetry["total_duration_ms"] = round(total_ms, 1)
        telemetry["status"] = "ok" if sim_res.get("status") == "ok" else "error"
        print(f"  LTspice Benchmark Completed in {total_ms:.1f}ms.")
        return telemetry


def main() -> None:
    parser = argparse.ArgumentParser(description="TennenAnchor Cross-Domain Surveillance & Benchmark")
    parser.add_argument("--task", choices=["notepad", "chrome", "ltspice", "all"], default="all", help="Target benchmark task")
    args = parser.parse_args()

    bench = SurveillanceBenchmark()
    results: Dict[str, Any] = {}

    print("\n" + "#" * 70)
    print("  TENNENANCHOR SURVEILLANCE & PERFORMANCE BENCHMARK SUITE")
    print("  Active System: Windows Desktop (Per-Monitor v2 DPI Aware)")
    print("#" * 70)

    if args.task in ("notepad", "all"):
        try:
            results["notepad"] = bench.run_notepad_benchmark()
        except Exception as e:
            logger.error("Notepad benchmark failed: %s", e)
            results["notepad"] = {"status": "error", "error": str(e)}

    if args.task in ("chrome", "all"):
        try:
            results["chrome"] = bench.run_chrome_wikirace_benchmark(max_hops=1)
        except Exception as e:
            logger.error("Chrome benchmark failed: %s", e)
            results["chrome"] = {"status": "error", "error": str(e)}

    if args.task in ("ltspice", "all"):
        try:
            results["ltspice"] = bench.run_ltspice_benchmark()
        except Exception as e:
            logger.error("LTspice benchmark failed: %s", e)
            results["ltspice"] = {"status": "error", "error": str(e)}

    # Summary Report
    print("\n" + "=" * 70)
    print("  OVERALL BENCHMARK & BOTTLENECK SUMMARY")
    print("=" * 70)
    for domain, data in results.items():
        print(f"\n[{domain.upper()} DOMAIN]")
        print(f"  Status        : {data.get('status', 'ok')}")
        print(f"  Execution Time: {data.get('total_duration_ms', 0):.1f}ms")
        if data.get("steps"):
            print(f"  Key Timings   : {json.dumps(data.get('steps'), indent=4)}")
        if data.get("bottlenecks"):
            print(f"  Bottlenecks   : {data.get('bottlenecks')}")
        else:
            print(f"  Bottlenecks   : None detected (All latency SLAs met)")

    print("\n" + "=" * 70 + "\n")


if __name__ == "__main__":
    main()
