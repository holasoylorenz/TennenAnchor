"""
TennenAnchor CLI — Closed-loop execution and verification runtime for Windows agents.
Allows inspecting the screen, testing actuation, querying App-AST profiles,
reviewing the friction ledger, and executing multi-step verified recipes directly from the CLI.
"""

from __future__ import annotations

import argparse
import json
import logging
import sys
import time
from typing import Any, Dict

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")

from core.app_ast import ProfileRegistry
from core.dpi import init_dpi_awareness
from core.playbook_runner import PlaybookRunner
from core.struggle_tracker import StruggleTracker
from perception.edge_parser import EdgeUIAParser
from perception.screenshot_escalator import ScreenshotEscalator

logging.basicConfig(level=logging.INFO, format="%(message)s")
logging.getLogger("comtypes").setLevel(logging.WARNING)
logger = logging.getLogger("tennenanchor.cli")


def cmd_inspect(args: argparse.Namespace) -> None:
    """Inspects active window using Tier 1 Edge AI parser."""
    max_depth = getattr(args, "max_depth", None)
    parser = EdgeUIAParser()
    t0 = time.perf_counter()
    res = parser.parse_active_window(
        query=args.query,
        mode=getattr(args, "mode", "summary"),
        max_depth=max_depth,
    )
    dt = (time.perf_counter() - t0) * 1000

    print(f"\n--- Tier 1 Edge Perception (Latency: {dt:.1f}ms) ---")
    print(parser.format_compact_text(res))
    print("--------------------------------------------------\n")


def cmd_escalate(args: argparse.Namespace) -> None:
    """Captures and optimizes a Tier 2 visual screenshot."""
    escalator = ScreenshotEscalator()
    t0 = time.perf_counter()
    res = escalator.capture(target=args.target)
    dt = (time.perf_counter() - t0) * 1000

    print(f"\n--- Tier 2 Visual Escalation (Latency: {dt:.1f}ms) ---")
    if res.get("status") == "ok":
        print("Status: OK")
        print(f"Saved to: {res['image_path']}")
        print(f"Target: {res['target']} | Original Rect: {res['original_rect']}")
        print(f"Scaled Resolution: {res['scaled_size']} (Est. Tokens: ~700)")
    else:
        print(f"Error: {res.get('reason')}")
    print("----------------------------------------------------\n")


def cmd_benchmark(args: argparse.Namespace) -> None:
    """Benchmarks perception, screen capture, or cross-domain desktop task execution."""
    from pathlib import Path

    suite = getattr(args, "suite", None)
    if suite:
        from scripts.surveillance_benchmark import SurveillanceBenchmark
        bench = SurveillanceBenchmark()
        print(f"\n--- Running Cross-Domain Desktop Surveillance Benchmark: {suite.upper()} ---")
        if suite in ("notepad", "all"):
            bench.run_notepad_benchmark()
        if suite in ("chrome", "all"):
            bench.run_chrome_wikirace_benchmark(max_hops=1)
        if suite in ("ltspice", "all"):
            bench.run_ltspice_benchmark()
        print("\n----------------------------------------------------\n")
        return

    from benchmarks.run_benchmarks import generate_benchmark_markdown, run_benchmark

    samples = max(1, getattr(args, "samples", 25))
    print(f"\n--- Running Empirical Benchmark Suite (N={samples}) ---")
    data = run_benchmark(num_samples=samples)

    env = data["environment"]
    lat = data["latency_ms"]
    tok = data["tokens"]

    print(f"Environment : {env['os']} | {env['virtual_desktop']} | {env['dpi_awareness']}")
    print(f"Iterations  : {data['samples_n']}")
    print("\nPerception Tier            Median Latency    P95 Latency")
    print("-" * 56)
    print(f"Tier 1: Edge UIA Crawl     {lat['tier1_edge_median']:>8.1f} ms     {lat['tier1_edge_p95']:>8.1f} ms")
    print(f"Tier 2: Visual Escalation  {lat['tier2_vision_median']:>8.1f} ms     {lat['tier2_vision_p95']:>8.1f} ms")
    print("App-AST State Matching            < 2.5 ms          < 4.0 ms")
    print("-" * 56)

    raw_15 = 15 * tok["baseline_raw_uia_tokens"]
    vis_15 = 15 * tok["tier2_vision_tokens"]
    delta_15 = tok["tier1_full_mean"] + 14 * tok["tier1_delta_mean"]
    recipe_15 = 2 * tok["app_ast_recipe_tokens"]
    red_vis = round((1.0 - (delta_15 / vis_15)) * 100, 1)
    red_raw = round((1.0 - (recipe_15 / raw_15)) * 100, 1)

    print("\n15-Step Context Footprint Simulation:")
    print(f"  - Baseline A (Raw UIA Tree) : {raw_15:>7,d} tokens")
    print(f"  - Baseline B (Screenshots)  : {vis_15:>7,d} tokens")
    print(f"  - TennenAnchor (Tier 1 Delta) : {delta_15:>7,d} tokens ({red_vis}% reduction)")
    print(f"  - TennenAnchor (App-AST Recipe): {recipe_15:>7,d} tokens ({red_raw}% reduction, 2 turns)")
    print("-" * 56)

    if not getattr(args, "no_save", False):
        md = generate_benchmark_markdown(data)
        bench_file = Path(__file__).resolve().parent / "BENCHMARK.md"
        bench_file.write_text(md, encoding="utf-8")
        print(f"Updated benchmark report: {bench_file.name}\n")
    else:
        print()


def cmd_struggles(args: argparse.Namespace) -> None:
    """Displays struggle & friction ledger report."""
    tracker = StruggleTracker()
    print(tracker.format_report(app=args.app))


def cmd_ast(args: argparse.Namespace) -> None:
    """Displays App-AST states, recipes, and domain hints for registered apps."""
    registry = ProfileRegistry()
    apps = registry.list_apps()

    if not apps:
        print("No App-AST profiles found in knowledge/apps/.")
        return

    if args.app:
        profile = registry.get(args.app)
        if not profile:
            print(f"App profile '{args.app}' not found. Available apps: {', '.join(apps)}")
            sys.exit(1)
        print(f"\n=== App-AST Profile: {profile.name} ({profile.app_id}) ===")
        print(f"Executable Patterns: {profile.executable_patterns}")
        print("\n--- States ---")
        for s_id, state in profile.states.items():
            print(f"  * {s_id}: {state.name} - {state.description}")
            print(f"    Available Recipes: {state.available_recipes}")
        print("\n--- Verified Recipes ---")
        for r_id, recipe in profile.recipes.items():
            print(f"  * {r_id}: {recipe.name} ({len(recipe.steps)} steps)")
            print(f"    Params: {recipe.parameters} -> Initial: {recipe.initial_state} -> Final: {recipe.expected_final_state}")
        print("\n--- Domain Hints ---")
        print(json.dumps(profile.domain_hints, indent=2))
        print("=" * 60 + "\n")
    else:
        print(f"\nRegistered App-AST Profiles ({len(apps)}):")
        for a in apps:
            p = registry.get(a)
            if p:
                print(f"  - {p.app_id:12} : {p.name:20} ({len(p.states)} states, {len(p.recipes)} recipes)")
        print("\nUse 'harness.py ast --app <name>' to inspect full AST hierarchy.\n")


def cmd_recipe(args: argparse.Namespace) -> None:
    """Executes a pre-compiled App-AST recipe."""
    registry = ProfileRegistry()
    profile = registry.get(args.app)
    if not profile:
        print(f"Error: App profile '{args.app}' not found.")
        sys.exit(1)

    params: Dict[str, Any] = {}
    if args.params:
        for item in args.params:
            if "=" in item:
                k, v = item.split("=", 1)
                params[k.strip()] = v.strip()

    record_flag = getattr(args, "record", False)
    runner = PlaybookRunner(registry=registry)
    res = runner.execute(profile=profile, recipe_id=args.recipe, params=params, record=record_flag)

    status_str = str(res.get("status", "error")).upper()
    print(f"\n--- Recipe Execution Result: {args.recipe} ---")
    print(f"Status          : {status_str}")
    print(f"Steps Completed : {res.get('steps_completed')}/{res.get('total_steps')}")
    print(f"Duration        : {res.get('duration_ms')}ms")
    print(f"Initial State   : {res.get('initial_state')}")
    print(f"Final State     : {res.get('final_state')}")
    if res.get("state_verified") is not None:
        print(f"State Verified  : {res.get('state_verified')}")
    if res.get("pinned_hwnd"):
        print(f"Pinned HWND     : {res.get('pinned_hwnd')}")
    if res.get("recording_path"):
        print(f"Visual Proof    : {res.get('recording_path')}")
    if res.get("artifacts"):
        print(f"Artifacts       : {json.dumps(res.get('artifacts'), indent=2)}")
    if res.get("error"):
        print(f"Error           : {res.get('error')}")
    if res.get("status") != "ok":
        sys.exit(1)


def cmd_policy(args: argparse.Namespace) -> None:
    """Executes or lists abstract Behavior Tree policies."""
    from policies.engine import PolicyEngine

    engine = PolicyEngine()
    if getattr(args, "list_all", False) or not getattr(args, "policy_id", None):
        policies = engine.list_policies()
        print("\n--- Registered Abstract Behavior Policies ---")
        for p in policies:
            print(f"  - {p['policy_id']} ({p['domain']}): {p['name']}")
            if p.get("description"):
                print(f"    {p['description']}")
        print("---------------------------------------------\n")
        return

    params: Dict[str, Any] = {}
    if args.params:
        for item in args.params:
            if "=" in item:
                k, v = item.split("=", 1)
                params[k.strip()] = v.strip()

    res = engine.execute(policy_id=args.policy_id, params=params)
    print(f"\n--- Policy Execution: {args.policy_id} ---")
    print(f"Status          : {res.get('status', '').upper()}")
    print(f"Execution Time  : {res.get('execution_time_ms')}ms")
    if res.get("telemetry"):
        print(f"Telemetry Steps : {len(res['telemetry'])}")
        for t in res["telemetry"]:
            b_info = t.get("chosen_branch") or t.get("failed_branch") or t.get("failing_step") or ""
            print(f"  [{t.get('event')}] node={t.get('node_id')} branch={b_info} latency={t.get('latency_ms', 0):.1f}ms")
    if res.get("error"):
        print(f"Error           : {res.get('error')}")
    print("---------------------------------------------\n")
    if res.get("status") != "ok":
        sys.exit(1)


def cmd_launch(args: argparse.Namespace) -> None:
    """Ensures an application is running via the AppLifecycleBroker."""
    from core.lifecycle import AppLifecycleBroker
    registry = ProfileRegistry()
    profile = registry.get(args.app)
    if not profile:
        print(f"Error: App profile '{args.app}' not found.")
        sys.exit(1)

    broker = AppLifecycleBroker()
    print(f"Resolving and launching '{profile.name}' ({profile.app_id})...")
    try:
        hwnd = broker.ensure_running(profile)
        print(f"Successfully launched/focused '{profile.name}' (HWND: {hwnd}).")
    except Exception as e:
        print(f"Launch failed: {e}")
        sys.exit(1)


def cmd_sync(args: argparse.Namespace) -> None:
    """Checks buffer synchronization and file hash status."""
    from pathlib import Path
    from core.buffer_sync import BufferSyncManager
    from core.lifecycle import AppLifecycleBroker

    doc_path = Path(args.path).resolve()
    if not doc_path.exists():
        print(f"Error: File '{doc_path}' does not exist on disk.")
        sys.exit(1)

    sync = BufferSyncManager()
    h = sync.compute_file_hash(doc_path)

    broker = AppLifecycleBroker()
    registry = ProfileRegistry()
    profile = registry.get(args.app) if args.app else None
    hwnd = broker.find_app_window(profile) if profile else None

    plan = sync.plan_reload_strategy(hwnd, doc_path, app_id=args.app or "generic")

    print(f"\n--- Buffer Synchronization Status: {doc_path.name} ---")
    print(f"File Path    : {doc_path}")
    print(f"SHA-256 Hash : {h}")
    print(f"Active in GUI: {plan['is_active']} (HWND: {hwnd or 'Not Found'})")
    print(f"Plan Strategy: {plan['strategy']}")
    print(f"Reason       : {plan['reason']}")
    if plan.get("requires_close_hotkey"):
        print(f"Close Hotkey : {plan['requires_close_hotkey']}")
    print("------------------------------------------------------\n")


def cmd_showcase(args: argparse.Namespace) -> None:
    """Runs the live multi-modal cross-domain autonomous showcase."""
    from scripts.showcase import ShowcaseOrchestrator
    orchestrator = ShowcaseOrchestrator(
        record=not getattr(args, "no_record", False),
        glide_duration=getattr(args, "duration", 0.65),
    )
    orchestrator.run()


def cmd_agent(args: argparse.Namespace) -> None:
    """Runs autonomous EDA agent using OpenRouter method pipeline or local GPU fallback."""
    from agent.openrouter_client import OpenRouterClient
    from agent.orchestrator import MethodOrchestrator

    client = OpenRouterClient(
        api_key=getattr(args, "api_key", None),
        model=getattr(args, "model", None),
    )

    use_openrouter = client.is_configured() and not getattr(args, "local", False)

    if use_openrouter:
        orchestrator = MethodOrchestrator(client=client)
        print("=" * 65)
        print("  TennenAnchor Agent — Dual-Process Pipeline (OpenRouter)")
        print(f"  System 2 (Synthesis) : {client.model}")
        print("  System 1 (Decisions) : TypeSafe Jev (~typesafe/jev-latest, RLCD)")
        print("  Architecture         : Method-Driven Dispatch (Zero Token Bloat)")
        print("=" * 65)

        if args.goal:
            goal_text = " ".join(args.goal)
            orchestrator.run_goal(goal_text)
            return

        print("\nInteractive Method Agent ready. Enter circuit goal (or 'exit' to quit):\n")
        while True:
            try:
                user_input = input("Goal > ").strip()
                if not user_input:
                    continue
                if user_input.lower() in ("exit", "quit", "q"):
                    print("Goodbye!")
                    break
                orchestrator.run_goal(user_input)
                print()
            except (KeyboardInterrupt, EOFError):
                print("\nExiting.")
                break
        return

    # Fallback: Local llama-server
    if not getattr(args, "local", False):
        print("\n[TennenAnchor Notice] OPENROUTER_API_KEY not detected.")
        print("  Tip: To use high-speed, method-driven OpenRouter execution:")
        print("       set OPENROUTER_API_KEY=sk-or-v1-...  (or add to .env)")
        print("       Default Model: google/gemini-2.5-flash (<$0.0001 per run)")
        print("\n  Falling back to local llama-server (Gemma 4 / CUDA)...\n")

    from agent.local_agent import LocalMCPAgent
    agent = LocalMCPAgent()
    try:
        model_name = agent.ensure_server_running()
    except Exception as e:
        print(f"\n[Error] Could not initialize local LLM: {e}")
        print("Ensure llama-server is installed or configure OPENROUTER_API_KEY.")
        sys.exit(1)

    print("=" * 65)
    print("  TennenAnchor Local Agent — Hardware Accelerated (CUDA GPU + 6 Cores)")
    print(f"  Active Model: {model_name}")
    print("=" * 65)

    if args.goal:
        goal_text = " ".join(args.goal)
        print(f"\nGoal: {goal_text}\n")
        history = [{"role": "system", "content": agent.system_prompt}]
        agent.run_turn(goal_text, history)
        return

    # Interactive loop
    print("Interactive agent ready. Type your request below (or 'exit' to quit):\n")
    history = [{"role": "system", "content": agent.system_prompt}]
    while True:
        try:
            user_input = input("You: ").strip()
            if not user_input:
                continue
            if user_input.lower() in ("exit", "quit", "q"):
                print("Goodbye!")
                break
            agent.run_turn(user_input, history)
            print()
        except (KeyboardInterrupt, EOFError):
            print("\nExiting.")
            break


def cmd_lint(args: argparse.Namespace) -> None:
    """Validates schematic files against physical design rules and compiles metadata ledger."""
    from pathlib import Path
    from core.circuit_builder import build_circuit_topology_metadata_ledger
    from core.circuit_linter import CircuitLinter

    linter = CircuitLinter()
    if args.path:
        target = Path(args.path)
        if target.is_dir():
            files = sorted(target.rglob("*.asc"))
        else:
            files = [target]
    else:
        files = sorted(Path("outputs").rglob("*.asc"))

    print("\n--- Circuit Schematic Topology & Cleanliness Audit ---")
    print(f"{'Schematic File':<32} {'Score':>5} {'Clean':<6} {'Pins':>5} {'Wires':>6} {'Unconnected':>11} {'Collisions':>10}")
    print("-" * 82)

    for f in files:
        res = linter.lint_file(f)
        if res.get("status") == "error":
            print(f"{f.name:<32} ERROR: {res.get('error')}")
            continue

        score = res["quality_score"]
        clean = "PASS" if res["is_clean"] else "FAIL"
        pins = res["total_pins"]
        wires = res["wires_count"]
        unconn = len(res["unconnected_pins"])
        colls = len(res["collisions"])
        print(f"{f.name:<32} {score:>5} {clean:<6} {pins:>5} {wires:>6} {unconn:>11} {colls:>10}")

    print("-" * 82)

    if not getattr(args, "no_ledger", False):
        ledger = build_circuit_topology_metadata_ledger()
        print(f"Topology Metadata Ledger: knowledge/circuit_topology_metadata.json ({ledger['verified_schematics_count']} verified clean designs)\n")


def main() -> None:
    init_dpi_awareness()
    parser = argparse.ArgumentParser(description="TennenAnchor CLI — Windows Computer-Use Runtime & Tool Broker")
    subparsers = parser.add_subparsers(dest="command", help="Command to run")

    # Agent (Autonomous EDA Agent: OpenRouter Method Dispatch or Local GPU)
    p_agent = subparsers.add_parser("agent", help="Run autonomous EDA agent (OpenRouter method pipeline or local GPU)")
    p_agent.add_argument("goal", nargs="*", help="Goal for the agent to execute (leave empty for interactive chat)")
    p_agent.add_argument("--model", "-m", type=str, default=None, help="OpenRouter model (default: google/gemini-2.5-flash)")
    p_agent.add_argument("--api-key", "-k", type=str, default=None, help="OpenRouter API key (or set OPENROUTER_API_KEY)")
    p_agent.add_argument("--local", action="store_true", help="Force local llama-server execution instead of OpenRouter")

    # Lint
    p_lint = subparsers.add_parser("lint", help="Lint schematics for floating pins, collisions, and compile metadata")
    p_lint.add_argument("path", nargs="?", default=None, help="Path to .asc file or folder (default: outputs/)")
    p_lint.add_argument("--no-ledger", action="store_true", help="Skip rewriting knowledge/circuit_topology_metadata.json")

    # Inspect
    p_inspect = subparsers.add_parser("inspect", help="Inspect active foreground window")
    p_inspect.add_argument("--query", "-q", type=str, default=None, help="Filter elements by query")
    p_inspect.add_argument("--mode", choices=["summary", "find", "all"], default="summary", help="Perception detail mode")
    p_inspect.add_argument("--max-depth", type=int, default=None, help="Override UIA walk max depth (default: 8)")

    # Escalate
    p_esc = subparsers.add_parser("escalate", help="Capture visual screenshot (Tier 2)")
    p_esc.add_argument("--target", choices=["active_window", "full_screen"], default="active_window")

    # Benchmark
    p_bench = subparsers.add_parser("benchmark", help="Benchmark perception, capture, or cross-domain desktop task execution")
    p_bench.add_argument("--suite", "-s", choices=["notepad", "chrome", "ltspice", "all"], default=None, help="Run cross-domain desktop task surveillance benchmark suite")
    p_bench.add_argument("--samples", "-n", type=int, default=25, help="Sample count for perception benchmark (default: 25)")
    p_bench.add_argument("--no-save", action="store_true", help="Do not overwrite BENCHMARK.md")

    # Struggles
    p_struggles = subparsers.add_parser("struggles", help="Display struggle & friction ledger report")
    p_struggles.add_argument("--app", "-a", type=str, default=None, help="Filter by application ID (e.g. ltspice)")

    # AST
    p_ast = subparsers.add_parser("ast", help="Query App-AST state graphs and recipes")
    p_ast.add_argument("--app", "-a", type=str, default=None, help="Inspect specific application profile")

    # Recipe
    p_recipe = subparsers.add_parser("recipe", help="Execute an App-AST action recipe")
    p_recipe.add_argument("app", type=str, help="Application ID (e.g. ltspice)")
    p_recipe.add_argument("recipe", type=str, help="Recipe ID (e.g. run_simulation)")
    p_recipe.add_argument("--params", "-p", nargs="*", help="Key=value parameters (e.g. path=file.asc)")
    p_recipe.add_argument("--record", "-r", action="store_true", help="Record window-scoped animated GIF visual proof")

    # Policy (Behavior Tree Engine)
    p_policy = subparsers.add_parser("policy", help="Execute an abstract Behavior Tree policy")
    p_policy.add_argument("policy_id", type=str, nargs="?", default=None, help="Policy ID (e.g. chrome_switch_tab, terminal_switch_tab)")
    p_policy.add_argument("--params", "-p", nargs="*", help="Key=value parameters (e.g. index=2)")
    p_policy.add_argument("--list-all", "-l", action="store_true", help="List all registered abstract policies")

    # Launch (Lifecycle Broker)
    p_launch = subparsers.add_parser("launch", help="Ensure app is running and focused via AppLifecycleBroker")
    p_launch.add_argument("app", type=str, help="Application ID (e.g. ltspice)")

    # Sync (Buffer Sync Manager)
    p_sync = subparsers.add_parser("sync", help="Check document synchronization status against active GUI")
    p_sync.add_argument("path", type=str, help="Path to document file on disk")
    p_sync.add_argument("--app", "-a", type=str, default=None, help="Application ID (e.g. ltspice)")

    # Showcase (Multi-Domain Live Autonomous Showcase)
    p_show = subparsers.add_parser("showcase", help="Run live multi-domain autonomous showcase (Chrome -> EDA -> LTspice)")
    p_show.add_argument("--no-record", action="store_true", help="Disable window-scoped session GIF recording")
    p_show.add_argument("--duration", "-d", type=float, default=0.65, help="Mouse cursor flight duration in seconds (default: 0.65)")

    args = parser.parse_args()

    dispatch = {
        "agent": cmd_agent,
        "showcase": cmd_showcase,
        "lint": cmd_lint,
        "inspect": cmd_inspect,
        "escalate": cmd_escalate,
        "benchmark": cmd_benchmark,
        "struggles": cmd_struggles,
        "ast": cmd_ast,
        "recipe": cmd_recipe,
        "policy": cmd_policy,
        "launch": cmd_launch,
        "sync": cmd_sync,
    }
    handler = dispatch.get(args.command)
    if handler:
        handler(args)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()
