"""
Regression & Hardening Tests for TennenAnchor Rework.
Verifies fixes for coordinate projection, dialog intent disambiguation,
PlaybookRunner timing/HWND pinning/formatting, EdgeUIAParser true delta & timeout,
safe AST policy expressions, lifecycle lookup speed & minimized windows,
safety foreground guards, EDA parameter normalization, and MCP JSON-RPC 2.0 compliance.
"""

from __future__ import annotations

import json
from pathlib import Path
import time
import typing
from unittest.mock import MagicMock, patch

from PIL import Image
import pytest

from tennenanchor.actuation.controller import DesktopController
from tennenanchor.agent.openrouter_client import OpenRouterClient, parse_llm_json
from tennenanchor.agent.orchestrator import MethodOrchestrator
from tennenanchor.core.app_ast import AppPredicate, AppProfile, AppRecipe, AppState, RecipeStep
from tennenanchor.core.circuit_builder import synthesize_circuit_topology
from tennenanchor.core.circuit_linter import CircuitLinter
from tennenanchor.core.dpi import clamp_rect_to_screen
from tennenanchor.core.interruption_handler import DialogButton, DialogInfo, UniversalDialogResolver
from tennenanchor.core.lifecycle import AppLifecycleBroker
from tennenanchor.core.playbook_runner import PlaybookRunner
from tennenanchor.core.recorder import WindowScopedRecorder
from tennenanchor.core.safety import validate_target_action
from tennenanchor.core.struggle_tracker import StruggleTracker
from tennenanchor.eda.layout_solver import CircuitGraph, EmergentLayoutSolver
import tennenanchor.mcp_server as mcp_server
from tennenanchor.perception.edge_parser import EdgeUIAParser
from tennenanchor.policies.nodes import ActionNode, ConditionNode, ExecutionContext, NodeStatus, safe_eval_expression


# ---------------------------------------------------------------------------
# 1. Actuation Controller: Coordinate Mapping, Focus, Drag & API Parity
# ---------------------------------------------------------------------------

def test_controller_resolve_normalized_coords_with_offset_window():
    """Verifies reference_rect (left, top, width, height) maps normalized coords without rx2-rx1 bug."""
    ctrl = DesktopController()
    # Window at left=500, top=300, width=800, height=600
    ref_rect = (500, 300, 800, 600)
    coords = ctrl.resolve_coordinates(
        {"coordinates": {"x": 500, "y": 500, "is_normalized": True}},
        reference_rect=ref_rect,
    )
    assert coords == (500 + 400, 300 + 300)

    # Window where left > width (previously produced negative width!)
    ref_rect_right = (1200, 200, 600, 400)
    coords2 = ctrl.resolve_coordinates(
        {"coordinates": {"x": 500, "y": 500, "is_normalized": True}},
        reference_rect=ref_rect_right,
    )
    assert coords2 == (1200 + 300, 200 + 200)


def test_controller_resolve_normalized_coords_without_reference_rect():
    """Verifies is_normalized=True with reference_rect=None uses full screen metrics without TypeError."""
    ctrl = DesktopController()
    with patch("tennenanchor.actuation.controller.get_screen_metrics", return_value={"left": 0, "top": 0, "width": 1920, "height": 1080, "monitors": 1}):
        coords = ctrl.resolve_coordinates(
            {"coordinates": {"x": 500, "y": 250, "is_normalized": True}},
            reference_rect=None,
        )
    assert coords == (960, 270)


def test_controller_resolve_downscaled_image_pixels():
    """Verifies Tier 2 downscaled image pixel mapping when is_image_pixels=True."""
    ctrl = DesktopController()
    coords = ctrl.resolve_coordinates(
        {"coordinates": {"x": 640, "y": 360, "is_image_pixels": True}},
        reference_rect=(100, 50, 1920, 1080),
        img_size=(1280, 720),
    )
    assert coords == (100 + 960, 50 + 540)


def test_controller_drag_requires_explicit_endpoints():
    """Verifies drag rejects missing coordinates instead of dragging (0,0)->(0,0) into failsafe."""
    ctrl = DesktopController()
    res = ctrl.execute_action("drag", {"coordinates": {"start_x": 100}})
    assert res["status"] == "error"
    assert "start_x" in res["error"]


def test_controller_has_policy_expected_methods():
    """Verifies DesktopController exposes get_foreground_hwnd and target_hwnd params used by PolicyEngine."""
    ctrl = DesktopController()
    assert callable(getattr(ctrl, "get_foreground_hwnd", None))
    assert isinstance(ctrl.get_foreground_hwnd(), int)
    import inspect
    assert "target_hwnd" in inspect.signature(ctrl.click).parameters
    assert "target_hwnd" in inspect.signature(ctrl.press_key).parameters


def test_force_focus_preserves_maximized_window():
    """Verifies force_focus_window uses SW_SHOW (not SW_RESTORE) when window is not minimized."""
    ctrl = DesktopController()
    with patch("win32gui.GetForegroundWindow", return_value=111), \
         patch("win32api.GetCurrentThreadId", return_value=10), \
         patch("win32process.GetWindowThreadProcessId", return_value=(10, 500)), \
         patch("win32api.keybd_event"), \
         patch("win32gui.IsIconic", return_value=False), \
         patch("win32gui.ShowWindow") as mock_show, \
         patch("win32gui.SetForegroundWindow") as mock_fg:
        ok = ctrl.force_focus_window(222)
        assert ok is True
        import win32con
        mock_show.assert_called_once_with(222, win32con.SW_SHOW)
        mock_fg.assert_called_once_with(222)


# ---------------------------------------------------------------------------
# 2. Interruption Handler: Negation & Whole-Word Disambiguation + UIA Buttons
# ---------------------------------------------------------------------------

def test_dialog_confirm_never_picks_dont_save_when_first():
    """Regression: 'save' substring must NOT match 'Don't Save' when it precedes 'Save'."""
    resolver = UniversalDialogResolver(controller=MagicMock())
    dialog = DialogInfo(
        hwnd=1001,
        title="Notepad",
        class_name="#32770",
        pid=5000,
        prompt_text="Do you want to save changes?",
        buttons=[
            DialogButton(hwnd=3002, text="Don't Save", control_id=2),
            DialogButton(hwnd=3001, text="Save", control_id=1, is_default=True),
            DialogButton(hwnd=3003, text="Cancel", control_id=3),
        ],
    )
    with patch("win32gui.SendMessage") as mock_send:
        assert resolver.resolve_dialog(dialog, intent="confirm") is True
        assert mock_send.call_args[0][0] == 3001


def test_dialog_discard_avoids_substring_false_positives():
    """Regression: 'no' must not match 'Ignore' or 'Annotate'."""
    resolver = UniversalDialogResolver(controller=MagicMock())
    dialog = DialogInfo(
        hwnd=1001,
        title="Warning",
        class_name="#32770",
        pid=5000,
        prompt_text="Unsaved changes",
        buttons=[
            DialogButton(hwnd=4001, text="Ignore", control_id=1),
            DialogButton(hwnd=4002, text="No", control_id=2),
        ],
    )
    with patch("win32gui.SendMessage") as mock_send:
        assert resolver.resolve_dialog(dialog, intent="discard") is True
        assert mock_send.call_args[0][0] == 4002


def test_dialog_uia_button_resolves_via_coordinate_click():
    """Verifies WinUI 3 / XAML buttons (hwnd=0, center=(x, y)) are clicked via controller."""
    mock_ctrl = MagicMock()
    mock_ctrl.click.return_value = {"status": "ok"}
    resolver = UniversalDialogResolver(controller=mock_ctrl)
    dialog = DialogInfo(
        hwnd=1001,
        title="Notepad",
        class_name="Notepad:UIA_Dialog",
        pid=5000,
        prompt_text="Do you want to save changes to Untitled?",
        buttons=[
            DialogButton(hwnd=0, text="Save", control_id=1, center=(500, 400)),
            DialogButton(hwnd=0, text="Don't save", control_id=2, center=(600, 400)),
            DialogButton(hwnd=0, text="Cancel", control_id=3, center=(700, 400)),
        ],
    )
    assert resolver.resolve_dialog(dialog, intent="discard") is True
    mock_ctrl.click.assert_called_once_with(600, 400)


# ---------------------------------------------------------------------------
# 3. PlaybookRunner: format_result json import, no double sleep, HWND pinning
# ---------------------------------------------------------------------------

def test_playbook_format_result_with_artifacts():
    """Regression: PlaybookRunner.format_result must not raise NameError on json.dumps."""
    formatted = PlaybookRunner.format_result({
        "status": "ok",
        "recipe": "run_simulation",
        "steps_completed": 1,
        "total_steps": 1,
        "duration_ms": 120.5,
        "initial_state": "schematic_open",
        "final_state": "waveform_active",
        "window": "LTspice",
        "artifacts": {"gbw_mhz": 15.2, "a0_db": 64.1},
    })
    assert "Extracted Artifacts" in formatted
    assert "15.2" in formatted


def test_playbook_runner_no_double_sleep_and_fast_wait_state(tmp_path: Path):
    """Regression: sleep and wait_state steps must not sleep an extra step.wait_ms after completion."""
    mock_ctrl = MagicMock()
    mock_parser = MagicMock()
    mock_parser.parse_active_window.return_value = {
        "status": "ok",
        "window": "App Ready",
        "elements": [{"id": 1, "name": "OK", "type": "Btn"}],
    }
    mock_broker = MagicMock()
    mock_broker.find_app_window.return_value = 9001

    profile = AppProfile(
        app_id="fastapp",
        name="FastApp",
        states={"ready": AppState("ready", "Ready", "", AppPredicate(title_contains="Ready"))},
        recipes={
            "wait_and_sleep": AppRecipe(
                recipe_id="wait_and_sleep",
                name="Wait And Sleep",
                description="Tests timing",
                expected_final_state="ready",
                steps=[
                    RecipeStep(action="wait_state", expected_state="ready", wait_ms=5000),
                    RecipeStep(action="sleep", wait_ms=50),
                ],
            )
        },
    )
    runner = PlaybookRunner(
        controller=mock_ctrl,
        parser=mock_parser,
        tracker=StruggleTracker(ledger_path=tmp_path / "f.json"),
        broker=mock_broker,
    )

    t0 = time.perf_counter()
    res = runner.execute(profile=profile, recipe_id="wait_and_sleep")
    elapsed = time.perf_counter() - t0

    assert res["status"] == "ok"
    assert res["state_verified"] is True
    # Previously would have slept > 5.1s (5000ms post-wait_state + 2*50ms double sleep)
    assert elapsed < 1.0


def test_playbook_runner_rejects_mismatched_hwnd(tmp_path: Path):
    """Regression: passing another app's HWND must trigger re-discovery for the target profile."""
    mock_ctrl = MagicMock()
    mock_ctrl.hotkey.return_value = {"status": "ok"}
    mock_parser = MagicMock()
    mock_parser.parse_active_window.return_value = {"status": "ok", "window": "LTspice", "elements": []}
    mock_broker = MagicMock()
    mock_broker.hwnd_matches_profile.return_value = False
    mock_broker.find_app_window.return_value = 77777

    profile = AppProfile(
        app_id="ltspice",
        name="LTspice",
        recipes={
            "noop": AppRecipe(
                recipe_id="noop",
                name="Noop",
                description="",
                steps=[RecipeStep(action="hotkey", keys=["ctrl", "s"], wait_ms=0)],
            )
        },
    )
    runner = PlaybookRunner(
        controller=mock_ctrl,
        parser=mock_parser,
        tracker=StruggleTracker(ledger_path=tmp_path / "f.json"),
        broker=mock_broker,
    )

    res = runner.execute(profile=profile, recipe_id="noop", hwnd=11111)
    assert res["status"] == "ok"
    assert res["pinned_hwnd"] == 77777
    mock_ctrl.hotkey.assert_called_once_with(["ctrl", "s"], target_hwnd=77777)


# ---------------------------------------------------------------------------
# 4. Perception EdgeUIAParser: True Delta, Non-Blocking Timeout, Deduplication
# ---------------------------------------------------------------------------

def test_edge_parser_true_delta_compression_after_parse():
    """Regression: parse_active_window + format_compact_text(delta_only=True) detects actual window changes."""
    parser = EdgeUIAParser()
    win_a = {
        "status": "ok",
        "window": "Window A",
        "hwnd": 100,
        "rect": (0, 0, 800, 600),
        "elements": [{"id": 1, "name": "Save", "type": "Btn", "center": (50, 50), "rect": (40, 40, 60, 60), "focused": True}],
    }
    win_b = {
        "status": "ok",
        "window": "Save As",
        "hwnd": 200,
        "rect": (100, 100, 400, 300),
        "elements": [{"id": 1, "name": "Confirm", "type": "Btn", "center": (200, 200), "rect": (180, 180, 220, 220), "focused": True}],
    }

    with patch.object(parser, "_crawl_foreground_window", side_effect=[dict(win_a), dict(win_a), dict(win_b)]):
        r1 = parser.parse_active_window()
        t1 = parser.format_compact_text(r1, delta_only=True)
        # First observation has no previous window -> full output
        assert '#1 [Btn "Save"]' in t1

        r2 = parser.parse_active_window()
        t2 = parser.format_compact_text(r2, delta_only=True)
        # Second observation on same HWND + title -> compact delta
        assert "Delta: Unchanged" in t2

        r3 = parser.parse_active_window()
        t3 = parser.format_compact_text(r3, delta_only=True)
        # Third observation on NEW HWND -> full output (NOT falsely 'Unchanged'!)
        assert "Delta: Unchanged" not in t3
        assert '#1 [Btn "Confirm"]' in t3


def test_edge_parser_timeout_does_not_block():
    """Regression: parse_active_window must return promptly on timeout instead of waiting for hung worker."""
    parser = EdgeUIAParser(timeout_sec=0.15)

    def slow_crawl(*args, **kwargs):
        time.sleep(2.0)
        return {"status": "ok", "window": "Late", "elements": []}

    t0 = time.perf_counter()
    with patch.object(parser, "_crawl_foreground_window", side_effect=slow_crawl):
        res = parser.parse_active_window()
    elapsed = time.perf_counter() - t0

    assert res["status"] == "escalate"
    assert "timed out" in res["reason"].lower()
    assert elapsed < 0.8


def test_edge_parser_deduplicates_overlapping_unnamed_controls():
    """Verifies ghost <unnamed> controls overlapping named buttons at the same center are dropped."""
    raw = [
        {"id": 1, "name": "<unnamed>", "type": "Btn", "center": (1400, 88)},
        {"id": 2, "name": "Minimize", "type": "Btn", "center": (1397, 83)},
        {"id": 3, "name": "<unnamed>", "type": "Btn", "center": (200, 200)},
    ]
    deduped = EdgeUIAParser._deduplicate_elements(raw)
    assert len(deduped) == 2
    assert [e["name"] for e in deduped] == ["Minimize", "<unnamed>"]
    assert [e["id"] for e in deduped] == [1, 2]


# ---------------------------------------------------------------------------
# 5. Safety, Lifecycle, DPI Clamping, Recorder Resizing
# ---------------------------------------------------------------------------

def test_safety_blocks_alt_f4_when_foreground_protected_and_hwnd_none():
    """Regression: validate_target_action(None, 'hotkey', ['alt', 'f4']) must check foreground window."""
    with patch("tennenanchor.core.safety._get_effective_hwnd", return_value=5555), \
         patch("tennenanchor.core.safety.is_window_protected", return_value=True):
        safe, reason = validate_target_action(None, "hotkey", ["lalt", "f4"])
        assert safe is False
        assert "SAFETY_BLOCKED" in reason


def test_lifecycle_resolve_nonexistent_is_fast():
    """Regression: resolve_executable_path must never take 40s crawling AppData."""
    broker = AppLifecycleBroker(controller=MagicMock())
    profile = AppProfile(app_id="missing_xyz", name="Missing", executable_patterns=["definitely_missing_bin_999.exe"])
    t0 = time.perf_counter()
    res = broker.resolve_executable_path(profile)
    elapsed = time.perf_counter() - t0
    assert res is None
    assert elapsed < 2.0


def test_lifecycle_finds_minimized_window():
    """Verifies find_app_window discovers minimized (IsIconic) windows instead of spawning duplicates."""
    broker = AppLifecycleBroker(controller=MagicMock())
    profile = AppProfile(app_id="notepad", name="Notepad", executable_patterns=["notepad.exe"])

    with patch("tennenanchor.core.lifecycle.user32") as mock_user32:
        mock_user32.IsWindowVisible.return_value = 1
        mock_user32.IsIconic.return_value = 1
        mock_user32.GetWindowTextLengthW.return_value = 18

        def mock_get_text(hwnd, buf, maxlen):
            buf.value = "Untitled - Notepad"
            return len(buf.value)

        def mock_get_rect(hwnd, rect_ref):
            # Typical Win32 minimized window coordinates
            rect_ref._obj.left = -32000
            rect_ref._obj.top = -32000
            rect_ref._obj.right = -31840
            rect_ref._obj.bottom = -31972
            return 1

        mock_user32.GetWindowTextW.side_effect = mock_get_text
        mock_user32.GetWindowRect.side_effect = mock_get_rect
        mock_user32.EnumWindows.side_effect = lambda cb, lp: (cb(4321, lp), 1)[1]

        assert broker.find_app_window(profile) == 4321


def test_dpi_clamp_rect_to_screen():
    """Verifies maximized windows with -8px borders clamp cleanly inside virtual desktop bounds."""
    with patch("tennenanchor.core.dpi.get_screen_metrics", return_value={"left": 0, "top": 0, "width": 1920, "height": 1080, "monitors": 1}):
        clamped = clamp_rect_to_screen(-8, -8, 1936, 1096)
        assert clamped == {"left": 0, "top": 0, "width": 1920, "height": 1080}


def test_recorder_handles_mixed_frame_sizes(tmp_path: Path):
    """Verifies GIF compilation succeeds when the target window resizes mid-recording."""
    rec = WindowScopedRecorder(output_dir=tmp_path, fps=4.0, max_width=320)
    rec._raw_frames = [
        (Image.new("RGB", (640, 480), (20, 30, 40)), "Step 1"),
        (Image.new("RGB", (800, 400), (50, 60, 70)), "Step 2 (resized)"),
    ]
    out_gif = rec.stop(filename_prefix="mixed_sizes")
    assert out_gif is not None and out_gif.exists()
    with Image.open(out_gif) as img:
        assert img.n_frames == 2


# ---------------------------------------------------------------------------
# 6. Policy Engine Security (Safe AST Eval) & Controller Error Propagation
# ---------------------------------------------------------------------------

def test_policy_safe_eval_blocks_sandbox_escape():
    """Security: ConditionNode expression evaluator must reject attribute/call sandbox escapes."""
    assert safe_eval_expression("index >= 1 and index <= 8", {"index": 4}) is True
    assert safe_eval_expression("mode in ['fast', 'safe']", {"mode": "fast"}) is True

    evil = "().__class__.__base__.__subclasses__()"
    with pytest.raises(ValueError):
        safe_eval_expression(evil, {})

    cond = ConditionNode("c_evil", {"type": "expression", "expr": evil})
    ctx = ExecutionContext(params={}, controller=MagicMock(), parser=MagicMock())
    assert cond.tick(ctx) == NodeStatus.FAILURE


def test_policy_action_node_fails_on_controller_error():
    """Regression: ActionNode must return FAILURE if DesktopController blocks or errors."""
    mock_ctrl = MagicMock()
    mock_ctrl.hotkey.return_value = {"status": "error", "error": "SAFETY_BLOCKED"}
    ctx = ExecutionContext(params={}, controller=mock_ctrl, parser=MagicMock())
    node = ActionNode("a_bad", {"type": "hotkey", "keys": ["alt", "f4"], "wait_ms": 0})
    assert node.tick(ctx) == NodeStatus.FAILURE


# ---------------------------------------------------------------------------
# 7. EDA Normalization, Multi-Pin Layout Solver, Orchestrator Error Handling
# ---------------------------------------------------------------------------

def test_synthesize_circuit_handles_llm_parameter_aliases(tmp_path: Path):
    """Regression: LLM alias keys (v_in, ind_uh, c_out_uf, r1_kohm, etc.) must synthesize without TypeError."""
    res_bb = synthesize_circuit_topology(
        circuit_type="buck_boost",
        params={"v_in": 12.0, "ind_uh": 100.0, "c_out_uf": 47.0, "r_load_ohm": 20.0, "unknown_param": 999},
        output_path=tmp_path / "bb.asc",
    )
    assert res_bb["status"] == "ok"
    assert (tmp_path / "bb.asc").exists()

    res_sk = synthesize_circuit_topology(
        circuit_type="sallen_key_hpf",
        params={"r1_kohm": 10.0, "r2_kohm": 10.0, "c1_nf": 10.0, "c2_nf": 10.0},
        output_path=tmp_path / "sk.asc",
    )
    assert res_sk["status"] == "ok"
    assert CircuitLinter().lint_file(tmp_path / "sk.asc")["is_clean"] is True


def test_layout_solver_multi_pin_net_and_output_stage(tmp_path: Path):
    """Verifies passive nets with 3 pins (e.g. RC + load resistor) route cleanly with 0 floating pins."""
    g = CircuitGraph(name="rc_with_load")
    g.add_component("Vin", "voltage", value="0", value2="AC 1", role="source", rotation="R0")
    g.add_component("R1", "res", value="10k", role="input", rotation="R90")
    g.add_component("C1", "cap", value="100n", role="shunt_gnd", rotation="R0")
    g.add_component("Rload", "res", value="100k", role="output", rotation="R0")

    g.connect("VIN", "Vin", "+")
    g.connect("0", "Vin", "-")
    g.connect("VIN", "R1", "A")
    g.connect("VOUT", "R1", "B")
    g.connect("VOUT", "C1", "A")
    g.connect("VOUT", "Rload", "A")
    g.connect("0", "C1", "B")
    g.connect("0", "Rload", "B")

    sch = EmergentLayoutSolver().solve(g)
    out = tmp_path / "rc_load.asc"
    sch.save(out)
    lint = CircuitLinter().lint_file(out)
    assert lint["is_clean"] is True
    assert lint["quality_score"] == 100


def test_orchestrator_aborts_simulation_when_open_fails_and_plots_trace_on_success(tmp_path: Path):
    """Verifies MethodOrchestrator checks open_schematic failure and runs plot_trace when sim succeeds."""
    client = OpenRouterClient(api_key="sk-or-test")
    mock_runner = MagicMock()
    mock_profile = MagicMock()
    mock_profile.recipes = {"open_schematic": object(), "run_simulation": object(), "plot_trace": object()}
    mock_runner.registry.get.return_value = mock_profile
    mock_tracker = MagicMock()

    out_asc = tmp_path / "orch.asc"
    plan = {
        "circuit_type": "rc_filter",
        "params": {"r_kohm": 10, "c_nf": 100},
        "output_path": str(out_asc),
        "run_simulation": True,
        "plot_trace": "V(vout)",
    }

    # Case 1: open_schematic fails -> must NOT call run_simulation
    mock_runner.execute.return_value = {"status": "error", "error": "Dialog failed"}
    orch = MethodOrchestrator(client=client, tracker=mock_tracker, runner=mock_runner)
    with patch.object(client, "plan_eda_goal", return_value=plan):
        res_err = orch.run_goal("test rc")
    assert res_err["status"] == "error"
    assert mock_runner.execute.call_count == 1

    # Case 2: open + sim + plot_trace succeed
    mock_runner.execute.reset_mock()
    mock_runner.execute.side_effect = [
        {"status": "ok", "pinned_hwnd": 555},
        {"status": "ok", "pinned_hwnd": 555},
        {"status": "ok", "pinned_hwnd": 555},
    ]
    with patch.object(client, "plan_eda_goal", return_value=plan):
        res_ok = orch.run_goal("test rc")
    assert res_ok["status"] == "completed"
    assert mock_runner.execute.call_count == 3
    assert [s["step"] for s in res_ok["steps"]] == [
        "design_circuit", "lint_circuit", "open_schematic", "run_simulation", "plot_trace"
    ]


# ---------------------------------------------------------------------------
# 8. MCP Server Protocol Compliance & Typing Verification
# ---------------------------------------------------------------------------

def test_mcp_json_rpc_edge_cases_and_typing(tmp_path: Path):
    """Verifies JSON-RPC 2.0 compliance, all 10 tools, and clean type hint resolution."""
    # Ensure typing hints resolve with zero NameError (regression for missing Union/Any/Dict imports)
    hints_mcp = typing.get_type_hints(mcp_server.handle_desktop_escalate)
    assert "return" in hints_mcp
    hints_lint = typing.get_type_hints(CircuitLinter.lint_file)
    assert "asc_path" in hints_lint
    hints_synth = typing.get_type_hints(synthesize_circuit_topology)
    assert "params" in hints_synth

    # Non-dict request -> -32600
    resp_invalid = mcp_server.process_json_rpc(["not", "an", "object"])
    assert resp_invalid["error"]["code"] == -32600

    # Unknown notification (no 'id') -> None (JSON-RPC 2.0 spec)
    assert mcp_server.process_json_rpc({"jsonrpc": "2.0", "method": "notifications/custom"}) is None
    assert mcp_server.process_json_rpc({"jsonrpc": "2.0", "method": "unknown/notify"}) is None

    # All 10 tools advertised
    resp_list = mcp_server.process_json_rpc({"jsonrpc": "2.0", "id": 10, "method": "tools/list"})
    assert len(resp_list["result"]["tools"]) == 10

    # End-to-end tool call: design + lint via MCP
    asc_out = tmp_path / "mcp_rc.asc"
    resp_design = mcp_server.process_json_rpc({
        "jsonrpc": "2.0",
        "id": 11,
        "method": "tools/call",
        "params": {
            "name": "app_design_circuit",
            "arguments": {"circuit_type": "rc_filter", "params": {"r_kohm": 4.7, "c_nf": 100}, "output_path": str(asc_out)},
        },
    })
    assert resp_design["result"]["isError"] is False
    assert asc_out.exists()

    resp_lint = mcp_server.process_json_rpc({
        "jsonrpc": "2.0",
        "id": 12,
        "method": "tools/call",
        "params": {"name": "app_lint_circuit", "arguments": {"path": str(asc_out)}},
    })
    assert resp_lint["result"]["isError"] is False
    assert "100/100" in resp_lint["result"]["content"][0]["text"]


# ---------------------------------------------------------------------------
# 9. Multi-Module Hierarchical 5-Bit Pipelined ADC & MDI Modal Guard
# ---------------------------------------------------------------------------

def test_pipelined_adc_hierarchical_synthesis_and_drc(tmp_path: Path):
    """Verifies 3-level hierarchical 5-Bit Pipelined ADC synthesis produces 14 files and 100/100 DRC across all 7 sheets."""
    res = synthesize_circuit_topology(
        circuit_type="pipeline_adc",
        params={"fs_khz": 200.0, "fin_khz": 2.0, "vref": 1.0, "v_in": 0.9},
        output_path=tmp_path / "pipelined_adc_run",
    )
    assert res["status"] == "ok"
    assert res["circuit_type"] == "pipelined_adc"
    assert res["is_hierarchical"] is True
    assert res["schematics_count"] == 7
    assert len(res["files"]) == 14

    top_path = Path(res["top_path"])
    assert top_path.exists()
    assert top_path.name == "top_pipelined_adc.asc"
    assert (top_path.parent / "top_pipelined_adc.plt").exists()

    # Check parametric scaling propagated into clk_gen and top-level directives
    clk_text = (top_path.parent / "clk_gen.asc").read_text(encoding="utf-8")
    assert "5.00u" in clk_text  # 1000 / 200kHz = 5.00us period
    top_text = top_path.read_text(encoding="utf-8")
    assert "SINE(0 0.900 2.0k)" in top_text
    assert ".meas TRAN ENOB_BITS" in top_text

    # Every single one of the 7 hierarchical .asc sheets must pass DRC at 100/100
    linter = CircuitLinter()
    asc_files = sorted(top_path.parent.glob("*.asc"))
    assert len(asc_files) == 7
    for asc in asc_files:
        report = linter.lint_file(asc)
        assert report["is_clean"] is True, f"{asc.name} failed DRC: {report}"
        assert report["quality_score"] == 100, f"{asc.name} score={report['quality_score']}"
        assert report["unconnected_pins"] == [], f"{asc.name} floating pins: {report['unconnected_pins']}"
        assert report["collisions"] == [], f"{asc.name} collisions: {report['collisions']}"


def test_circuit_linter_native_sw_pinout_rotations():
    """Verifies CircuitLinter's sw symbol geometry matches LTspice native sw.asy across R0/R90/R180/R270."""
    from tennenanchor.core.circuit_linter import get_symbol_pins_and_bbox

    pins_r0, _ = get_symbol_pins_and_bbox("sw", 100, 100, "R0")
    assert {n: (px, py) for n, px, py in pins_r0} == {"A": (100, 116), "B": (100, 196), "NC+": (52, 180), "NC-": (52, 132)}

    pins_r90, _ = get_symbol_pins_and_bbox("sw", 560, 208, "R90")
    assert {n: (px, py) for n, px, py in pins_r90} == {"A": (544, 208), "B": (464, 208), "NC+": (480, 160), "NC-": (528, 160)}


def test_interruption_handler_ignores_mdi_window_chrome_buttons():
    """Regression: LTspice MDI child panes with Minimize/Maximize/Close must NOT trigger false modal interception."""
    from types import SimpleNamespace

    resolver = UniversalDialogResolver(controller=MagicMock())

    class _Rect:
        def __init__(self, l: int, t: int, w: int, h: int) -> None:
            self.left, self.top = l, t
            self._w, self._h = w, h
        def width(self) -> int:
            return self._w
        def height(self) -> int:
            return self._h

    mdi_pane = SimpleNamespace(ControlTypeName="WindowControl", ClassName="MDIClientPane", AutomationId="", Name="top_pipelined_adc.raw")
    chrome_btns = [
        SimpleNamespace(ControlTypeName="ButtonControl", Name="Minimize", AutomationId="Minimize", BoundingRectangle=_Rect(10, 10, 24, 24), IsOffscreen=False),
        SimpleNamespace(ControlTypeName="ButtonControl", Name="Maximize", AutomationId="Maximize", BoundingRectangle=_Rect(40, 10, 24, 24), IsOffscreen=False),
        SimpleNamespace(ControlTypeName="ButtonControl", Name="Close", AutomationId="Close", BoundingRectangle=_Rect(70, 10, 24, 24), IsOffscreen=False),
    ]
    real_modal = SimpleNamespace(ControlTypeName="WindowControl", ClassName="ContentDialog", AutomationId="ContentDialog", Name="Unsaved Changes")
    real_btns = [
        SimpleNamespace(ControlTypeName="TextControl", Name="Save changes?", AutomationId="", BoundingRectangle=_Rect(10, 10, 100, 20), IsOffscreen=False),
        SimpleNamespace(ControlTypeName="ButtonControl", Name="Don't Save", AutomationId="SecondaryButton", BoundingRectangle=_Rect(20, 50, 80, 30), IsOffscreen=False),
    ]

    fake_auto = MagicMock()
    fake_auto.ControlFromHandle.return_value = MagicMock()

    # Case 1: Only MDI pane with window chrome buttons -> must return None
    def _walk_mdi(node, includeTop=False, maxDepth=6):
        if node is mdi_pane:
            return [(b, 1) for b in chrome_btns]
        return [(mdi_pane, 1)]

    fake_auto.WalkControl.side_effect = _walk_mdi
    with patch.dict("sys.modules", {"uiautomation": fake_auto}):
        assert resolver._detect_uia_content_dialog(1234, "LTspice - top.asc", "LTspiceFrame", 999) is None

    # Case 2: Genuine ContentDialog with action button -> must detect DialogInfo
    def _walk_modal(node, includeTop=False, maxDepth=6):
        if node is real_modal:
            return [(b, 1) for b in real_btns]
        return [(real_modal, 1)]

    fake_auto.WalkControl.side_effect = _walk_modal
    with patch.dict("sys.modules", {"uiautomation": fake_auto}):
        dlg = resolver._detect_uia_content_dialog(1234, "Notepad", "Notepad", 999)
        assert dlg is not None
        assert dlg.button_texts == ["Don't Save"]

