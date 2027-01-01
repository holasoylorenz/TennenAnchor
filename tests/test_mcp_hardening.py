"""Regression tests for MCP server, safety, perception, schema, and policy hardening."""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tennenanchor.actuation.controller import DesktopController
from tennenanchor.core.mcp_schemas import TOOLS
from tennenanchor.core.safety import validate_target_action
import tennenanchor.mcp_server as mcp_server
from tennenanchor.perception.edge_parser import EdgeUIAParser
from tennenanchor.policies.engine import PolicyEngine
from tennenanchor.policies.nodes import ConditionNode, ExecutionContext, NodeStatus


def test_mcp_stdio_utf8_roundtrip_and_falsy_arguments():
    """Verifies UTF-8 stdin decoding (no CP1252 mojibake), falsy arguments -> -32602, and isError flags."""
    proc = subprocess.Popen(
        [sys.executable, "-m", "tennenanchor.mcp_server"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    requests = [
        {"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "app_query", "arguments": {"app": "nonexistent_Ω"}}},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "desktop_inspect", "arguments": []}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "desktop_inspect", "arguments": ""}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "desktop_inspect", "arguments": 0}},
        {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "desktop_inspect", "arguments": False}},
        {"jsonrpc": "2.0", "id": 6, "method": "tools/call", "params": {"name": "app_query", "arguments": None}},
        {"jsonrpc": "2.0", "id": 7, "method": "tools/call", "params": {"name": "desktop_act", "arguments": {"action": "hotkey", "keys": ["ctrl", "alt", "del"]}}},
    ]
    payload = ("\n".join(json.dumps(r, ensure_ascii=False) for r in requests) + "\n").encode("utf-8")
    stdout_bytes, _ = proc.communicate(payload, timeout=20)
    assert proc.returncode == 0

    lines = [ln for ln in stdout_bytes.decode("utf-8").splitlines() if ln.strip()]
    assert len(lines) == len(requests)
    responses = {obj["id"]: obj for obj in (json.loads(ln) for ln in lines)}

    # UTF-8 preserved + soft error flagged with isError=True
    assert "nonexistent_Ω" in responses[1]["result"]["content"][0]["text"]
    assert responses[1]["result"]["isError"] is True

    # Falsy non-dict arguments must return -32602
    for rid in (2, 3, 4, 5):
        assert responses[rid]["error"]["code"] == -32602

    # arguments: null still defaults to {}
    assert responses[6]["result"]["isError"] is False
    assert "Registered App-AST Profiles" in responses[6]["result"]["content"][0]["text"]

    # Blocked hotkey sets isError=True
    assert responses[7]["result"]["isError"] is True
    assert "SAFETY_BLOCKED" in responses[7]["result"]["content"][0]["text"]


def test_mcp_is_error_classification_for_soft_errors_and_normal_states():
    """Verifies tools/call sets isError=True on handler failure strings and False on normal/escalate/lint outputs."""
    soft_error_calls = [
        ("desktop_act", {"action": "unknown_act"}),
        ("desktop_act", {"action": "click", "coordinates": {"x": 99999, "y": 99999}}),
        ("desktop_act", {"action": "click", "element_id": 9999}),
        ("desktop_act", {"action": "drag", "coordinates": {"x": 10, "y": 20}}),
        ("app_execute_recipe", {"app": "ltspice"}),
        ("app_query", {"app": "missing_app_xyz"}),
        ("policy_execute", {"policy_id": "missing_policy_xyz"}),
    ]
    for idx, (tool_name, args) in enumerate(soft_error_calls, 1):
        resp = mcp_server.process_json_rpc({
            "jsonrpc": "2.0",
            "id": idx,
            "method": "tools/call",
            "params": {"name": tool_name, "arguments": args},
        })
        assert resp is not None
        assert resp["result"]["isError"] is True, f"Expected isError=True for {tool_name}({args}), got {resp}"

    with patch.object(mcp_server.parser, "parse_active_window", return_value={
        "status": "escalate",
        "window": "CanvasApp",
        "reason": "Zero controls",
        "elements": [],
    }):
        resp_esc = mcp_server.process_json_rpc({
            "jsonrpc": "2.0",
            "id": 99,
            "method": "tools/call",
            "params": {"name": "desktop_inspect", "arguments": {}},
        })
        assert resp_esc["result"]["isError"] is False
        assert "[PERCEPTION: ESCALATE TO VISION]" in resp_esc["result"]["content"][0]["text"]


def test_safety_blocks_string_keys_and_controller_rejects_non_list_keys():
    """Regression: string keys like 'alt+f4' must never bypass safety guards or iterate character-by-character."""
    with patch("tennenanchor.core.safety.is_window_protected", return_value=True):
        for bad_keys in ("alt+f4", "ALT + F4", ["alt+f4"], "ctrl+alt+del"):
            safe, reason = validate_target_action(12345, "hotkey", bad_keys)
            assert safe is False
            assert "SAFETY_BLOCKED" in reason

    ctrl = DesktopController()
    with patch("pyautogui.hotkey") as mock_hotkey:
        with patch("tennenanchor.core.safety.is_window_protected", return_value=True):
            res_blocked = ctrl.execute_action("hotkey", {"keys": "alt+f4"}, target_hwnd=12345)
            assert res_blocked["status"] == "error"
            assert "SAFETY_BLOCKED" in res_blocked["error"]

        res_str = ctrl.execute_action("hotkey", {"keys": "ctrl+s"})
        assert res_str["status"] == "error"
        assert "non-empty array" in res_str["error"]
        mock_hotkey.assert_not_called()


def test_controller_handles_malformed_input_types_gracefully():
    """Verifies DesktopController returns structured error dicts instead of raising on invalid input types."""
    ctrl = DesktopController()
    bad_payloads = [
        (123, {}),
        ("click", {"coordinates": [100, 200]}),
        ("click", {"coordinates": {"x": "abc", "y": 10}}),
        ("click", {"coordinates": {"x": 10, "y": 20}, "duration": "fast"}),
        ("scroll", {"scroll_clicks": "abc"}),
        ("scroll", {"scroll_direction": "sideways"}),
        ("drag", {"coordinates": {"x": 10, "y": 20}}),
        ("drag", {"coordinates": {"start_x": "a", "start_y": 0, "end_x": 10, "end_y": 10}}),
        ("type", {"text": 12345}),
        ("press_key", {"key": 99}),
    ]
    for action, params in bad_payloads:
        res = ctrl.execute_action(action, params)
        assert res["status"] == "error", f"Expected error for action={action!r}, params={params!r}"


def test_policy_engine_blocks_path_traversal():
    """Security: PolicyEngine.load_policy must reject ../ traversal and subdirectories outside policies_dir."""
    pe = PolicyEngine()
    for bad_id in ("../friction_ledger", "..\\friction_ledger", "sub/test", "C:/Windows/win.ini", ""):
        assert pe.load_policy(bad_id) is None


def test_edge_parser_preserves_cache_on_empty_find_query():
    """Regression: a mode='find' query returning 0 controls must not wipe last_cache from prior inspection."""
    parser = EdgeUIAParser()
    summary_res = {
        "status": "ok",
        "window": "Notepad",
        "hwnd": 500,
        "rect": (0, 0, 800, 600),
        "elements": [{"id": 1, "name": "Save", "type": "Btn", "center": (100, 50), "rect": (80, 40, 120, 60), "focused": False}],
    }
    empty_find_res = {
        "status": "ok",
        "window": "Notepad",
        "hwnd": 500,
        "rect": (0, 0, 800, 600),
        "elements": [],
    }
    with patch.object(parser, "_crawl_foreground_window", side_effect=[summary_res, empty_find_res]):
        r1 = parser.parse_active_window(mode="summary")
        assert len(r1["elements"]) == 1
        assert 1 in parser.last_cache

        r2 = parser.parse_active_window(query="nonexistent_xyz", mode="find")
        assert r2["elements"] == []
        assert 1 in parser.last_cache
        assert parser.last_cache[1]["center"] == (100, 50)


def test_edge_parser_filters_off_window_controls():
    """Verifies controls whose centers fall outside the foreground window bounds are excluded."""
    parser = EdgeUIAParser()

    class _Rect:
        def __init__(self, left: int, top: int, right: int, bottom: int) -> None:
            self.left, self.top, self.right, self.bottom = left, top, right, bottom
        def width(self) -> int:
            return self.right - self.left
        def height(self) -> int:
            return self.bottom - self.top

    win = SimpleNamespace(
        Name="LTspice",
        NativeWindowHandle=777,
        BoundingRectangle=_Rect(480, 270, 1440, 810),
    )
    in_btn = SimpleNamespace(
        ControlTypeName="ButtonControl",
        Name="Run/Pause",
        AutomationId="",
        BoundingRectangle=_Rect(740, 340, 770, 374),
        IsOffscreen=False,
        IsEnabled=True,
        HasKeyboardFocus=False,
    )
    out_btn = SimpleNamespace(
        ControlTypeName="ButtonControl",
        Name="Search",
        AutomationId="",
        BoundingRectangle=_Rect(1870, 340, 1902, 374),
        IsOffscreen=False,
        IsEnabled=True,
        HasKeyboardFocus=False,
    )

    fake_auto = MagicMock()
    fake_auto.GetForegroundControl.return_value = win
    fake_auto.WalkControl.return_value = [(in_btn, 1), (out_btn, 1)]

    with patch("tennenanchor.perception.edge_parser.ensure_interactive_desktop"), \
         patch.dict("sys.modules", {"uiautomation": fake_auto}):
        res = parser._crawl_foreground_window()

    assert res["status"] == "ok"
    names = [el["name"] for el in res["elements"]]
    assert names == ["Run/Pause"]


def test_mcp_escalate_and_policy_do_not_leak_stale_hwnd():
    """Verifies desktop_escalate uses live foreground HWND and policy_execute resolves domain HWND safely."""
    prev_state = dict(mcp_server.LATEST_STATE)
    try:
        mcp_server.LATEST_STATE["hwnd"] = 11111  # e.g. stale Notepad HWND

        with patch.object(mcp_server.escalator, "capture", return_value={"status": "error", "reason": "mock"}) as mock_cap:
            mcp_server.handle_desktop_escalate({"target": "active_window"})
            mock_cap.assert_called_once_with(target="active_window", hwnd=None)

        with patch.object(mcp_server.runner.broker, "hwnd_matches_profile", return_value=False), \
             patch.object(mcp_server.runner.broker, "find_app_window", return_value=22222), \
             patch.object(mcp_server.policy_engine, "execute", return_value={"status": "ok", "policy_id": "chrome_switch_tab", "execution_time_ms": 1.0, "params": {}}) as mock_exec:
            mcp_server.handle_policy_execute({"policy_id": "chrome_switch_tab", "params": {"index": 1}})
            assert mock_exec.call_args.kwargs["hwnd"] == 22222
    finally:
        mcp_server.LATEST_STATE.clear()
        mcp_server.LATEST_STATE.update(prev_state)


def test_mcp_schemas_and_app_design_circuit_default_parity(tmp_path: Path):
    """Verifies schema parity for drag/step/image_pixels and omitted circuit_type defaulting to bandpass_filter."""
    tools_by_name = {t["name"]: t for t in TOOLS}

    act_coords = tools_by_name["desktop_act"]["inputSchema"]["properties"]["coordinates"]["properties"]
    for key in ("x", "y", "is_normalized", "is_image_pixels", "start_x", "start_y", "end_x", "end_y"):
        assert key in act_coords

    step_props = tools_by_name["desktop_step"]["inputSchema"]["properties"]
    assert "coordinates" in step_props

    schema_default = tools_by_name["app_design_circuit"]["inputSchema"]["properties"]["circuit_type"]["default"]
    assert schema_default == "bandpass_filter"

    out_asc = tmp_path / "default_circuit.asc"
    out_text = mcp_server.handle_app_design_circuit({"output_path": str(out_asc)})
    assert "[CIRCUIT SYNTHESIZED: bandpass_filter]" in out_text
    assert out_asc.exists()


def test_policy_has_control_aliases_and_one_based_indexing():
    """Verifies ConditionNode has_control matches UIA/short types, interpolates {index}, and enforces bounds."""
    mock_parser = MagicMock()
    mock_parser.parse_active_window.return_value = {
        "status": "ok",
        "window": "Google Chrome",
        "elements": [
            {"id": 1, "type": "Tab", "name": "Tab 1"},
            {"id": 2, "type": "Tab", "name": "Tab 2"},
        ],
    }

    cond = ConditionNode(
        "c_tab",
        {"type": "has_control", "control_type": "TabItem", "index": "{index}", "one_based": True},
    )

    assert cond.tick(ExecutionContext(params={"index": 1}, controller=MagicMock(), parser=mock_parser)) == NodeStatus.SUCCESS
    assert cond.tick(ExecutionContext(params={"index": 2}, controller=MagicMock(), parser=mock_parser)) == NodeStatus.SUCCESS
    assert cond.tick(ExecutionContext(params={"index": 3}, controller=MagicMock(), parser=mock_parser)) == NodeStatus.FAILURE
    assert cond.tick(ExecutionContext(params={"index": 0}, controller=MagicMock(), parser=mock_parser)) == NodeStatus.FAILURE
    assert cond.tick(ExecutionContext(params={}, controller=MagicMock(), parser=mock_parser)) == NodeStatus.FAILURE

    from tennenanchor.paths import get_bundled_policies_dir

    policies_dir = get_bundled_policies_dir()
    chrome_policy = json.loads((policies_dir / "chrome_switch_tab.json").read_text(encoding="utf-8"))
    term_policy = json.loads((policies_dir / "terminal_switch_tab.json").read_text(encoding="utf-8"))
    assert chrome_policy["tree"]["children"][2]["children"][0]["predicate"]["one_based"] is True
    assert chrome_policy["tree"]["children"][2]["children"][1]["action"]["one_based"] is True
    assert term_policy["tree"]["children"][1]["children"][0]["action"]["one_based"] is True
