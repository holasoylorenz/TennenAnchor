"""
Model Context Protocol (MCP) Server for Windows Desktop Automation.
Exposes high-efficiency desktop tools, App-AST state graphs, verified action recipes,
declarative Behavior Tree policies, EDA circuit synthesis/linting, and friction tracking.
Strictly adheres to stdio JSON-RPC 2.0 with stream isolation (all logs to stderr).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any, Dict, List, Optional, Union

SERVER_VERSION = "1.2.0"

# Stream isolation: stdout for JSON-RPC only, logs to stderr
if hasattr(sys.stdin, "reconfigure"):
    sys.stdin.reconfigure(encoding="utf-8")
if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8")
if hasattr(sys.stderr, "reconfigure"):
    sys.stderr.reconfigure(encoding="utf-8")

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [desktop_mcp] %(message)s",
    stream=sys.stderr,
)
logging.getLogger("comtypes").setLevel(logging.WARNING)
logger = logging.getLogger("desktop_mcp")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from tennenanchor.actuation.controller import DesktopController
from tennenanchor.core.app_ast import ProfileRegistry
from tennenanchor.core.dpi import init_dpi_awareness
from tennenanchor.core.mcp_schemas import TOOLS
from tennenanchor.core.playbook_runner import PlaybookRunner
from tennenanchor.core.struggle_tracker import StruggleTracker
from tennenanchor.perception.edge_parser import EdgeUIAParser
from tennenanchor.perception.screenshot_escalator import ScreenshotEscalator
from tennenanchor.policies.engine import PolicyEngine

# Initialize subsystems
init_dpi_awareness()
parser = EdgeUIAParser()
escalator = ScreenshotEscalator()
controller = DesktopController()
registry = ProfileRegistry()
tracker = StruggleTracker()
runner = PlaybookRunner(controller=controller, parser=parser, tracker=tracker, registry=registry)
policy_engine = PolicyEngine(tracker=tracker, controller=controller, parser=parser)

# Cache latest state
LATEST_STATE: Dict[str, Any] = {
    "tier": 1,
    "window_name": "",
    "hwnd": None,
    "rect": None,
    "elements": {},
    "last_escalation": None,
}


def handle_desktop_inspect(params: Dict[str, Any]) -> str:
    """Handles Tier 1 edge inspection."""
    query = params.get("query")
    mode = params.get("mode", "summary")
    res = parser.parse_active_window(query=query, mode=mode)

    LATEST_STATE["tier"] = 1
    LATEST_STATE["window_name"] = res.get("window", "")
    LATEST_STATE["hwnd"] = res.get("hwnd")
    LATEST_STATE["rect"] = res.get("rect")

    return parser.format_compact_text(res)


def handle_desktop_escalate(params: Dict[str, Any]) -> Union[str, List[Dict[str, Any]]]:
    """Handles Tier 2 visual escalation, returning standard MCP image content and metadata."""
    target = params.get("target", "active_window")
    # Pass hwnd=None so active_window captures the live foreground window rather than a stale cached HWND
    res = escalator.capture(target=target, hwnd=None)

    if res.get("status") == "ok":
        LATEST_STATE["tier"] = 2
        LATEST_STATE["rect"] = res.get("original_rect")
        LATEST_STATE["last_escalation"] = res
        if target == "active_window":
            fg_hwnd = controller.get_foreground_hwnd()
            if fg_hwnd:
                LATEST_STATE["hwnd"] = fg_hwnd

    return ScreenshotEscalator.format_content(res)


def handle_desktop_act(params: Dict[str, Any]) -> str:
    """Handles unified actuation via controller.execute_action."""
    action = params.get("action", "")
    last_esc = LATEST_STATE.get("last_escalation") or {}
    img_size = last_esc.get("scaled_size") if LATEST_STATE.get("tier") == 2 else None
    res = controller.execute_action(
        action=action,
        params=params,
        target_hwnd=LATEST_STATE.get("hwnd"),
        cache=parser.last_cache,
        reference_rect=LATEST_STATE.get("rect"),
        img_size=img_size,
    )
    if res.get("status") == "ok":
        return res.get("message", f"Success: {action}")
    return f"Actuation failed: {res.get('error') or res.get('status', 'Unknown error')}"


def handle_desktop_step(params: Dict[str, Any]) -> str:
    """Executes action, pauses for UI settle, and returns new foreground state in 1 turn."""
    act_summary = handle_desktop_act(params)

    try:
        wait_ms = int(params.get("wait_ms", 250))
    except (TypeError, ValueError):
        wait_ms = 250
    time.sleep(max(50, wait_ms) / 1000.0)

    inspect_res = parser.parse_active_window()
    LATEST_STATE["tier"] = 1
    LATEST_STATE["window_name"] = inspect_res.get("window", "")
    LATEST_STATE["hwnd"] = inspect_res.get("hwnd")
    LATEST_STATE["rect"] = inspect_res.get("rect")

    post_state = parser.format_compact_text(inspect_res, delta_only=True)
    return f"Step Action: {act_summary}\n\nPost-Action State:\n{post_state}"


def handle_app_query(params: Dict[str, Any]) -> str:
    """Queries App-AST profiles and struggle ledger."""
    app_id = params.get("app")
    if not app_id:
        return registry.format_catalog()
    return registry.format_profile(app_id, tracker_report=tracker.format_report(app=app_id))


def handle_app_execute_recipe(params: Dict[str, Any]) -> str:
    """Executes a pre-compiled App-AST recipe."""
    app_id = params.get("app")
    recipe_id = params.get("recipe")
    if not app_id or not recipe_id:
        return "Error: Both 'app' and 'recipe' parameters are required (e.g. app='ltspice', recipe='plot_trace', params={'trace': 'V(vout)'})."

    profile = registry.get(app_id)
    if not profile:
        return f"Error: App profile '{app_id}' not found."

    res = runner.execute(
        profile=profile,
        recipe_id=recipe_id,
        params=params.get("params") or {},
        hwnd=LATEST_STATE.get("hwnd"),
        record=bool(params.get("record", False)),
    )
    if res.get("pinned_hwnd"):
        LATEST_STATE["hwnd"] = res.get("pinned_hwnd")

    return PlaybookRunner.format_result(res)


def handle_app_record_struggle(params: Dict[str, Any]) -> str:
    """Records an operational friction point."""
    app = params.get("app", "generic")
    action = params.get("action", "")
    symptom = params.get("symptom", "")
    resolution = params.get("resolution")
    refinement = params.get("refinement")
    category = params.get("category", "AGENT_FRICTION")
    severity = params.get("severity", "medium")

    ev = tracker.record(
        app=app,
        action=action,
        category=category,
        symptom=symptom,
        resolution=resolution,
        refinement=refinement,
        severity=severity,
    )
    return f"Friction logged: {ev.id} for {ev.app} (Total hits: {ev.occurrences})"


def handle_app_design_circuit(params: Dict[str, Any]) -> str:
    """Synthesizes an LTspice schematic and saves it to disk."""
    from tennenanchor.core.circuit_builder import synthesize_circuit_topology
    circuit_type = params.get("circuit_type") or "bandpass_filter"
    c_params = params.get("params") or {}
    out_path = params.get("output_path")
    res = synthesize_circuit_topology(circuit_type=circuit_type, params=c_params, output_path=out_path)
    if res.get("status") == "ok":
        return res.get("summary", f"[CIRCUIT SYNTHESIZED: {circuit_type}]")
    return f"Error: {res.get('error', 'Synthesis failed')}"


def handle_app_lint_circuit(params: Dict[str, Any]) -> str:
    """Validates an LTspice schematic for floating pins, collisions, and clean layout."""
    from pathlib import Path
    from tennenanchor.core.circuit_linter import CircuitLinter, format_lint_report
    path_str = params.get("path", "")
    if not path_str:
        return "Error: 'path' parameter is required."
    linter = CircuitLinter()
    res = linter.lint_file(path_str)
    report = format_lint_report(res)
    if res.get("status") == "ok":
        asc_path = Path(res["file"])
        has_local_blocks = any(
            (asc_path.parent / f"{line.strip().split()[1].replace('.asy', '').split(chr(92))[-1]}.asy").exists()
            for line in asc_path.read_text(encoding="utf-8", errors="replace").splitlines()
            if line.strip().upper().startswith("SYMBOL ") and len(line.strip().split()) >= 2
        )
        if has_local_blocks:
            h_res = linter.lint_hierarchy(asc_path)
            if h_res.get("status") == "ok":
                report += (
                    f"\n\n[HIERARCHICAL LINT SUMMARY]\n"
                    f"Sheets        : {h_res['sheets_count']} (Max Depth: {h_res['max_depth']})\n"
                    f"Min Score     : {h_res['min_quality_score']}/100\n"
                    f"Port Parity   : {'PASSED (0 mismatches)' if not h_res['port_mismatches'] else h_res['port_mismatches']}"
                )
    return report


def _resolve_policy_hwnd(policy_id: str) -> Optional[int]:
    """Resolves a valid HWND matching the policy's target domain without leaking stale cross-app handles."""
    entry = policy_engine.load_policy(policy_id)
    cached_hwnd = LATEST_STATE.get("hwnd")
    if entry:
        domain = entry.get("data", {}).get("domain")
        profile = registry.get(domain) if isinstance(domain, str) and domain else None
        if profile:
            if cached_hwnd:
                try:
                    if runner.broker.hwnd_matches_profile(cached_hwnd, profile) is True:
                        return cached_hwnd
                except Exception:
                    pass
            return runner.broker.find_app_window(profile)
    return controller.get_foreground_hwnd() or cached_hwnd


def handle_policy_execute(params: Dict[str, Any]) -> str:
    """Executes a declarative policy graph via PolicyEngine."""
    policy_id = params.get("policy_id", "")
    if not policy_id:
        return "Error: 'policy_id' is required."
    target_hwnd = _resolve_policy_hwnd(policy_id)
    res = policy_engine.execute(
        policy_id=policy_id,
        params=params.get("params") or {},
        hwnd=target_hwnd,
    )
    return PolicyEngine.format_result(res)


TOOL_HANDLERS: Dict[str, Any] = {
    "desktop_inspect": handle_desktop_inspect,
    "desktop_escalate": handle_desktop_escalate,
    "desktop_act": handle_desktop_act,
    "desktop_step": handle_desktop_step,
    "app_query": handle_app_query,
    "app_execute_recipe": handle_app_execute_recipe,
    "app_record_struggle": handle_app_record_struggle,
    "app_design_circuit": handle_app_design_circuit,
    "app_lint_circuit": handle_app_lint_circuit,
    "policy_execute": handle_policy_execute,
}


_ERROR_OUTPUT_PREFIXES = (
    "Error:",
    "Actuation failed:",
    "Step Action: Actuation failed:",
    "[RECIPE FAILED]:",
    "[POLICY EXECUTION FAILED:",
    "[ESCALATION FAILED]:",
)


def _is_error_output(raw_out: Any) -> bool:
    """Returns True when a tool handler returned an error message string."""
    return isinstance(raw_out, str) and raw_out.startswith(_ERROR_OUTPUT_PREFIXES)


def process_json_rpc(request: Any) -> Optional[Dict[str, Any]]:
    """Processes incoming JSON-RPC 2.0 requests per MCP specification."""
    if not isinstance(request, dict):
        return {
            "jsonrpc": "2.0",
            "id": None,
            "error": {"code": -32600, "message": "Invalid Request: expected JSON object."},
        }

    method = request.get("method")
    is_notification = "id" not in request
    msg_id = request.get("id")

    if not isinstance(method, str) or not method:
        if is_notification:
            return None
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "error": {"code": -32600, "message": "Invalid Request: missing 'method'."},
        }

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "tennenanchor",
                    "version": SERVER_VERSION,
                },
            },
        }

    elif method == "notifications/initialized" or method.startswith("notifications/"):
        logger.info("MCP notification received: %s", method)
        return None

    elif method == "ping":
        return {"jsonrpc": "2.0", "id": msg_id, "result": {}}

    elif method == "tools/list":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {"tools": TOOLS},
        }

    elif method == "tools/call":
        params = request.get("params")
        if not isinstance(params, dict):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Invalid params: expected object."},
            }
        tool_name = params.get("name")
        raw_arguments = params.get("arguments")
        arguments = {} if raw_arguments is None else raw_arguments
        if not isinstance(arguments, dict):
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32602, "message": "Invalid params: 'arguments' must be an object."},
            }

        handler = TOOL_HANDLERS.get(tool_name)
        if not handler:
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "error": {"code": -32601, "message": f"Tool '{tool_name}' not found."},
            }

        try:
            raw_out = handler(arguments)
            if isinstance(raw_out, list):
                content_payload = raw_out
            else:
                content_payload = [{"type": "text", "text": str(raw_out)}]

            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": content_payload,
                    "isError": _is_error_output(raw_out),
                },
            }
        except Exception as e:
            logger.exception("Error executing tool %s: %s", tool_name, e)
            return {
                "jsonrpc": "2.0",
                "id": msg_id,
                "result": {
                    "content": [{"type": "text", "text": f"Execution error: {str(e)}"}],
                    "isError": True,
                },
            }

    if is_notification:
        return None

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method '{method}' not recognized."},
    }


def main() -> None:
    """Main stdio JSON-RPC server loop."""
    logger.info("TennenAnchor Desktop Control MCP Server v%s starting on stdio...", SERVER_VERSION)

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue

        try:
            req = json.loads(line)
            resp = process_json_rpc(req)
            if resp is not None:
                sys.stdout.write(json.dumps(resp) + "\n")
                sys.stdout.flush()
        except json.JSONDecodeError as e:
            logger.error("JSON parse error: %s", e)
            err_resp = {
                "jsonrpc": "2.0",
                "id": None,
                "error": {"code": -32700, "message": f"Parse error: {e}"},
            }
            sys.stdout.write(json.dumps(err_resp) + "\n")
            sys.stdout.flush()
        except Exception as e:
            logger.exception("Unexpected server loop error: %s", e)


if __name__ == "__main__":
    main()
