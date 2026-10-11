"""
Model Context Protocol (MCP) Server for Windows Desktop Automation.
Exposes high-efficiency desktop tools, App-AST state graphs, verified action recipes,
and struggle/friction tracking to Antigravity CLI (AGY CLI).
Strictly adheres to stdio JSON-RPC 2.0 with stream isolation (all logs to stderr).
"""

from __future__ import annotations

import json
import logging
import os
import sys
import time
from typing import Any, Dict, List, Optional, Tuple

# Stream isolation: stdout for JSON-RPC only, logs to stderr
sys.stdout.reconfigure(encoding="utf-8")
sys.stderr.reconfigure(encoding="utf-8")

logging.basicConfig(
    level=logging.INFO,
    format="[%(asctime)s] [%(levelname)s] [desktop_mcp] %(message)s",
    stream=sys.stderr,
)
logger = logging.getLogger("desktop_mcp")

BASE_DIR = os.path.dirname(os.path.abspath(__file__))
if BASE_DIR not in sys.path:
    sys.path.insert(0, BASE_DIR)

from actuation.controller import DesktopController
from core.app_ast import ProfileRegistry
from core.dpi import init_dpi_awareness, transform_to_screen_coords
from core.playbook_runner import PlaybookRunner
from core.safety import validate_target_action
from core.struggle_tracker import StruggleTracker
from perception.edge_parser import EdgeUIAParser
from perception.screenshot_escalator import ScreenshotEscalator

# Initialize subsystems
init_dpi_awareness()
parser = EdgeUIAParser()
escalator = ScreenshotEscalator()
controller = DesktopController()
registry = ProfileRegistry()
tracker = StruggleTracker()
runner = PlaybookRunner(controller=controller, parser=parser, tracker=tracker, registry=registry)

# Cache latest state
LATEST_STATE: Dict[str, Any] = {
    "tier": 1,
    "window_name": "",
    "hwnd": None,
    "rect": None,
    "elements": {},
    "last_escalation": None,
}

from core.mcp_schemas import TOOLS


def handle_desktop_inspect(params: Dict[str, Any]) -> str:
    """Handles Tier 1 edge inspection."""
    query = params.get("query")
    res = parser.parse_active_window(query=query)

    LATEST_STATE["tier"] = 1
    LATEST_STATE["window_name"] = res.get("window", "")
    LATEST_STATE["hwnd"] = res.get("hwnd")
    LATEST_STATE["rect"] = res.get("rect")

    return parser.format_compact_text(res)


def handle_desktop_escalate(params: Dict[str, Any]) -> Union[str, List[Dict[str, Any]]]:
    """Handles Tier 2 visual escalation, returning standard MCP image content and metadata."""
    target = params.get("target", "active_window")
    hwnd = LATEST_STATE.get("hwnd")
    res = escalator.capture(target=target, hwnd=hwnd)

    if res.get("status") == "ok":
        LATEST_STATE["tier"] = 2
        LATEST_STATE["rect"] = res.get("original_rect")
        LATEST_STATE["last_escalation"] = res

    return ScreenshotEscalator.format_content(res)



def handle_desktop_act(params: Dict[str, Any]) -> str:
    """Handles unified actuation via controller.execute_action."""
    action = params.get("action", "")
    res = controller.execute_action(
        action=action,
        params=params,
        target_hwnd=LATEST_STATE.get("hwnd"),
        cache=parser.last_cache,
        reference_rect=LATEST_STATE.get("rect"),
    )
    if res.get("status") == "ok":
        return res.get("message", f"Success: {action}")
    elif action in ("drag", "scroll", "press_key"):
        return f"{action.capitalize()} result: {res.get('status')} {res.get('error', '')}"
    return f"Actuation failed: {res.get('error', 'Unknown error')}"



def handle_desktop_step(params: Dict[str, Any]) -> str:
    """Executes action, pauses for UI settle, and returns new foreground state in 1 turn."""
    act_summary = handle_desktop_act(params)

    wait_ms = params.get("wait_ms", 250)
    time.sleep(max(50, wait_ms) / 1000.0)

    inspect_res = parser.parse_active_window()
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
        params=params.get("params", {}),
        hwnd=LATEST_STATE.get("hwnd"),
        record=params.get("record", False),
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
    from core.circuit_builder import synthesize_circuit_topology
    circuit_type = params.get("circuit_type", "rc_filter")
    c_params = params.get("params", {}) or {}
    out_path = params.get("output_path")
    res = synthesize_circuit_topology(circuit_type=circuit_type, params=c_params, output_path=out_path)
    if res.get("status") == "ok":
        return res.get("summary", f"[CIRCUIT SYNTHESIZED: {circuit_type}]")
    return f"Error: {res.get('error', 'Synthesis failed')}"


def handle_app_lint_circuit(params: Dict[str, Any]) -> str:
    """Validates an LTspice schematic for floating pins, collisions, and clean layout."""
    from core.circuit_linter import CircuitLinter, format_lint_report
    path_str = params.get("path", "")
    if not path_str:
        return "Error: 'path' parameter is required."
    linter = CircuitLinter()
    res = linter.lint_file(path_str)
    return format_lint_report(res)


def handle_policy_execute(params: Dict[str, Any]) -> str:
    """Executes a declarative policy graph via PolicyEngine."""
    policy_id = params.get("policy_id", "")
    if not policy_id:
        return "Error: 'policy_id' is required."
    from policies.engine import PolicyEngine
    engine = PolicyEngine()
    res = engine.execute(policy_id=policy_id, params=params.get("params", {}))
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


def process_json_rpc(request: Dict[str, Any]) -> Optional[Dict[str, Any]]:

    """Processes incoming JSON-RPC 2.0 requests from AGY CLI."""
    method = request.get("method")
    msg_id = request.get("id")

    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": msg_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {
                    "name": "tennenanchor",
                    "version": "1.2.0",
                },
            },
        }

    elif method == "notifications/initialized":
        logger.info("AGY CLI initialized connection.")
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
        params = request.get("params", {})
        tool_name = params.get("name")
        arguments = params.get("arguments", {})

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
                    "isError": False,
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

    return {
        "jsonrpc": "2.0",
        "id": msg_id,
        "error": {"code": -32601, "message": f"Method '{method}' not recognized."},
    }


def main() -> None:
    """Main stdio JSON-RPC server loop."""
    logger.info("Desktop Control MCP Server v1.1.0 starting on stdio...")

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
        except Exception as e:
            logger.exception("Unexpected server loop error: %s", e)


if __name__ == "__main__":
    main()
