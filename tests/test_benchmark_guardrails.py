"""Regression tests for benchmark-derived guardrails, twin_t_notch, and learned workspace customizations."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from tennenanchor.core.app_ast import AppProfile, AppRecipe, RecipeStep
from tennenanchor.core.circuit_builder import synthesize_circuit_topology
from tennenanchor.core.circuit_linter import CircuitLinter
from tennenanchor.core.dpi import is_desktop_locked
from tennenanchor.core.interruption_handler import UniversalDialogResolver
from tennenanchor.core.mcp_schemas import TOOLS
from tennenanchor.core.playbook_runner import PlaybookRunner
from tennenanchor.core.struggle_tracker import StruggleTracker
from tennenanchor.eda.schematic_ast import LTspiceSchematic
from tennenanchor.perception.screenshot_escalator import ScreenshotEscalator


def test_is_desktop_locked_detects_logonui():
    """Verifies is_desktop_locked returns True iff LogonUI.exe is present in process list."""
    proc_unlocked = [SimpleNamespace(info={"name": "explorer.exe"}), SimpleNamespace(info={"name": "LTspice.exe"})]
    proc_locked = [SimpleNamespace(info={"name": "explorer.exe"}), SimpleNamespace(info={"name": "LogonUI.exe"})]

    with patch("psutil.process_iter", return_value=proc_unlocked):
        assert is_desktop_locked() is False
    with patch("psutil.process_iter", return_value=proc_locked):
        assert is_desktop_locked() is True


def test_playbook_runner_and_escalator_fail_fast_when_desktop_locked(tmp_path: Path):
    """Verifies PlaybookRunner and ScreenshotEscalator abort with DESKTOP_LOCKED without polluting friction ledger."""
    tracker = StruggleTracker(ledger_path=tmp_path / "ledger.json")
    profile = AppProfile(
        app_id="ltspice",
        name="LTspice",
        recipes={
            "open_schematic": AppRecipe(
                recipe_id="open_schematic",
                name="Open",
                description="",
                steps=[RecipeStep(action="hotkey", keys=["ctrl", "o"])],
            )
        },
    )
    mock_broker = MagicMock()
    runner = PlaybookRunner(controller=MagicMock(), parser=MagicMock(), tracker=tracker, broker=mock_broker)

    with patch("tennenanchor.core.playbook_runner.is_desktop_locked", return_value=True):
        res = runner.execute(profile, "open_schematic")

    assert res["status"] == "error"
    assert "DESKTOP_LOCKED" in res["error"]
    assert res["steps_completed"] == 0
    mock_broker.find_app_window.assert_not_called()
    assert tracker.get_events("ltspice") == []

    esc = ScreenshotEscalator()
    with patch("tennenanchor.perception.screenshot_escalator.is_desktop_locked", return_value=True):
        cap = esc.capture(target="active_window")
    assert cap["status"] == "error"
    assert "DESKTOP_LOCKED" in cap["reason"]


def test_dismiss_stale_log_windows_closes_only_target_pid_log_window():
    """Verifies dismiss_stale_log_windows posts WM_CLOSE only to target_pid's SPICE Output/Error Log windows."""
    resolver = UniversalDialogResolver(controller=MagicMock())
    fake_windows = {
        101: (5000, "LTspice - top.asc"),
        102: (5000, "SPICE Output Log - twin_t_notch.log"),
        103: (9999, "SPICE Output Log - other_pid.log"),
        104: (5000, "SPICE Error Log"),
    }

    with patch("tennenanchor.core.interruption_handler.user32") as mock_u32, \
         patch("tennenanchor.core.interruption_handler.win32gui.PostMessage") as mock_post:
        mock_u32.IsWindowVisible.return_value = 1

        def _get_pid(hwnd, pid_ref):
            pid_ref._obj.value = fake_windows[hwnd][0]
            return 1

        def _get_len(hwnd):
            return len(fake_windows[hwnd][1])

        def _get_txt(hwnd, buf, maxlen):
            buf.value = fake_windows[hwnd][1]
            return len(buf.value)

        def _enum_wins(cb, lp):
            for h in fake_windows:
                cb(h, lp)
            return 1

        mock_u32.GetWindowThreadProcessId.side_effect = _get_pid
        mock_u32.GetWindowTextLengthW.side_effect = _get_len
        mock_u32.GetWindowTextW.side_effect = _get_txt
        mock_u32.EnumWindows.side_effect = _enum_wins

        closed = resolver.dismiss_stale_log_windows(target_pid=5000)

    assert closed == 2
    closed_hwnds = [call.args[0] for call in mock_post.call_args_list]
    assert closed_hwnds == [102, 104]


def test_circuit_linter_detects_spice_meas_pitfalls(tmp_path: Path):
    """Verifies CircuitLinter warns on nested aggregates inside .meas WHEN and AC PARAM without meascplxfmt=cartesian."""
    sch = LTspiceSchematic(sheet_width=800, sheet_height=600)
    sch.add_directive(80, 100, ".ac dec 50 10 100k")
    sch.add_directive(80, 130, ".meas AC f_bad FIND frequency WHEN mag(V(VOUT))=min(mag(V(VOUT)))")
    sch.add_directive(80, 160, ".meas AC depth PARAM 20*log10(gain_lf/notch_min)")
    bad_path = tmp_path / "bad_meas.asc"
    sch.save(bad_path)

    r_bad = CircuitLinter().lint_file(bad_path)
    joined = "\n".join(r_bad["warnings"])
    assert "nested aggregate" in joined
    assert "meascplxfmt=cartesian" in joined

    sch2 = LTspiceSchematic(sheet_width=800, sheet_height=600)
    sch2.add_directive(80, 100, ".options meascplxfmt=cartesian")
    sch2.add_directive(80, 130, ".ac dec 50 10 100k")
    sch2.add_directive(80, 160, ".meas AC depth PARAM 20*log10(gain_lf/notch_min)")
    good_path = tmp_path / "good_meas.asc"
    sch2.save(good_path)

    r_good = CircuitLinter().lint_file(good_path)
    assert r_good["warnings"] == []


def test_promoted_twin_t_notch_synthesis_schema_and_drc(tmp_path: Path):
    """Verifies twin_t_notch is registered in schemas and synthesizes with 100/100 DRC and 0 warnings."""
    design_tool = next(t for t in TOOLS if t["name"] == "app_design_circuit")
    assert "twin_t_notch" in design_tool["inputSchema"]["properties"]["circuit_type"]["enum"]

    out_asc = tmp_path / "notch.asc"
    res = synthesize_circuit_topology("twin_t_notch", params={"f_notch_hz": 2000.0}, output_path=out_asc)
    assert res["status"] == "ok"
    assert out_asc.exists()
    asc_text = out_asc.read_text(encoding="utf-8")
    assert ".options meascplxfmt=cartesian" in asc_text
    assert "UniversalOpAmp2" in asc_text
    assert "Vpos" in asc_text and "Vneg" in asc_text

    report = CircuitLinter().lint_file(out_asc)
    assert report["is_clean"] is True
    assert report["quality_score"] == 100
    assert report["warnings"] == []


def test_learned_rules_and_skill_conform_to_agy_customizations():
    """Verifies AGENTS.md stays well under 24 KB and eda-hierarchical-design SKILL.md has valid frontmatter."""
    agents_path = Path("AGENTS.md")
    assert agents_path.exists()
    assert agents_path.stat().st_size < 24000
    agents_txt = agents_path.read_text(encoding="utf-8")
    assert "Rule 6: Verify Electrical Specs in `.log`" in agents_txt
    assert "Rule 7: Model Tier Selection & Locked-Desktop Fail-Fast" in agents_txt

    skill_path = Path(".agents/skills/eda-hierarchical-design/SKILL.md")
    assert skill_path.exists()
    skill_txt = skill_path.read_text(encoding="utf-8")
    assert skill_txt.startswith("---\n")
    assert "name: eda-hierarchical-design" in skill_txt
    assert "description:" in skill_txt
