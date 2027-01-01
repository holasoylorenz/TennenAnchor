"""Unit tests for upgraded CircuitLinter, parametric flat topologies, and 3-level hierarchical circuits."""

from __future__ import annotations

from pathlib import Path

from tennenanchor.core.circuit_builder import (
    LTspiceSchematic,
    build_bandpass_filter_schematic,
    build_hierarchical_active_filter_schematic,
    build_sallen_key_hpf_schematic,
    build_voltage_reference_schematic,
    build_wien_bridge_oscillator_schematic,
    synthesize_circuit_topology,
)
from tennenanchor.core.circuit_linter import CircuitLinter, get_symbol_pins_and_bbox


def test_circuit_linter_full_rotations():
    """Verifies get_symbol_pins_and_bbox handles R180, R270, and M0/M180 for standard symbols."""
    res_r180, _ = get_symbol_pins_and_bbox("res", 100, 100, "R180")
    assert {n: (px, py) for n, px, py in res_r180} == {"A": (84, 84), "B": (84, 4)}

    cap_r180, _ = get_symbol_pins_and_bbox("cap", 100, 100, "R180")
    assert {n: (px, py) for n, px, py in cap_r180} == {"A": (84, 100), "B": (84, 36)}

    diode_r270, _ = get_symbol_pins_and_bbox("diode", 528, 80, "R270")
    assert {n: (px, py) for n, px, py in diode_r270} == {"A": (528, 64), "K": (592, 64)}

    oa_m0, _ = get_symbol_pins_and_bbox("OpAmps\\UniversalOpAmp2", 200, 200, "M0")
    assert {n: (px, py) for n, px, py in oa_m0} == {
        "IN+": (232, 216),
        "IN-": (232, 184),
        "V+": (200, 168),
        "V-": (200, 232),
        "OUT": (168, 200),
    }


def test_circuit_linter_undriven_rail_and_shorted_component_warnings(tmp_path: Path):
    """Verifies CircuitLinter warns on undriven supply rails and wires bridging 2-pin passives."""
    sch = LTspiceSchematic(sheet_width=800, sheet_height=600)
    sch.add_symbol("res", 160, 160, "R90", inst_name="R1", value="10k")
    # Wire runs straight through both pins (64, 176) and (144, 176)
    sch.add_wire(48, 176, 176, 176)
    sch.add_flag(48, 176, "+15V")
    sch.add_directive(80, 320, ".ac dec 10 10 10k")
    out_asc = tmp_path / "bad_warnings.asc"
    sch.save(out_asc)

    report = CircuitLinter().lint_file(out_asc)
    assert report["is_clean"] is True  # warnings are non-fatal
    warnings_text = "\n".join(report["warnings"])
    assert "undriven supply rail '+15V'" in warnings_text
    assert "Shorted 2-pin component 'R1'" in warnings_text


def test_parametric_flat_topologies_clean_and_accurate(tmp_path: Path):
    """Verifies parametric sizing, explicit supply rails, and 100/100 DRC with zero warnings."""
    linter = CircuitLinter()

    sk = build_sallen_key_hpf_schematic(fc_khz=2.0)
    sk_path = tmp_path / "sk_2k.asc"
    sk.save(sk_path)
    sk_text = sk_path.read_text(encoding="utf-8")
    assert "11.25k" in sk_text
    assert "Vpos" in sk_text and "Vneg" in sk_text
    r_sk = linter.lint_file(sk_path)
    assert r_sk["is_clean"] and r_sk["quality_score"] == 100 and r_sk["warnings"] == []

    bp = build_bandpass_filter_schematic(f0_khz=5.0, q=2.0, gain=2.0)
    bp_path = tmp_path / "bp_5k.asc"
    bp.save(bp_path)
    bp_text = bp_path.read_text(encoding="utf-8")
    assert "3.18k" in bp_text  # R1 = Q / (2*pi*5k*10n*2) = 3.18k
    assert "Vpos" in bp_text and "Vneg" in bp_text
    r_bp = linter.lint_file(bp_path)
    assert r_bp["is_clean"] and r_bp["quality_score"] == 100 and r_bp["warnings"] == []

    vref = build_voltage_reference_schematic(vin_v=12.0, vref_v=3.3)
    vref_path = tmp_path / "vref_3v3.asc"
    vref.save(vref_path)
    assert "Bv=3.300" in vref_path.read_text(encoding="utf-8")
    r_vr = linter.lint_file(vref_path)
    assert r_vr["is_clean"] and r_vr["quality_score"] == 100 and r_vr["warnings"] == []

    wien = build_wien_bridge_oscillator_schematic(f0_khz=1.0)
    wien_path = tmp_path / "wien_1k.asc"
    wien.save(wien_path)
    r_w = linter.lint_file(wien_path)
    assert r_w["is_clean"] and r_w["quality_score"] == 100 and r_w["warnings"] == []


def test_hierarchical_pll_and_instrumentation_afe_synthesis_and_drc(tmp_path: Path):
    """Verifies 3-level PLL and Instrumentation AFE synthesis and full hierarchical DRC + port parity."""
    linter = CircuitLinter()

    res_pll = synthesize_circuit_topology(
        "pll_synthesizer",
        params={"f_ref_khz": 100.0, "div_n": 4, "f_bw_khz": 5.0},
        output_path=tmp_path / "pll",
    )
    assert res_pll["status"] == "ok"
    assert res_pll["is_hierarchical"] is True
    assert res_pll["schematics_count"] == 5

    h_pll = linter.lint_hierarchy(res_pll["top_path"])
    assert h_pll["status"] == "ok"
    assert h_pll["sheets_count"] == 5
    assert h_pll["max_depth"] == 3
    assert h_pll["is_clean"] is True
    assert h_pll["min_quality_score"] == 100
    assert h_pll["port_mismatches"] == []
    assert h_pll["warnings"] == []

    res_afe = synthesize_circuit_topology(
        "instrumentation_afe",
        params={"gain": 10.0, "fc_khz": 5.0},
        output_path=tmp_path / "afe",
    )
    assert res_afe["status"] == "ok"
    assert res_afe["is_hierarchical"] is True
    assert res_afe["schematics_count"] == 4

    h_afe = linter.lint_hierarchy(res_afe["top_path"])
    assert h_afe["status"] == "ok"
    assert h_afe["sheets_count"] == 4
    assert h_afe["max_depth"] == 3
    assert h_afe["is_clean"] is True
    assert h_afe["min_quality_score"] == 100
    assert h_afe["port_mismatches"] == []
    assert h_afe["warnings"] == []

    # Verify lint_hierarchy detects a missing port flag mismatch on a sub-block
    sub_asc = Path(res_afe["files"]["opamp_stage.asc"])
    text = sub_asc.read_text(encoding="utf-8").replace("FLAG 432 240 OUT", "FLAG 432 240 OUT_BROKEN")
    sub_asc.write_text(text, encoding="utf-8")
    h_broken = linter.lint_hierarchy(res_afe["top_path"])
    assert h_broken["is_clean"] is False
    assert any(m["block"] == "opamp_stage" and "OUT" in m["missing_ports"] for m in h_broken["port_mismatches"])


def test_lint_hierarchy_passes_on_pipelined_adc():
    """Verifies existing 3-level pipelined_adc hierarchy passes recursive lint_hierarchy at 100/100."""
    top_adc = Path("outputs/hierarchical/pipelined_adc/top_pipelined_adc.asc")
    if not top_adc.exists():
        return
    h = CircuitLinter().lint_hierarchy(top_adc)
    assert h["status"] == "ok"
    assert h["max_depth"] == 3
    assert h["is_clean"] is True
    assert h["min_quality_score"] == 100
    assert h["port_mismatches"] == []


def test_hierarchical_active_filter_and_class_d_zero_warnings(tmp_path: Path):
    """Regression: hierarchical_filter (fixed Cfb + rails) and top_class_d (fixed LC filter) have 0 warnings."""
    linter = CircuitLinter()
    top_af, sub_af = build_hierarchical_active_filter_schematic(output_dir=tmp_path)
    assert top_af is not None and sub_af is not None
    r_top = linter.lint_file(tmp_path / "top_active_filter.asc")
    assert r_top["is_clean"] is True
    assert r_top["quality_score"] == 100
    assert r_top["warnings"] == []

    top_cd = Path("outputs/hierarchical/top_class_d.asc")
    if top_cd.exists():
        h_cd = linter.lint_hierarchy(top_cd)
        assert h_cd["is_clean"] is True
        assert h_cd["min_quality_score"] == 100
        assert h_cd["port_mismatches"] == []
        assert h_cd["warnings"] == []
