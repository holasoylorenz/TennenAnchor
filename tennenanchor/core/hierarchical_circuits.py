"""
Multi-Level (3-Level) Hierarchical Mixed-Signal & Analog Circuit Builders for LTspice.

1. `generate_pll_synthesizer_system`:
   3-Level Type-II Phase-Locked Loop Frequency Synthesizer (10 files):
   - Level 3 (Leaf): `loop_filter.asy/.asc`, `vco_core.asy/.asc`
   - Level 2 (Subsystems): `phase_det_filter.asy/.asc`, `vco_divider.asy/.asc`
   - Level 1 (Top): `top_pll_synthesizer.asc` + `top_pll_synthesizer.plt`

2. `generate_instrumentation_afe_system`:
   3-Level 3-Op-Amp Instrumentation Amplifier + 2nd-Order Butterworth AAF (8 files):
   - Level 3 (Leaf): `opamp_stage.asy/.asc`
   - Level 2 (Subsystems): `ina_3opamp.asy/.asc`, `aaf_butterworth.asy/.asc`
   - Level 1 (Top): `top_instrumentation_afe.asc` + `top_instrumentation_afe.plt`
"""

from __future__ import annotations

import math
from pathlib import Path
from typing import Dict, List, Tuple, Union

from tennenanchor.core.circuit_builder import _add_dual_rails, _fmt_eng
from tennenanchor.eda.schematic_ast import LTspiceSchematic


def _build_block_asy(
    half_w: int,
    half_h: int,
    title_lines: List[str],
    pins: List[Tuple[str, int, int, str]],
) -> str:
    """Builds a clean LTspice Version 4 BLOCK symbol (.asy) on a 16-pixel grid."""
    lines = [
        "Version 4",
        "SymbolType BLOCK",
        f"RECTANGLE Normal {half_w} {half_h} {-half_w} {-half_h}",
    ]
    n_lines = len(title_lines)
    start_y = -((n_lines - 1) * 14)
    for idx, text in enumerate(title_lines):
        lines.append(f"TEXT 0 {start_y + idx * 28} Center 2 {text}")

    for order, (pname, px, py, align) in enumerate(pins, 1):
        offset = 8 if align != "NONE" else 0
        lines.append(f"PIN {px} {py} {align} {offset}")
        lines.append(f"PINATTR PinName {pname}")
        lines.append(f"PINATTR SpiceOrder {order}")

    return "\n".join(lines) + "\n"


def generate_pll_synthesizer_system(
    target_dir: Union[Path, str] = "outputs/hierarchical/pll_synthesizer",
    f_ref_khz: float = 100.0,
    div_n: int = 4,
    f_bw_khz: float = 5.0,
) -> Dict[str, Path]:
    """
    Generates a 3-level hierarchical Type-II PLL Frequency Synthesizer
    (4 .asy symbols, 5 .asc schematics, 1 .plt waveform layout).
    """
    out = Path(target_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    generated: Dict[str, Path] = {}

    f_ref_hz = max(100.0, float(f_ref_khz) * 1e3)
    div_val = max(1, int(div_n))
    f_out_target = div_val * f_ref_hz
    f_free = 0.9 * f_out_target
    kvco = 0.5 * f_out_target  # Exact theoretical lock VCTRL = 0.200 V

    omega_n = 2.0 * math.pi * max(50.0, float(f_bw_khz) * 1e3)
    gm_cp = 10e-3
    kv_div = 2.0 * math.pi * (kvco / div_val)
    c_i = (gm_cp * kv_div) / (omega_n ** 2)
    r_z = (2.0 * 0.7071) / (omega_n * c_i)
    c_p = c_i / 10.0

    # =========================================================================
    # LEVEL 3 (Leaf 1): loop_filter — Charge-Pump & Type-II Lead-Lag Loop Filter
    # =========================================================================
    lf_asy = _build_block_asy(
        half_w=80,
        half_h=48,
        title_lines=["LOOP FILTER", "Type-II CP"],
        pins=[
            ("IN", -80, 0, "NONE"),
            ("OUT", 80, 0, "NONE"),
            ("COM", 0, 48, "NONE"),
        ],
    )
    (out / "loop_filter.asy").write_text(lf_asy, encoding="utf-8")
    generated["loop_filter.asy"] = out / "loop_filter.asy"

    lf = LTspiceSchematic(sheet_width=1000, sheet_height=600, grid_size=16)
    # Input termination R_IN
    lf.add_flag(96, 208, "IN")
    lf.add_wire(96, 208, 96, 240)
    lf.add_symbol("res", 80, 224, "R0", inst_name="R_IN", value="10Meg")
    lf.add_wire(96, 320, 96, 384)
    lf.add_flag(96, 384, "COM")

    # G_CP: positive V(IN,COM) injects current into VLF (NC+=COM, NC-=IN -> Out+ sources into VLF)
    lf.add_symbol("g", 272, 192, "R0", inst_name="G_CP", value=f"{gm_cp:g}")
    lf.add_wire(224, 224, 208, 224)
    lf.add_flag(208, 224, "IN")
    lf.add_wire(224, 272, 208, 272)
    lf.add_flag(208, 272, "COM")
    lf.add_wire(272, 288, 272, 384)
    lf.add_flag(272, 384, "COM")

    # Loop filter bus VLF at Y=208
    lf.add_wire(272, 208, 592, 208)
    lf.add_flag(336, 208, "VLF")

    # Shunt ripple capacitor Cp
    lf.add_wire(400, 208, 400, 224)
    lf.add_symbol("cap", 384, 224, "R0", inst_name="C_p", value=_fmt_eng(c_p))
    lf.add_wire(400, 288, 400, 384)
    lf.add_flag(400, 384, "COM")

    # Series zero branch Rz + Ci
    lf.add_symbol("res", 480, 192, "R0", inst_name="R_z", value=_fmt_eng(r_z))
    lf.add_wire(496, 288, 496, 304)
    lf.add_symbol("cap", 480, 304, "R0", inst_name="C_i", value=_fmt_eng(c_i))
    lf.add_wire(496, 368, 496, 384)
    lf.add_flag(496, 384, "COM")

    # High-impedance DC leakage R_leak
    lf.add_wire(592, 208, 592, 240)
    lf.add_symbol("res", 576, 224, "R0", inst_name="R_leak", value="100Meg")
    lf.add_wire(592, 320, 592, 384)
    lf.add_flag(592, 384, "COM")

    # Unity-gain output buffer B_OUT
    lf.add_symbol("bv", 720, 192, "R0", inst_name="B_OUT", value="V=V(VLF,COM)")
    lf.add_wire(720, 208, 816, 208)
    lf.add_flag(816, 208, "OUT")
    lf.add_wire(720, 288, 720, 384)
    lf.add_flag(720, 384, "COM")

    lf.add_comment(96, 448, f"Type-II Charge-Pump Loop Filter (Rz={_fmt_eng(r_z)}, Ci={_fmt_eng(c_i)}, Cp={_fmt_eng(c_p)})")
    lf.save(out / "loop_filter.asc")
    generated["loop_filter.asc"] = out / "loop_filter.asc"

    # =========================================================================
    # LEVEL 3 (Leaf 2): vco_core — Behavioral Phase-Integrating VCO
    # =========================================================================
    vco_asy = _build_block_asy(
        half_w=80,
        half_h=48,
        title_lines=["VCO CORE", f"f0={f_free/1e3:.0f}kHz"],
        pins=[
            ("VCTRL", -80, 0, "NONE"),
            ("VCO_OUT", 80, 0, "NONE"),
            ("PHASE", 0, -48, "NONE"),
            ("COM", 0, 48, "NONE"),
        ],
    )
    (out / "vco_core.asy").write_text(vco_asy, encoding="utf-8")
    generated["vco_core.asy"] = out / "vco_core.asy"

    vco = LTspiceSchematic(sheet_width=900, sheet_height=560, grid_size=16)
    vco.add_flag(112, 192, "VCTRL")
    vco.add_wire(112, 192, 112, 224)
    vco.add_symbol("res", 96, 208, "R0", inst_name="R_CTRL", value="10Meg")
    vco.add_wire(112, 304, 112, 352)
    vco.add_flag(112, 352, "COM")

    vco.add_symbol(
        "bv", 288, 192, "R0", inst_name="B_PHASE",
        value=f"V=idt({f_free:.1f}+{kvco:.1f}*V(VCTRL,COM))",
        windows=["0 24 16 Left 2", "3 24 88 Left 2"],
    )
    vco.add_wire(288, 208, 400, 208)
    vco.add_flag(400, 208, "PHASE")
    vco.add_wire(288, 288, 288, 352)
    vco.add_flag(288, 352, "COM")

    vco.add_symbol(
        "bv", 528, 192, "R0", inst_name="B_OSC",
        value="V=sin(2*pi*V(PHASE,COM))",
        windows=["0 24 16 Left 2", "3 24 88 Left 2"],
    )
    vco.add_wire(528, 208, 640, 208)
    vco.add_flag(640, 208, "VCO_OUT")
    vco.add_wire(528, 288, 528, 352)
    vco.add_flag(528, 352, "COM")

    vco.add_comment(112, 416, f"Linear VCO (f_free={f_free/1e3:.0f}kHz, Kvco={kvco/1e3:.0f}kHz/V)")
    vco.save(out / "vco_core.asc")
    generated["vco_core.asc"] = out / "vco_core.asc"

    # =========================================================================
    # LEVEL 2 (Subsystem 1): phase_det_filter — Mixer PD + Level-3 Loop Filter
    # =========================================================================
    pdf_asy = _build_block_asy(
        half_w=112,
        half_h=64,
        title_lines=["PHASE DET", "& FILTER"],
        pins=[
            ("REF", -112, -32, "NONE"),
            ("FB", -112, 32, "NONE"),
            ("VCTRL", 112, 0, "NONE"),
            ("VPD", 0, -64, "NONE"),
            ("COM", 0, 64, "NONE"),
        ],
    )
    (out / "phase_det_filter.asy").write_text(pdf_asy, encoding="utf-8")
    generated["phase_det_filter.asy"] = out / "phase_det_filter.asy"

    pdf = LTspiceSchematic(sheet_width=950, sheet_height=560, grid_size=16)
    pdf.add_flag(96, 160, "REF")
    pdf.add_wire(96, 160, 96, 192)
    pdf.add_symbol("res", 80, 176, "R0", inst_name="R_REF", value="10Meg")
    pdf.add_wire(96, 272, 96, 368)
    pdf.add_flag(96, 368, "COM")

    pdf.add_flag(192, 160, "FB")
    pdf.add_wire(192, 160, 192, 192)
    pdf.add_symbol("res", 176, 176, "R0", inst_name="R_FB", value="10Meg")
    pdf.add_wire(192, 272, 192, 368)
    pdf.add_flag(192, 368, "COM")

    pdf.add_symbol("bv", 320, 176, "R0", inst_name="B_PD", value="V=2*V(REF,COM)*V(FB,COM)")
    pdf.add_wire(320, 192, 480, 192)
    pdf.add_flag(400, 192, "VPD")
    pdf.add_wire(320, 272, 320, 368)
    pdf.add_flag(320, 368, "COM")

    pdf.add_symbol("loop_filter", 560, 192, "R0", inst_name="X_LF")
    pdf.add_wire(640, 192, 752, 192)
    pdf.add_flag(752, 192, "VCTRL")
    pdf.add_wire(560, 240, 560, 368)
    pdf.add_flag(560, 368, "COM")

    pdf.add_comment(96, 432, "Multiplier Phase Detector + Hierarchical Loop Filter")
    pdf.save(out / "phase_det_filter.asc")
    generated["phase_det_filter.asc"] = out / "phase_det_filter.asc"

    # =========================================================================
    # LEVEL 2 (Subsystem 2): vco_divider — Level-3 VCO + /N Phase Divider
    # =========================================================================
    vdiv_asy = _build_block_asy(
        half_w=112,
        half_h=64,
        title_lines=["VCO + /N", f"N = {div_val}"],
        pins=[
            ("VCTRL", -112, 0, "NONE"),
            ("VCO_OUT", 112, -32, "NONE"),
            ("FB_OUT", 112, 32, "NONE"),
            ("COM", 0, 64, "NONE"),
        ],
    )
    (out / "vco_divider.asy").write_text(vdiv_asy, encoding="utf-8")
    generated["vco_divider.asy"] = out / "vco_divider.asy"

    vdiv = LTspiceSchematic(sheet_width=900, sheet_height=560, grid_size=16)
    vdiv.add_symbol("vco_core", 240, 240, "R0", inst_name="X_VCO")
    vdiv.add_wire(96, 240, 160, 240)
    vdiv.add_flag(96, 240, "VCTRL")
    vdiv.add_wire(320, 240, 464, 240)
    vdiv.add_flag(464, 240, "VCO_OUT")
    vdiv.add_wire_path([(240, 192), (240, 144), (448, 144)])
    vdiv.add_flag(448, 144, "PHASE")
    vdiv.add_wire(240, 288, 240, 384)
    vdiv.add_flag(240, 384, "COM")

    vdiv.add_symbol("bv", 528, 224, "R0", inst_name="B_DIV", value=f"V=cos(2*pi*V(PHASE,COM)/{div_val})")
    vdiv.add_wire(528, 240, 640, 240)
    vdiv.add_flag(640, 240, "FB_OUT")
    vdiv.add_wire(528, 320, 528, 384)
    vdiv.add_flag(528, 384, "COM")

    vdiv.add_comment(96, 448, f"Hierarchical VCO Core + Quadrature /{div_val} Phase Divider")
    vdiv.save(out / "vco_divider.asc")
    generated["vco_divider.asc"] = out / "vco_divider.asc"

    # =========================================================================
    # LEVEL 1 (Top): top_pll_synthesizer.asc
    # =========================================================================
    top = LTspiceSchematic(sheet_width=1160, sheet_height=720, grid_size=16)
    top.add_symbol(
        "voltage", 112, 160, "R0", inst_name="V_REF",
        value=f"SINE(0 1 {f_ref_khz:g}k)",
        windows=["0 24 16 Left 2", "3 24 96 Left 2"],
    )
    top.add_wire(112, 176, 288, 176)
    top.add_flag(192, 176, "REF")
    top.add_wire(112, 256, 112, 352)

    top.add_symbol("phase_det_filter", 400, 208, "R0", inst_name="X_PDF")
    top.add_wire(400, 144, 400, 112)
    top.add_flag(400, 112, "VPD")
    top.add_wire(512, 208, 608, 208)
    top.add_flag(560, 208, "VCTRL")
    top.add_wire(400, 272, 400, 352)

    top.add_symbol("vco_divider", 720, 208, "R0", inst_name="X_VCO_DIV")
    top.add_wire(832, 176, 944, 176)
    top.add_flag(944, 176, "VCO_OUT")
    top.add_wire(720, 272, 720, 352)

    # Feedback FB from X_VCO_DIV.FB_OUT (832, 240) to X_PDF.FB (288, 240)
    top.add_wire_path([(832, 240), (880, 240), (880, 320), (240, 320), (240, 240), (288, 240)])
    top.add_flag(560, 320, "FB")

    # Ground rail
    top.add_wire(112, 352, 720, 352)
    top.add_flag(112, 352, "0")

    t_ref_ms = 1.0 / f_ref_khz
    t_stop_ms = 100.0 * t_ref_ms
    t_meas_start_ms = 75.0 * t_ref_ms
    t_step_ns = max(10.0, (1000.0 / f_out_target) * 1e6 / 25.0)
    directives = [
        f";3-Level Hierarchical Type-II PLL Frequency Synthesizer (f_ref={f_ref_khz:g}kHz, N={div_val}, f_out={f_out_target/1e3:g}kHz)",
        f".tran 0 {t_stop_ms:.3f}m 0 {t_step_ns:.0f}n",
        f".meas TRAN Vctrl_lock AVG V(VCTRL) FROM {t_meas_start_ms:.3f}m TO {t_stop_ms:.3f}m",
        f".meas TRAN Vctrl_rip PP V(VCTRL) FROM {t_meas_start_ms:.3f}m TO {t_stop_ms:.3f}m",
        ".meas TRAN t1 WHEN V(VCO_OUT)=0 RISE=200",
        ".meas TRAN t2 WHEN V(VCO_OUT)=0 RISE=250",
        ".meas TRAN f_vco_meas PARAM 50/(t2-t1)",
    ]
    top.add_directive_block(start_x=112, start_y=416, lines=directives, line_height=32)
    top.save(out / "top_pll_synthesizer.asc")
    generated["top_pll_synthesizer.asc"] = out / "top_pll_synthesizer.asc"

    plt_content = """[Transient Analysis]
{
   Npanes: 3
   Active Pane: 0
   {
      traces: 1 {524290,0,"V(VCTRL)"}
      X: ('m',0,0,0.1,1.0)
   }
   {
      traces: 2 {524290,0,"V(REF)"} {327680,0,"V(FB)"}
      X: ('m',0,0,0.1,1.0)
   }
   {
      traces: 1 {524290,0,"V(VCO_OUT)"}
      X: ('m',0,0,0.1,1.0)
   }
}
"""
    (out / "top_pll_synthesizer.plt").write_text(plt_content, encoding="utf-8")
    generated["top_pll_synthesizer.plt"] = out / "top_pll_synthesizer.plt"

    return generated


def generate_instrumentation_afe_system(
    target_dir: Union[Path, str] = "outputs/hierarchical/instrumentation_afe",
    gain: float = 10.0,
    fc_khz: float = 5.0,
    vcm_v: float = 1.0,
) -> Dict[str, Path]:
    """
    Generates a 3-level hierarchical 3-Op-Amp Instrumentation Amplifier +
    2nd-Order Butterworth Anti-Aliasing Filter (3 .asy, 4 .asc, 1 .plt).
    """
    out = Path(target_dir).resolve()
    out.mkdir(parents=True, exist_ok=True)
    generated: Dict[str, Path] = {}

    gain_val = max(1.5, float(gain))
    r_f_ohm = 10e3
    r_gain_ohm = (2.0 * r_f_ohm) / (gain_val - 1.0)

    fc_hz = max(10.0, float(fc_khz) * 1e3)
    r_aaf_ohm = 10e3
    w_c = 2.0 * math.pi * fc_hz
    # Unity-gain 2nd-order Butterworth LPF (R1=R2=R): C1 = sqrt(2)/(wc*R), C2 = 1/(sqrt(2)*wc*R)
    c1_aaf = math.sqrt(2.0) / (w_c * r_aaf_ohm)
    c2_aaf = 1.0 / (math.sqrt(2.0) * w_c * r_aaf_ohm)

    # =========================================================================
    # LEVEL 3 (Leaf): opamp_stage — Reusable UniversalOpAmp2 Macro Block
    # =========================================================================
    oa_asy = _build_block_asy(
        half_w=64,
        half_h=48,
        title_lines=["OP-AMP", "STAGE"],
        pins=[
            ("INP", -64, 16, "NONE"),
            ("INM", -64, -16, "NONE"),
            ("OUT", 64, 0, "NONE"),
            ("VP", 0, -48, "NONE"),
            ("VN", 0, 48, "NONE"),
        ],
    )
    (out / "opamp_stage.asy").write_text(oa_asy, encoding="utf-8")
    generated["opamp_stage.asy"] = out / "opamp_stage.asy"

    oa = LTspiceSchematic(sheet_width=800, sheet_height=500, grid_size=16)
    oa.add_symbol("OpAmps\\UniversalOpAmp2", 320, 240, "R0", inst_name="U1")
    oa.add_wire(208, 256, 288, 256)
    oa.add_flag(208, 256, "INP")
    oa.add_wire(208, 224, 288, 224)
    oa.add_flag(208, 224, "INM")
    oa.add_wire(320, 208, 320, 144)
    oa.add_flag(320, 144, "VP")
    oa.add_wire(320, 272, 320, 336)
    oa.add_flag(320, 336, "VN")
    oa.add_wire(352, 240, 432, 240)
    oa.add_flag(432, 240, "OUT")
    oa.add_comment(160, 400, "Level-3 Leaf Op-Amp Gain/Buffer Stage (UniversalOpAmp2)")
    oa.save(out / "opamp_stage.asc")
    generated["opamp_stage.asc"] = out / "opamp_stage.asc"

    # =========================================================================
    # LEVEL 2 (Subsystem 1): ina_3opamp — 3-Op-Amp Instrumentation Amplifier
    # =========================================================================
    ina_asy = _build_block_asy(
        half_w=112,
        half_h=64,
        title_lines=["3-OPAMP INA", f"Gain = {gain_val:g}"],
        pins=[
            ("VINP", -112, -32, "NONE"),
            ("VINM", -112, 32, "NONE"),
            ("VOUT", 112, 0, "NONE"),
            ("VP", -48, -64, "NONE"),
            ("VN", 48, -64, "NONE"),
            ("COM", 0, 64, "NONE"),
        ],
    )
    (out / "ina_3opamp.asy").write_text(ina_asy, encoding="utf-8")
    generated["ina_3opamp.asy"] = out / "ina_3opamp.asy"

    ina = LTspiceSchematic(sheet_width=1050, sheet_height=700, grid_size=16)
    # Top input op-amp X_U1 (receives VINM so VO2 - VO1 = +Gain*(VINP - VINM))
    ina.add_symbol("opamp_stage", 240, 208, "R0", inst_name="X_U1")
    ina.add_wire(96, 224, 176, 224)
    ina.add_flag(96, 224, "VINM")
    ina.add_wire_path([(176, 192), (144, 192), (144, 304)])
    ina.add_wire(240, 160, 240, 128)
    ina.add_flag(240, 128, "VP")
    ina.add_wire(240, 256, 240, 288)
    ina.add_flag(240, 288, "VN")

    # Bottom input op-amp X_U2 (receives VINP)
    ina.add_symbol("opamp_stage", 240, 448, "R0", inst_name="X_U2")
    ina.add_wire(96, 464, 176, 464)
    ina.add_flag(96, 464, "VINP")
    ina.add_wire_path([(176, 432), (144, 432), (144, 384)])
    ina.add_wire(240, 400, 240, 368)
    ina.add_flag(240, 368, "VP")
    ina.add_wire(240, 496, 240, 528)
    ina.add_flag(240, 528, "VN")

    # Gain-setting resistor Rgain between X_U1.INM and X_U2.INM
    ina.add_symbol("res", 128, 288, "R0", inst_name="Rgain", value=_fmt_eng(r_gain_ohm))

    # Feedback resistors Rf1 (top) and Rf2 (bottom)
    ina.add_symbol("res", 352, 96, "R0", inst_name="Rf1", value="10k")
    ina.add_wire_path([(368, 112), (144, 112), (144, 192)])
    ina.add_wire_path([(304, 208), (368, 208), (368, 192)])
    ina.add_wire(368, 208, 432, 208)

    ina.add_symbol("res", 352, 464, "R0", inst_name="Rf2", value="10k")
    ina.add_wire_path([(304, 448), (368, 448), (368, 480)])
    ina.add_wire_path([(368, 560), (144, 560), (144, 432)])
    ina.add_wire(368, 448, 432, 448)

    # Difference amplifier stage (R1..R4 = 10k) around X_U3
    ina.add_symbol("res", 528, 192, "R90", inst_name="R1", value="10k")
    ina.add_wire_path([(512, 208), (576, 208), (576, 304), (624, 304)])

    ina.add_symbol("res", 528, 432, "R90", inst_name="R2", value="10k")
    ina.add_wire_path([(512, 448), (576, 448), (576, 336), (624, 336)])

    ina.add_symbol("res", 720, 192, "R90", inst_name="R3", value="10k")
    ina.add_wire(576, 208, 624, 208)
    ina.add_wire_path([(704, 208), (784, 208), (784, 320), (752, 320)])

    ina.add_symbol("res", 560, 464, "R0", inst_name="R4", value="10k")
    ina.add_wire(576, 448, 576, 480)
    ina.add_wire(576, 560, 576, 592)
    ina.add_flag(576, 592, "COM")

    ina.add_symbol("opamp_stage", 688, 320, "R0", inst_name="X_U3")
    ina.add_wire(688, 272, 688, 240)
    ina.add_flag(688, 240, "VP")
    ina.add_wire(688, 368, 688, 400)
    ina.add_flag(688, 400, "VN")
    ina.add_wire(784, 320, 848, 320)
    ina.add_flag(848, 320, "VOUT")

    ina.add_comment(96, 640, f"3-Op-Amp Instrumentation Amplifier (Gain = {gain_val:g}, Rgain = {_fmt_eng(r_gain_ohm)})")
    ina.save(out / "ina_3opamp.asc")
    generated["ina_3opamp.asc"] = out / "ina_3opamp.asc"

    # =========================================================================
    # LEVEL 2 (Subsystem 2): aaf_butterworth — 2nd-Order Butterworth Sallen-Key LPF
    # =========================================================================
    aaf_asy = _build_block_asy(
        half_w=112,
        half_h=64,
        title_lines=["BUTTERWORTH", f"AAF {fc_khz:g}kHz"],
        pins=[
            ("VIN", -112, 0, "NONE"),
            ("VOUT", 112, 0, "NONE"),
            ("VP", -48, -64, "NONE"),
            ("VN", 48, -64, "NONE"),
            ("COM", 0, 64, "NONE"),
        ],
    )
    (out / "aaf_butterworth.asy").write_text(aaf_asy, encoding="utf-8")
    generated["aaf_butterworth.asy"] = out / "aaf_butterworth.asy"

    aaf = LTspiceSchematic(sheet_width=900, sheet_height=560, grid_size=16)
    aaf.add_flag(112, 256, "VIN")
    aaf.add_wire(112, 256, 144, 256)
    aaf.add_symbol("res", 240, 240, "R90", inst_name="R1", value="10k")
    aaf.add_wire(224, 256, 272, 256)
    aaf.add_symbol("res", 368, 240, "R90", inst_name="R2", value="10k")
    aaf.add_wire(352, 256, 480, 256)

    # Feedback capacitor C1 (Vx -> VOUT)
    aaf.add_wire_path([(272, 256), (272, 80), (384, 80)])
    aaf.add_symbol("cap", 384, 96, "R270", inst_name="C1", value=_fmt_eng(c1_aaf))
    aaf.add_wire_path([(448, 80), (656, 80), (656, 240)])

    # Shunt capacitor C2 (IN+ -> COM)
    aaf.add_wire(400, 256, 400, 272)
    aaf.add_symbol("cap", 384, 272, "R0", inst_name="C2", value=_fmt_eng(c2_aaf))
    aaf.add_wire(400, 336, 400, 368)
    aaf.add_flag(400, 368, "COM")

    # Op-amp stage X_U4 in unity-gain configuration
    aaf.add_symbol("opamp_stage", 544, 240, "R0", inst_name="X_U4")
    aaf.add_wire_path([(480, 224), (448, 224), (448, 128), (656, 128)])
    aaf.add_wire(544, 192, 544, 160)
    aaf.add_flag(544, 160, "VP")
    aaf.add_wire(544, 288, 544, 320)
    aaf.add_flag(544, 320, "VN")
    aaf.add_wire(608, 240, 720, 240)
    aaf.add_flag(720, 240, "VOUT")

    aaf.add_comment(112, 432, f"2nd-Order Butterworth Sallen-Key AAF (fc = {fc_khz:g}kHz, C1={_fmt_eng(c1_aaf)}, C2={_fmt_eng(c2_aaf)})")
    aaf.save(out / "aaf_butterworth.asc")
    generated["aaf_butterworth.asc"] = out / "aaf_butterworth.asc"

    # =========================================================================
    # LEVEL 1 (Top): top_instrumentation_afe.asc
    # =========================================================================
    top = LTspiceSchematic(sheet_width=1280, sheet_height=700, grid_size=16)

    # Common-mode + differential input excitation
    top.add_symbol("voltage", 112, 192, "R0", inst_name="Vdiff", value="0", value2="AC 1")
    top.add_wire_path([(112, 208), (112, 176), (240, 176), (240, 224), (320, 224)])
    top.add_flag(176, 176, "VINP")
    top.add_wire(112, 288, 112, 336)

    top.add_symbol("voltage", 112, 320, "R0", inst_name="Vcm", value=f"{vcm_v:g}")
    top.add_wire_path([(112, 336), (240, 336), (240, 288), (320, 288)])
    top.add_flag(176, 336, "VCM")
    top.add_wire(112, 416, 112, 448)

    # Hierarchical INA + AAF chain
    top.add_symbol("ina_3opamp", 432, 256, "R0", inst_name="X_INA")
    top.add_wire(384, 192, 384, 144)
    top.add_flag(384, 144, "+15V")
    top.add_wire(480, 192, 480, 144)
    top.add_flag(480, 144, "-15V")
    top.add_wire(432, 320, 432, 448)
    top.add_wire(544, 256, 672, 256)
    top.add_flag(608, 256, "V_INA")

    top.add_symbol("aaf_butterworth", 784, 256, "R0", inst_name="X_AAF")
    top.add_wire(736, 192, 736, 144)
    top.add_flag(736, 144, "+15V")
    top.add_wire(832, 192, 832, 144)
    top.add_flag(832, 144, "-15V")
    top.add_wire(784, 320, 784, 448)
    top.add_wire(896, 256, 960, 256)
    top.add_flag(960, 256, "VOUT")

    # Ground bus and +/-15V supplies
    top.add_wire(112, 448, 784, 448)
    top.add_flag(112, 448, "0")
    _add_dual_rails(top, x_pos=1040, y_top=192, rail_v=15.0)

    directives = [
        f";3-Level Hierarchical Instrumentation AFE (INA Gain={gain_val:g}, Butterworth AAF fc={fc_khz:g}kHz, Vcm={vcm_v:g}V)",
        ".ac dec 50 1 1Meg",
        ".meas AC gain_ina FIND mag(V(V_INA)) AT 10",
        ".meas AC gain_dc FIND mag(V(VOUT)) AT 10",
        ".meas AC fc_3db WHEN mag(V(VOUT))=0.7071*gain_dc",
    ]
    top.add_directive_block(start_x=112, start_y=496, lines=directives, line_height=32)
    top.save(out / "top_instrumentation_afe.asc")
    generated["top_instrumentation_afe.asc"] = out / "top_instrumentation_afe.asc"

    return generated
