"""
Circuit Schematic Layout & Synthesis Engine for TennenAnchor.

Generates human-grade, aesthetically arranged, grid-aligned LTspice (.asc) schematics:
- Orthogonal power rails (VDD bus at top, Ground at bottom)
- Straight vertical supply-to-ground current trajectories
- Natural left-to-right signal propagation
- Minimal path crossings
- Collision-free, uniformly padded text directive blocks

Supports both:
1. Full CMOS Two-Stage Miller OTA with native MOSFET symbols (PMOS & NMOS).
2. Small-Signal Equivalent Schematic directly visualizing the nodal equations:
   Node 1: gm1*vin + v1/R1 + s*C1*v1 + s*Cc*(v1 - vout) = 0
   Node 2: gm2*v1 + vout/R2 + s*CL*vout + s*Cc*(vout - v1) = 0
"""

from __future__ import annotations

import inspect
import logging
import math
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple, Union

from tennenanchor.eda.schematic_ast import (
    VALID_ROTATIONS,
    Wire,
    Flag,
    Symbol,
    Directive,
    LTspiceSchematic,
)


# ==============================================================================
# Circuit Topologies Synthesizers
# ==============================================================================

def build_cmos_miller_ota_schematic(
    cc_pf: float = 7.0,
    target_gbw_mhz: float = 10.0,
    cl_pf: float = 5.0,
    ibias_ua: float = 50.0,
    vdd_v: float = 3.3,
) -> LTspiceSchematic:
    """
    Synthesizes a visual CMOS Two-Stage Miller OTA in LTspice.
    Uses native transistor symbols (pmos & nmos) with straight vertical paths:
    - Top Rail: VDD horizontal bus at Y=96
    - Bottom Rail: Ground (0) at Y=640
    - Branch 0 (X=160): Ibias reference & M8 diode mirror
    - Branch 1 & 2 (X=272, 384): PMOS mirror loads (M3, M4) & NMOS diff pair (M1, M2) & tail (M5 at X=336)
    - Branch 3 (X=544): PMOS common-source driver (M6) & NMOS load sink (M7)
    - Branch 4 (X=544/640): Miller compensation Cc (spanning X=448 to X=512->544) & load CL
    """
    sch = LTspiceSchematic(sheet_width=1400, sheet_height=1000)

    # 1. Power Supply Rails
    # VDD Top Rail (Y=96)
    sch.add_wire(112, 96, 688, 96)
    sch.add_flag(112, 96, "VDD")

    # Ground Bottom Rail (Y=640)
    sch.add_wire(112, 640, 688, 640)
    sch.add_flag(112, 640, "0")

    # 2. Independent DC Sources (Left column, X=80)
    # VDD DC Source (X=80, Y=144)
    sch.add_symbol("voltage", 80, 144, "R0", inst_name="Vdd", value=str(vdd_v))
    sch.add_wire(80, 96, 80, 160)
    sch.add_wire(80, 96, 112, 96)
    sch.add_wire(80, 240, 80, 272)
    sch.add_flag(80, 272, "0")

    # Differential Input Sources (Vin+, Vin-)
    sch.add_symbol("voltage", 80, 320, "R0", inst_name="Vin", value=f"{vdd_v/2.0:.2f}", value2="AC 1")
    sch.add_wire(80, 320, 80, 336)
    sch.add_flag(80, 320, "INP")
    sch.add_wire(80, 416, 80, 432)
    sch.add_flag(80, 432, "0")

    sch.add_symbol("voltage", 80, 480, "R0", inst_name="Vref", value=f"{vdd_v/2.0:.2f}")
    sch.add_wire(80, 480, 80, 496)
    sch.add_flag(80, 480, "INM")
    sch.add_wire(80, 576, 80, 592)
    sch.add_flag(80, 592, "0")

    # 3. Bias Generation Branch (X=160)
    # Ibias: current source from VDD downwards
    sch.add_symbol("current", 160, 112, "R0", inst_name="Ibias", value=f"{ibias_ua}u")
    sch.add_wire(160, 96, 160, 128)
    sch.add_wire(160, 208, 160, 240)
    sch.add_flag(160, 240, "NBIAS")

    # M8: Diode-connected NMOS (Drain at 160, Source at 160, 640)
    sch.add_symbol("nmos", 112, 288, "R0", inst_name="M8", value="NMOS", value2="W=10u L=1u")
    # Drain (160, 288), Gate (112, 368), Source (160, 384)
    sch.add_wire(160, 240, 160, 288)
    sch.add_wire_path([(160, 288), (112, 288), (112, 368)])  # Diode strap: Drain to Gate
    sch.add_wire(160, 384, 160, 640)  # Source to GND

    # 4. Stage 1: Differential Pair & Active PMOS Current Mirror
    # M3 (PMOS Load Left): Drain (272, 208), Gate (224, 128), Source (272, 96)
    sch.add_symbol("pmos", 224, 208, "M180", inst_name="M3", value="PMOS", value2="W=25u L=1u")
    sch.add_wire(272, 96, 272, 112)
    sch.add_wire_path([(272, 208), (224, 208), (224, 128)])  # M3 diode strap

    # M4 (PMOS Load Right): Drain (384, 208), Gate (336, 128), Source (384, 96)
    sch.add_symbol("pmos", 336, 208, "M180", inst_name="M4", value="PMOS", value2="W=25u L=1u")
    sch.add_wire(384, 96, 384, 112)
    sch.add_wire(224, 128, 336, 128)  # Mirror Gate connection (horizontal bus at Y=128)

    # M1 (NMOS Diff Input +): Drain (272, 272), Gate (224, 352), Source (272, 368)
    sch.add_symbol("nmos", 224, 272, "R0", inst_name="M1", value="NMOS", value2="W=20u L=1u")
    sch.add_wire(272, 208, 272, 272)  # M3 Drain straight down to M1 Drain
    sch.add_wire(224, 352, 192, 352)  # Gate wire to INP
    sch.add_flag(192, 352, "INP")

    # M2 (NMOS Diff Input -): Drain (384, 272), Gate (336, 352), Source (384, 368)
    sch.add_symbol("nmos", 336, 272, "R0", inst_name="M2", value="NMOS", value2="W=20u L=1u")
    sch.add_wire(384, 208, 384, 272)  # M4 Drain straight down to M2 Drain (Intermediate Node v1)
    sch.add_wire(336, 352, 368, 352)  # Gate wire to INM
    sch.add_flag(368, 352, "INM")

    # Tail Connection & M5 (Tail Current Sink)
    # M1 Source (272, 368) & M2 Source (384, 368) join cleanly at X=336
    sch.add_wire_path([(272, 368), (336, 368), (384, 368)])
    sch.add_wire(336, 368, 336, 448)  # Straight down to M5 Drain
    # M5: Origin at X=288, Y=448 (R0). Pins: Drain (288+48=336, 448), Source (336, 544), Gate (288, 528)
    sch.add_symbol("nmos", 288, 448, "R0", inst_name="M5", value="NMOS", value2="W=20u L=1u")
    sch.add_wire(288, 528, 240, 528)  # Gate connects to NBIAS
    sch.add_flag(240, 528, "NBIAS")
    sch.add_wire(336, 544, 336, 640)  # M5 Source straight down to GND rail

    # 5. Stage 2: Common-Source PMOS Driver & NMOS Sink Load
    # Intermediate Node v1 connection: From (384, 240) to M6 Gate at (496, 128)
    sch.add_wire_path([(384, 240), (448, 240), (448, 128), (496, 128)])
    sch.add_flag(448, 240, "N_INT")

    # M6 (PMOS Driver): Source at (544, 96), Drain at (544, 208), Gate at (496, 128)
    sch.add_symbol("pmos", 496, 208, "M180", inst_name="M6", value="PMOS", value2="W=50u L=1u")
    sch.add_wire(544, 96, 544, 112)

    # M7 (NMOS Active Load Sink): Drain at (544, 272), Gate at (496, 352), Source at (544, 368)
    sch.add_symbol("nmos", 496, 272, "R0", inst_name="M7", value="NMOS", value2="W=20u L=1u")
    sch.add_wire(544, 208, 544, 272)  # M6 Drain straight down to M7 Drain (Output Node vout)
    sch.add_wire(496, 352, 464, 352)  # Gate to NBIAS
    sch.add_flag(464, 352, "NBIAS")
    sch.add_wire(544, 368, 544, 640)  # M7 Source to GND rail

    # 6. Miller Compensation Capacitor Cc & Load Capacitor CL
    # In cap.asy, pins are (16, 0) and (16, 64). Under R270: (x, y) -> (y, -x)
    # Origin at (448, 256): Pin A is (448, 240), Pin B is (448+64, 240) = (512, 240)
    sch.add_symbol("cap", 448, 256, "R270", inst_name="Cc", value=f"{cc_pf}p")
    # Pin A touches N_INT at (448, 240). Wire from Pin B (512, 240) to VOUT (544, 240)
    sch.add_wire(512, 240, 544, 240)

    # VOUT Tap & Load Capacitor CL (X=640)
    sch.add_wire(544, 240, 640, 240)
    sch.add_flag(640, 240, "VOUT")
    sch.add_symbol("cap", 624, 288, "R0", inst_name="CL", value=f"{cl_pf}p")
    sch.add_wire(640, 240, 640, 288)
    sch.add_wire(640, 352, 640, 640)

    # 7. Isolated Simulation Directive Block (Bottom Margin, Y >= 700)
    directives = [
        f";Two-Stage CMOS Miller OTA (Target GBW = {target_gbw_mhz} MHz, Cc = {cc_pf}pF, CL = {cl_pf}pF)",
        ".ac dec 50 10 1G",
        ".meas AC A0 FIND mag(V(VOUT)) AT 10",
        ".meas AC GBW WHEN mag(V(VOUT))=1",
        ".meas AC Phase_at_GBW FIND ph(V(VOUT)) WHEN mag(V(VOUT))=1",
        ".meas AC PM PARAM 180 + Phase_at_GBW",
        ".model NMOS NMOS(Level=1 Vto=0.7 Kp=100u Lambda=0.02)",
        ".model PMOS PMOS(Level=1 Vto=-0.7 Kp=40u Lambda=0.02)",
    ]
    sch.add_directive_block(start_x=80, start_y=704, lines=directives, line_height=36)

    return sch


def build_small_signal_miller_schematic(
    gm1_mho: float = 1.0e-3,
    r1_ohm: float = 100.0e3,
    c1_pf: float = 0.5,
    cc_pf: float = 7.0,
    gm2_mho: float = 2.0e-3,
    r2_ohm: float = 50.0e3,
    cl_pf: float = 5.0,
) -> LTspiceSchematic:
    """
    Synthesizes the exact small-signal equivalent schematic directly corresponding
    to the user-specified nodal equations:
    Node 1: gm1*vin + v1/R1 + s*C1*v1 + s*Cc*(v1 - vout) = 0
    Node 2: gm2*v1 + vout/R2 + s*CL*vout + s*Cc*(vout - v1) = 0
    """
    sch = LTspiceSchematic(sheet_width=1400, sheet_height=900)

    # Ground bus at bottom (Y=512)
    sch.add_wire(80, 512, 704, 512)
    sch.add_flag(80, 512, "0")

    # 1. AC Input Signal Source (X=112)
    sch.add_symbol("voltage", 112, 224, "R0", inst_name="Vin", value="0", value2="AC 1")
    sch.add_wire(112, 176, 112, 240)
    sch.add_flag(112, 176, "VIN")
    sch.add_wire(112, 320, 112, 512)

    # 2. Stage 1: Controlled Current Source G1, Resistor R1, Capacitor C1
    # Node 1 (V1) Bus at Y=176
    sch.add_wire(224, 176, 400, 176)
    sch.add_flag(304, 176, "V1")

    # G1: Voltage-controlled current source pulling current DOWN out of Node 1 to GND
    # Under R180: Pin 1 (Out+) is at (X, Y - 96), Pin 2 (Out-) is at (X, Y - 16)
    # NC+ is at (X + 48, Y - 32), NC- is at (X + 48, Y - 80)
    # Place at (224, 272) R180:
    # Pin 1 (Out+) at (224, 176) [on Node 1 wire!]
    # Pin 2 (Out-) at (224, 256). Wire (224, 256) -> (224, 512) to GND!
    # NC+ at (272, 240) -> wire to VIN at (272, 240)
    # NC- at (272, 192) -> wire to GND
    # Netlist: G1 V1 0 VIN 0 <gm1_mho>
    sch.add_symbol("g", 224, 272, "R180", inst_name="G1", value=f"{gm1_mho}")
    sch.add_wire(224, 176, 224, 176)  # Pin 1 touches Node 1 bus directly
    sch.add_wire(224, 256, 224, 512)  # Pin 2 down to GND
    sch.add_wire(272, 240, 272, 240)
    sch.add_flag(272, 240, "VIN")
    sch.add_wire(272, 192, 272, 208)
    sch.add_flag(272, 208, "0")

    # R1 (Stage 1 Output Resistance): Pin A at (304, 256), Pin B at (304, 336)
    sch.add_symbol("res", 288, 240, "R0", inst_name="R1", value=f"{r1_ohm/1e3:.1f}k")
    sch.add_wire(304, 176, 304, 256)
    sch.add_wire(304, 336, 304, 512)

    # C1 (Stage 1 Internal Capacitance): Pin A at (384, 240), Pin B at (384, 304)
    sch.add_symbol("cap", 368, 240, "R0", inst_name="C1", value=f"{c1_pf}p")
    sch.add_wire(384, 176, 384, 240)
    sch.add_wire(384, 304, 384, 512)

    # 3. Miller Feedback Capacitor Cc: Bridging Node 1 (V1) to Node 2 (VOUT)
    # Spanning horizontally across the top from X=400 to X=512 at Y=112
    # Symbol placed at (416, 128) R270:
    # Pin A at (416, 112), Pin B at (416 + 64, 112) = (480, 112)
    sch.add_wire_path([(400, 176), (400, 112), (416, 112)])
    sch.add_symbol("cap", 416, 128, "R270", inst_name="Cc", value=f"{cc_pf}p")
    sch.add_wire_path([(480, 112), (512, 112), (512, 176)])

    # 4. Stage 2: Controlled Current Source G2, Resistor R2, Load Capacitor CL
    # Node 2 (VOUT) Bus at Y=176
    sch.add_wire(512, 176, 672, 176)
    sch.add_flag(672, 176, "VOUT")

    # G2: Voltage-controlled current source pulling current DOWN out of VOUT to GND
    # Placed at (544, 272) R180:
    # Pin 1 (Out+) at (544, 176) [on VOUT bus!]
    # Pin 2 (Out-) at (544, 256) -> down to GND
    # NC+ at (592, 240) -> flag V1
    # NC- at (592, 192) -> flag 0
    # Netlist: G2 VOUT 0 V1 0 <gm2_mho>
    sch.add_symbol("g", 544, 272, "R180", inst_name="G2", value=f"{gm2_mho}")
    sch.add_wire(544, 256, 544, 512)
    sch.add_flag(592, 240, "V1")
    sch.add_wire(592, 192, 592, 208)
    sch.add_flag(592, 208, "0")

    # R2 (Stage 2 Output Resistance): Pin A at (624, 256), Pin B at (624, 336)
    sch.add_symbol("res", 608, 240, "R0", inst_name="R2", value=f"{r2_ohm/1e3:.1f}k")
    sch.add_wire(624, 176, 624, 256)
    sch.add_wire(624, 336, 624, 512)

    # CL (Load Capacitance): Pin A at (672, 240), Pin B at (672, 304)
    sch.add_symbol("cap", 656, 240, "R0", inst_name="CL", value=f"{cl_pf}p")
    sch.add_wire(672, 176, 672, 240)
    sch.add_wire(672, 304, 672, 512)

    # 5. Directives Block
    directives = [
        ";Small-Signal Two-Stage Miller OTA Model",
        ";Nodal equations:",
        ";  Node 1: gm1*vin + v1/R1 + s*C1*v1 + s*Cc*(v1 - vout) = 0",
        ";  Node 2: gm2*v1 + vout/R2 + s*CL*vout + s*Cc*(vout - v1) = 0",
        ".ac dec 50 10 1G",
        ".meas AC A0 FIND mag(V(VOUT)) AT 10",
        ".meas AC GBW WHEN mag(V(VOUT))=1",
        ".meas AC Phase_at_GBW FIND ph(V(VOUT)) WHEN mag(V(VOUT))=1",
        ".meas AC PM PARAM 180 + Phase_at_GBW",
    ]
    sch.add_directive_block(start_x=80, start_y=560, lines=directives, line_height=32)

    return sch


def build_buck_boost_schematic(
    vin_v: float = 12.0,
    duty_cycle: float = 0.50,
    f_sw_khz: float = 100.0,
    l_uh: float = 100.0,
    c_uf: float = 47.0,
    r_load_ohm: float = 20.0,
    t_sim_ms: float = 2.0,
) -> LTspiceSchematic:
    """
    Synthesizes an Inverting Buck-Boost Converter schematic for LTspice.

    Continuous Conduction Mode (CCM) Transfer Function:
      Vout = -Vin * (D / (1 - D))
      - For Vin=12V, D=0.50 -> Vout = -12.0V
      - For Vin=12V, D=0.33 -> Vout = -5.9V (Buck Mode)
      - For Vin=12V, D=0.67 -> Vout = -24.4V (Boost Mode)
    """
    sch = LTspiceSchematic(sheet_width=1200, sheet_height=800, grid_size=8)

    # Calculate switching PWM timing
    t_period_s = 1.0 / (f_sw_khz * 1e3)
    t_on_s = duty_cycle * t_period_s
    t_period_us = t_period_s * 1e6
    t_on_us = t_on_s * 1e6

    # 1. DC Input Power Source (Vin)
    sch.add_symbol("voltage", 128, 240, "R0", inst_name="Vin", value=f"{vin_v:.1f}")
    sch.add_wire(128, 200, 352, 200)  # VIN bus connecting to S1
    sch.add_wire(128, 200, 128, 256)
    sch.add_wire(128, 336, 128, 368)
    sch.add_flag(128, 200, "VIN")
    sch.add_flag(128, 368, "0")

    # 2. Gate Pulse Generator (Vgate)
    sch.add_symbol(
        "voltage",
        224,
        384,
        "R0",
        inst_name="Vgate",
        value=f"PULSE(0 5 0 10n 10n {t_on_us:.2f}u {t_period_us:.2f}u)",
        windows=["0 24 16 Left 2", "3 24 96 Left 2"]
    )
    sch.add_wire(224, 400, 224, 264)
    sch.add_wire(224, 264, 304, 264)
    sch.add_wire(224, 480, 224, 512)
    sch.add_flag(224, 512, "0")

    # 3. Controlled Power Switch (S1)
    # Native LTspice sw.asy R0 pins: A=(352,200), B=(352,280), NC+=(304,264), NC-=(304,216)
    sch.add_symbol("sw", 352, 184, "R0", inst_name="S1", value="MYSW")
    sch.add_wire(304, 216, 272, 216)
    sch.add_wire(272, 216, 272, 240)
    sch.add_flag(272, 240, "0")

    # 4. Storage Inductor (L1) - connected between SW node and Ground
    sch.add_symbol("ind", 336, 320, "R0", inst_name="L1", value=f"{l_uh:.0f}u")
    sch.add_wire(352, 280, 352, 336)
    sch.add_wire(352, 416, 352, 448)
    sch.add_flag(352, 280, "SW")
    sch.add_flag(352, 448, "0")

    # 5. Fast Freewheeling Diode (D1)
    # Pins: K at (448, 280), A at (512, 280)
    sch.add_wire(352, 280, 448, 280)
    sch.add_symbol("diode", 512, 264, "R90", inst_name="D1", value="1N5819")
    sch.add_wire(512, 280, 640, 280)

    # 6. Filter Capacitor (C1) & Resistive Load (Rload)
    sch.add_symbol("cap", 624, 280, "R0", inst_name="C1", value=f"{c_uf:.0f}u")
    sch.add_wire(640, 344, 640, 384)
    sch.add_flag(640, 384, "0")

    # Output Node & Load
    sch.add_wire(640, 280, 736, 280)
    sch.add_symbol("res", 720, 264, "R0", inst_name="Rload", value=f"{r_load_ohm:.0f}")
    sch.add_wire(736, 360, 736, 384)
    sch.add_flag(736, 384, "0")
    sch.add_flag(640, 280, "VOUT")

    # 7. SPICE Directives & Measurements
    v_target = -vin_v * (duty_cycle / (1.0 - duty_cycle))
    t_meas_start = t_sim_ms * 0.75
    directives = [
        f";Inverting Buck-Boost Converter (Vin={vin_v}V, f={f_sw_khz}kHz, D={duty_cycle*100:.1f}%)",
        f";Theoretical Output: Vout = -Vin*(D/(1-D)) = {v_target:.2f}V",
        f".tran {t_sim_ms}m",
        ".model MYSW SW(Ron=0.02 Roff=1Meg Vt=2.5 Vh=0.5)",
        f".meas TRAN Vout_avg AVG V(VOUT) FROM {t_meas_start}m TO {t_sim_ms}m",
        f".meas TRAN Vout_rip PP V(VOUT) FROM {t_meas_start}m TO {t_sim_ms}m",
        f".meas TRAN IL_peak MAX I(L1) FROM {t_meas_start}m TO {t_sim_ms}m",
        f".meas TRAN Iin_avg AVG -I(Vin) FROM {t_meas_start}m TO {t_sim_ms}m",
    ]
    sch.add_directive_block(start_x=128, start_y=560, lines=directives, line_height=40)

    return sch


def build_rc_filter_schematic(
    r_kohm: float = 10.0,
    c_nf: float = 100.0,
    ac_mag: float = 1.0,
) -> LTspiceSchematic:
    """
    Synthesizes a first-order passive RC Low-Pass Filter schematic for LTspice.
    Mathematically aligned with standard LTspice symbol pin offsets and collision-free text.
    Cutoff frequency: fc = 1 / (2 * pi * R * C)
    """
    import math
    sch = LTspiceSchematic(sheet_width=900, sheet_height=600, grid_size=16)
    fc_hz = 1.0 / (2.0 * math.pi * (r_kohm * 1e3) * (c_nf * 1e-9))

    # Grid layout:
    # Vin supply at x=80, y=176 (Pin+ at 80,192; Pin- at 80,272)
    # R1 horizontal at x=256, y=144 R90 (Pin B at 160,160; Pin A at 240,160)
    # C1 vertical at x=304, y=160 R0 (Pin A at 320,160; Pin B at 320,224)
    # VOUT flag at x=384, y=160

    # 1. AC Voltage Source
    sch.add_symbol(
        "voltage", 80, 176, "R0",
        inst_name="Vin", value="0", value2=f"AC {ac_mag}",
        windows=["0 24 16 Left 2", "3 24 96 Left 2"]
    )
    sch.add_wire(80, 160, 80, 192)
    sch.add_wire(80, 160, 160, 160)
    sch.add_flag(80, 160, "VIN")
    sch.add_wire(80, 272, 80, 304)
    sch.add_flag(80, 304, "0")

    # 2. Resistor R1
    sch.add_symbol(
        "res", 256, 144, "R90",
        inst_name="R1", value=f"{r_kohm:.1f}k",
        windows=["0 0 56 VBottom 2", "3 32 56 VTop 2"]
    )
    sch.add_wire(240, 160, 320, 160)

    # 3. Capacitor C1
    sch.add_symbol(
        "cap", 304, 160, "R0",
        inst_name="C1", value=f"{c_nf:.1f}n"
    )
    sch.add_wire(320, 224, 320, 304)
    sch.add_flag(320, 304, "0")

    # 4. Output Node VOUT
    sch.add_wire(320, 160, 384, 160)
    sch.add_flag(384, 160, "VOUT")

    # 5. Directives & Measurements
    directives = [
        f";RC Low-Pass Filter (R = {r_kohm}k, C = {c_nf}nF, fc = {fc_hz:.1f} Hz)",
        ".ac dec 50 1 100k",
        ".meas AC fc WHEN mag(V(VOUT))=0.7071",
    ]
    sch.add_directive_block(start_x=80, start_y=350, lines=directives, line_height=32)

    return sch


def build_hierarchical_active_filter_schematic(
    r_in_k: float = 10.0,
    r_fb_k: float = 100.0,
    c_fb_pf: float = 100.0,
    output_dir: Union[Path, str] = "outputs/hierarchical",
) -> Tuple[LTspiceSchematic, LTspiceSchematic]:
    """
    Synthesizes a two-level hierarchical active filter:
    1. Child block: opamp_core.asc (internal differential amplifier subcircuit)
    2. Top level: top_active_filter.asc (active feedback topology with op-amp symbol)
    """
    out_dir = Path(output_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Child Subcircuit: opamp_core.asc
    sub_sch = build_cmos_miller_ota_schematic(cc_pf=5.0, cl_pf=2.0)
    sub_sch.save(out_dir / "opamp_core.asc")

    # 2. Top-Level Schematic: Inverting Active Low-Pass Filter
    top = LTspiceSchematic(sheet_width=1200, sheet_height=800, grid_size=16)

    # Signal source Vin at (80, 240)
    top.add_symbol("voltage", 80, 240, "R0", inst_name="Vin", value="0", value2="AC 1.0",
                   windows=["0 24 16 Left 2", "3 24 96 Left 2"])
    top.add_wire(80, 208, 80, 256)
    top.add_wire(80, 208, 160, 208)
    top.add_flag(80, 208, "VIN")
    top.add_wire(80, 336, 80, 368)
    top.add_flag(80, 368, "0")

    # Input Resistor Rin (160, 192 R90): Pin B at (160, 208), Pin A at (240, 208)
    top.add_symbol("res", 256, 192, "R90", inst_name="Rin", value=f"{r_in_k:.1f}k",
                   windows=["0 0 56 VBottom 2", "3 32 56 VTop 2"])
    top.add_wire(240, 208, 320, 208)
    top.add_wire(320, 208, 320, 224)
    top.add_wire(320, 224, 352, 224)  # Connects to IN- at (352, 224)

    # Op-Amp block at (384, 240 R0):
    # Standard UniversalOpAmp2 pins: IN+ (352, 256), IN- (352, 224), OUT (416, 240), V+ (384, 208), V- (384, 272)
    top.add_symbol("OpAmps\\UniversalOpAmp2", 384, 240, "R0", inst_name="U1")

    # Non-inverting input IN+ (352, 256) to Ground
    top.add_wire(352, 256, 320, 256)
    top.add_wire(320, 256, 320, 304)
    top.add_flag(320, 304, "0")

    # Feedback Loop (Rfb || Cfb) above opamp: from inverting node (320, 224) up to Y=128
    top.add_wire(320, 224, 320, 128)
    top.add_wire(320, 128, 336, 128)
    # Rfb at (432, 112 R90): Pin B at (336, 128), Pin A at (416, 128)
    top.add_symbol("res", 432, 112, "R90", inst_name="Rfb", value=f"{r_fb_k:.1f}k",
                   windows=["0 0 56 VBottom 2", "3 32 56 VTop 2"])
    top.add_wire(416, 128, 480, 128)

    # Parallel Feedback Capacitor Cfb along Y=80
    top.add_wire(320, 128, 320, 80)
    top.add_wire(320, 80, 336, 80)
    # Cfb at (336, 96 R270): Pin A at (336, 80), Pin B at (400, 80)
    top.add_symbol("cap", 336, 96, "R270", inst_name="Cfb", value=f"{c_fb_pf:.0f}p")
    top.add_wire(400, 80, 480, 80)
    top.add_wire(480, 80, 480, 128)

    # Connect feedback down to OpAmp OUT (416, 240)
    top.add_wire(480, 128, 480, 240)
    top.add_wire(416, 240, 480, 240)
    top.add_wire(480, 240, 544, 240)
    top.add_flag(544, 240, "VOUT")

    # Power supplies for OpAmp
    top.add_wire(384, 208, 384, 160)
    top.add_flag(384, 160, "+15V")
    top.add_wire(384, 272, 384, 304)
    top.add_flag(384, 304, "-15V")
    _add_dual_rails(top, x_pos=656, y_top=144, rail_v=15.0)

    # Directives
    dc_gain = r_fb_k / r_in_k
    f_p_khz = 1.0 / (2.0 * math.pi * (r_fb_k * 1e3) * (c_fb_pf * 1e-12)) / 1e3
    directives = [
        f";Hierarchical Active Filter (Gain = -{dc_gain:.1f}, fp = {f_p_khz:.1f} kHz)",
        ";Subcircuit: opamp_core.asc",
        ".ac dec 50 10 10Meg",
        ".meas AC A0 FIND mag(V(VOUT)) AT 10",
        ".meas AC fp WHEN mag(V(VOUT))=0.7071*A0",
    ]
    top.add_directive_block(start_x=80, start_y=430, lines=directives, line_height=32)
    top.save(out_dir / "top_active_filter.asc")

    return top, sub_sch


def _fmt_eng(val: float, unit: str = "") -> str:
    """Formats a positive resistance/capacitance value into clean LTspice engineering notation."""
    if val >= 1e6:
        return f"{val / 1e6:.2f}Meg{unit}"
    if val >= 1e3:
        return f"{val / 1e3:.2f}k{unit}"
    if val >= 1.0:
        return f"{val:.2f}{unit}"
    if val >= 1e-3:
        return f"{val * 1e3:.2f}m{unit}"
    if val >= 1e-6:
        return f"{val * 1e6:.2f}u{unit}"
    if val >= 1e-9:
        return f"{val * 1e9:.2f}n{unit}"
    return f"{val * 1e12:.2f}p{unit}"


def _add_dual_rails(sch: LTspiceSchematic, x_pos: int = 800, y_top: int = 144, rail_v: float = 15.0) -> None:
    """Adds explicit +rail_v / -rail_v DC supply sources referenced to ground (0)."""
    # +15V supply
    sch.add_symbol("voltage", x_pos, y_top, "R0", inst_name="Vpos", value=f"{rail_v:g}")
    sch.add_wire(x_pos, y_top - 16, x_pos, y_top + 16)
    sch.add_flag(x_pos, y_top - 16, f"+{int(rail_v)}V")
    sch.add_wire(x_pos, y_top + 96, x_pos, y_top + 128)
    sch.add_flag(x_pos, y_top + 128, "0")

    # -15V supply (+ terminal grounded, - terminal = -15V)
    x_neg = x_pos + 112
    sch.add_symbol("voltage", x_neg, y_top, "R0", inst_name="Vneg", value=f"{rail_v:g}")
    sch.add_wire(x_neg, y_top - 16, x_neg, y_top + 16)
    sch.add_flag(x_neg, y_top - 16, "0")
    sch.add_wire(x_neg, y_top + 96, x_neg, y_top + 128)
    sch.add_flag(x_neg, y_top + 128, f"-{int(rail_v)}V")


def build_bandpass_filter_schematic(
    f0_khz: float = 1.0,
    q: float = 2.0,
    gain: float = 2.0,
) -> LTspiceSchematic:
    """
    Synthesizes a clean Multiple-Feedback (MFB) 2nd-order Active Bandpass Filter
    with parametric R1/R2/R3 sizing and +/-15V supply rails.
    """
    sch = LTspiceSchematic(sheet_width=1100, sheet_height=700, grid_size=16)

    f0_hz = max(10.0, float(f0_khz) * 1e3)
    gain_val = max(0.2, float(gain))
    q_eff = max(float(q), math.sqrt(gain_val / 2.0 + 0.5))
    c_val = 10e-9
    w0 = 2.0 * math.pi * f0_hz
    r1_ohm = q_eff / (w0 * c_val * gain_val)
    r2_ohm = q_eff / (w0 * c_val * (2.0 * (q_eff ** 2) - gain_val))
    r3_ohm = (2.0 * q_eff) / (w0 * c_val)

    # 1. OpAmp U1: UniversalOpAmp2 at (544, 240 R0)
    # Left spine at X=512. In+ (512, 256), In- (512, 224), V+ (544, 208), V- (544, 272), OUT (576, 240)
    sch.add_symbol("OpAmps\\UniversalOpAmp2", 544, 240, "R0", inst_name="U1")
    # Extended horizontal input leads and non-inverting ground drop
    sch.add_wire(448, 256, 512, 256)
    sch.add_wire(448, 256, 448, 304)
    sch.add_flag(448, 304, "0")
    # Supply rails
    sch.add_wire(544, 208, 544, 160)
    sch.add_flag(544, 160, "+15V")
    sch.add_wire(544, 272, 544, 304)
    sch.add_flag(544, 304, "-15V")
    _add_dual_rails(sch, x_pos=800, y_top=144, rail_v=15.0)

    # 2. Input AC Source at (80, 208 R0): Pin+ (80, 224), Pin- (80, 304)
    sch.add_symbol("voltage", 80, 208, "R0", inst_name="Vin", value="0", value2="AC 1")
    sch.add_wire(80, 224, 160, 224)
    sch.add_flag(80, 224, "VIN")
    sch.add_wire(80, 304, 80, 336)
    sch.add_flag(80, 336, "0")

    # 3. Input Resistor R1 (256, 208 R90): Pin B (160, 224), Pin A (240, 224)
    sch.add_symbol("res", 256, 208, "R90", inst_name="R1", value=_fmt_eng(r1_ohm),
                   windows=["0 0 56 VBottom 2", "3 32 56 VTop 2"])
    sch.add_wire(240, 224, 272, 224)  # Wire to Node Vx at (272, 224)

    # 4. Resistor R2 (from Vx down to GND): Pin A (272, 240), Pin B (272, 320)
    sch.add_wire(272, 224, 272, 240)
    sch.add_symbol("res", 256, 224, "R0", inst_name="R2", value=_fmt_eng(r2_ohm))
    sch.add_wire(272, 320, 272, 336)
    sch.add_flag(272, 336, "0")

    # 5. Capacitor C1 (from Vx to In- tap column at 448, 224):
    # C1 at (320, 240 R270): Pin A (320, 224), Pin B (384, 224)
    sch.add_wire(272, 224, 320, 224)
    sch.add_symbol("cap", 320, 240, "R270", inst_name="C1", value="10n")
    sch.add_wire(384, 224, 448, 224)
    # Horizontal extension lead into In- at (512, 224)
    sch.add_wire(448, 224, 512, 224)

    # 6. Feedback Capacitor C2 (from Vx to VOUT) along Y=80:
    # C2 at (384, 96 R270): Pin A (384, 80), Pin B (448, 80)
    sch.add_wire(272, 224, 272, 80)
    sch.add_wire(272, 80, 384, 80)
    sch.add_symbol("cap", 384, 96, "R270", inst_name="C2", value="10n")
    sch.add_wire(448, 80, 640, 80)
    sch.add_wire(640, 80, 640, 240)

    # 7. Feedback Resistor R3 (from In- tap at 448 to VOUT) along Y=144:
    # R3 at (608, 128 R90): Pin B (512, 144), Pin A (592, 144)
    sch.add_wire(448, 224, 448, 144)
    sch.add_wire(448, 144, 512, 144)
    sch.add_symbol("res", 608, 128, "R90", inst_name="R3", value=_fmt_eng(r3_ohm))
    sch.add_wire(592, 144, 640, 144)

    # 8. Output Connection: OpAmp OUT (576, 240) to VOUT
    sch.add_wire(576, 240, 640, 240)
    sch.add_wire(640, 240, 704, 240)
    sch.add_flag(704, 240, "VOUT")

    # 9. Directives
    f_start = max(1.0, f0_hz / 100.0)
    f_stop = f0_hz * 100.0
    directives = [
        f";MFB Active Bandpass Filter (f0 = {f0_khz:.1f} kHz, Q = {q_eff:.2f}, Gain = {gain_val:.1f})",
        f".ac dec 50 {f_start:g} {f_stop:g}",
        ".meas AC gain_peak MAX mag(V(VOUT)/V(VIN))",
        ".meas AC f_center FIND frequency WHEN mag(V(VOUT)/V(VIN))=gain_peak*0.999",
    ]
    sch.add_directive_block(start_x=80, start_y=420, lines=directives, line_height=32)
    return sch


def build_sallen_key_hpf_schematic(
    fc_khz: Optional[float] = None,
    q: float = 0.707,
    **kwargs: Any,
) -> LTspiceSchematic:
    """
    Synthesizes a 2nd-order Sallen-Key Active High-Pass Filter with unity gain,
    parametric fc_khz/Q sizing, and explicit +/-15V supply sources.
    """
    sch = LTspiceSchematic(sheet_width=1100, sheet_height=700, grid_size=16)

    # Support explicit R and C parameter overrides if provided
    r_kohm = kwargs.get("r_kohm") or kwargs.get("r1_kohm") or kwargs.get("r2_kohm")
    c_nf = kwargs.get("c_nf") or kwargs.get("c1_nf") or kwargs.get("c2_nf")
    r_val = kwargs.get("R") or kwargs.get("r") or kwargs.get("r1") or kwargs.get("r2") or r_kohm
    c_val = kwargs.get("C") or kwargs.get("c") or kwargs.get("c1") or kwargs.get("c2") or c_nf

    if c_nf is not None:
        c_farad = float(c_nf) * 1e-9
        c_str = f"{c_nf}n"
    elif c_val is not None:
        if isinstance(c_val, str):
            c_str = c_val
            c_farad = 10e-9
        else:
            c_farad = float(c_val)
            if c_farad < 1e-6:
                c_str = f"{c_farad*1e9:.1f}n"
            elif c_farad < 1e-3:
                c_str = f"{c_farad*1e6:.1f}u"
            else:
                c_str = f"{c_farad}"
    else:
        c_farad = 10e-9
        c_str = "10n"

    fc_eff_khz = float(fc_khz) if fc_khz is not None else 1.0
    fc_hz = max(10.0, fc_eff_khz * 1e3)
    q_val = max(0.2, float(q))

    if r_kohm is not None:
        r1_str = r2_str = f"{r_kohm}k"
    elif r_val is not None:
        r_override = f"{r_val}" if isinstance(r_val, str) else (f"{r_val/1000:.1f}k" if r_val >= 1000 else f"{r_val:.1f}")
        r1_str = r2_str = r_override
    else:
        # Exact unity-gain Sallen-Key HPF (C1 = C2 = C): R1 = 1/(4*pi*fc*C*Q), R2 = Q/(pi*fc*C)
        r1_ohm = 1.0 / (4.0 * math.pi * fc_hz * c_farad * q_val)
        r2_ohm = q_val / (math.pi * fc_hz * c_farad)
        r1_str = _fmt_eng(r1_ohm)
        r2_str = _fmt_eng(r2_ohm)

    # 1. Op-Amp U1 at (544, 240 R0)
    sch.add_symbol("OpAmps\\UniversalOpAmp2", 544, 240, "R0", inst_name="U1")
    # Power
    sch.add_wire(544, 208, 544, 160)
    sch.add_flag(544, 160, "+15V")
    sch.add_wire(544, 272, 544, 304)
    sch.add_flag(544, 304, "-15V")
    _add_dual_rails(sch, x_pos=800, y_top=144, rail_v=15.0)

    # In- negative feedback (unity gain buffer)
    sch.add_wire(480, 224, 512, 224)
    sch.add_wire(480, 224, 480, 144)
    sch.add_wire(480, 144, 640, 144)

    # 2. Source Vin at (80, 208 R0)
    sch.add_symbol("voltage", 80, 208, "R0", inst_name="Vin", value="0", value2="AC 1")
    sch.add_wire(80, 224, 144, 224)
    sch.add_flag(80, 224, "VIN")
    sch.add_wire(80, 304, 80, 336)
    sch.add_flag(80, 336, "0")

    # 3. C1 (144, 240 R270) -> Pin A (144, 224), Pin B (208, 224)
    sch.add_symbol("cap", 144, 240, "R270", inst_name="C1", value=c_str)
    sch.add_wire(208, 224, 272, 224)  # to Node Vx at (272, 224)

    # 4. C2 (272, 240 R270) -> Pin A (272, 224), Pin B (336, 224)
    sch.add_symbol("cap", 272, 240, "R270", inst_name="C2", value=c_str)
    sch.add_wire(336, 224, 400, 224)  # to Node Vp at (400, 224)

    # Lead from Node Vp into In+ at (512, 256)
    sch.add_wire(400, 224, 400, 256)
    sch.add_wire(400, 256, 512, 256)

    # 5. R2 to ground at Node Vp (400, 256): res at (384, 256 R0) -> Pin A (400, 272), Pin B (400, 352)
    sch.add_wire(400, 256, 400, 272)
    sch.add_symbol("res", 384, 256, "R0", inst_name="R2", value=r2_str)
    sch.add_wire(400, 352, 400, 368)
    sch.add_flag(400, 368, "0")

    # 6. R1 feedback from Vx (272, 224) up to Y=80:
    # res at (416, 64 R90) -> Pin B (320, 80), Pin A (400, 80)
    sch.add_wire(272, 224, 272, 80)
    sch.add_wire(272, 80, 320, 80)
    sch.add_symbol("res", 416, 64, "R90", inst_name="R1", value=r1_str)
    sch.add_wire(400, 80, 640, 80)

    # 7. Output return bus at X=640
    sch.add_wire(576, 240, 640, 240)
    sch.add_wire(640, 80, 640, 240)
    sch.add_wire(640, 240, 704, 240)
    sch.add_flag(704, 240, "VOUT")

    # Directives
    f_start = max(1.0, fc_hz / 100.0)
    f_stop = fc_hz * 100.0
    sch.add_comment(80, 416, f"2nd-Order Sallen-Key Active High-Pass Filter (fc = {fc_eff_khz:.1f} kHz, Q = {q_val:.3f})")
    sch.add_directive(80, 448, f".ac dec 50 {f_start:g} {f_stop:g}")
    sch.add_directive(80, 480, ".meas AC hf_gain MAX mag(V(VOUT))")
    sch.add_directive(80, 512, ".meas AC fc WHEN mag(V(VOUT))=0.7071*hf_gain")
    return sch


def build_wien_bridge_oscillator_schematic(
    f0_khz: float = 1.0,
    c_nf: float = 10.0,
) -> LTspiceSchematic:
    """
    Synthesizes an amplitude-stabilized Wien Bridge sine-wave oscillator
    using antiparallel diode soft-limiting and explicit +/-15V supply rails.
    """
    sch = LTspiceSchematic(sheet_width=1100, sheet_height=820, grid_size=16)

    f0_hz = max(10.0, float(f0_khz) * 1e3)
    c_farad = max(1e-12, float(c_nf) * 1e-9)
    r_ohm = 1.0 / (2.0 * math.pi * f0_hz * c_farad)
    r_str = _fmt_eng(r_ohm)
    c_str = f"{c_nf:g}n"

    # 1. Op-Amp U1 at (544, 240 R0)
    sch.add_symbol("OpAmps\\UniversalOpAmp2", 544, 240, "R0", inst_name="U1")
    sch.add_wire(544, 208, 544, 160)
    sch.add_flag(544, 160, "+15V")
    sch.add_wire(544, 272, 544, 304)
    sch.add_flag(544, 304, "-15V")
    _add_dual_rails(sch, x_pos=800, y_top=144, rail_v=15.0)

    # Output node VOUT
    sch.add_wire(576, 240, 704, 240)
    sch.add_flag(704, 240, "VOUT")

    # 2. Negative feedback gain & diode soft-limiter loop (IN- at 512, 224)
    sch.add_wire(320, 224, 512, 224)
    # Rg = 10k from IN- down to GND
    sch.add_wire(320, 224, 320, 256)
    sch.add_symbol("res", 304, 240, "R0", inst_name="Rg", value="10k")
    sch.add_wire(320, 336, 320, 352)
    sch.add_flag(320, 352, "0")

    # Rf1 (18k) along Y=112 from X=384..464, then Rf2 (4.7k) from X=512..592
    sch.add_wire_path([(368, 224), (368, 112), (384, 112)])
    sch.add_symbol("res", 480, 96, "R90", inst_name="Rf1", value="18k")
    sch.add_wire(464, 112, 512, 112)
    sch.add_flag(480, 112, "VF")
    sch.add_symbol("res", 608, 96, "R90", inst_name="Rf2", value="4.7k")
    sch.add_wire_path([(592, 112), (640, 112), (640, 240)])

    # Antiparallel diodes across Rf2 (VF at X=480 to VOUT feedback at X=640)
    sch.add_symbol("diode", 528, 80, "R270", inst_name="D1", value="D_CLIP")
    sch.add_symbol("diode", 592, 0, "R90", inst_name="D2", value="D_CLIP")
    sch.add_wire_path([(480, 112), (480, 16), (528, 16)])
    sch.add_wire(480, 64, 528, 64)
    sch.add_wire_path([(592, 16), (640, 16), (640, 112)])
    sch.add_wire(592, 64, 640, 64)

    # 3. Positive-feedback Wien RC network (VOUT -> R1 -> C1 -> VP -> R2 || C2 -> 0)
    # Route return path around bottom (Y=592) so it never shorts across R1/C1 on Y=416
    sch.add_wire_path([(640, 240), (640, 592), (144, 592), (144, 416), (160, 416)])
    sch.add_symbol("res", 256, 400, "R90", inst_name="R1", value=r_str)
    sch.add_wire(240, 416, 288, 416)
    sch.add_symbol("cap", 288, 432, "R270", inst_name="C1", value=c_str)
    sch.add_wire(352, 416, 464, 416)
    sch.add_wire_path([(448, 416), (448, 256), (512, 256)])
    sch.add_flag(448, 256, "VP")

    # Shunt R2 and C2 to ground
    sch.add_wire(400, 416, 400, 448)
    sch.add_symbol("res", 384, 432, "R0", inst_name="R2", value=r_str)
    sch.add_wire(400, 528, 400, 560)

    sch.add_wire(464, 416, 464, 448)
    sch.add_symbol("cap", 448, 448, "R0", inst_name="C2", value=c_str)
    sch.add_wire(464, 512, 464, 560)

    sch.add_wire(400, 560, 464, 560)
    sch.add_flag(400, 560, "0")

    # 4. Directives
    t_period_ms = 1000.0 / f0_hz
    t_stop_ms = 25.0 * t_period_ms
    t_meas_start_ms = 15.0 * t_period_ms
    t_step_us = (t_period_ms * 1000.0) / 100.0
    directives = [
        f";Wien Bridge Sine Oscillator (f0 = {f0_khz:.2f} kHz, R = {r_str}, C = {c_str})",
        ".model D_CLIP D(Is=2.52n Rs=0.568 N=1.752)",
        ".ic V(VOUT)=0.1",
        f".tran 0 {t_stop_ms:.3f}m 0 {t_step_us:.3f}u",
        f".meas TRAN Vout_pp PP V(VOUT) FROM {t_meas_start_ms:.3f}m TO {t_stop_ms:.3f}m",
        ".meas TRAN t1 WHEN V(VOUT)=0 RISE=15",
        ".meas TRAN t2 WHEN V(VOUT)=0 RISE=20",
        ".meas TRAN f_osc_hz PARAM 5/(t2-t1)",
    ]
    sch.add_directive_block(start_x=80, start_y=624, lines=directives, line_height=28)
    return sch


def build_twin_t_notch_schematic(
    f_notch_khz: float = 1.0,
    c_nf: float = 10.0,
    q: float = 2.5,
) -> LTspiceSchematic:
    """
    Synthesizes an active bootstrapped Twin-T Notch Filter using UniversalOpAmp2
    and explicit +/-15V DC supplies (k = 1 - 1/(4*Q)).
    """
    sch = LTspiceSchematic(sheet_width=1240, sheet_height=820, grid_size=16)

    f_notch_hz = max(10.0, float(f_notch_khz) * 1e3)
    c_val = max(1e-12, float(c_nf) * 1e-9)
    q_val = max(0.3, float(q))
    r_ohm = 1.0 / (2.0 * math.pi * f_notch_hz * c_val)
    r3_ohm = r_ohm / 2.0

    r_str = _fmt_eng(r_ohm)
    r3_str = _fmt_eng(r3_ohm)
    c_str = f"{c_nf:g}n"
    c3_str = f"{2.0 * c_nf:g}n"

    k_boot = max(0.0, min(0.98, 1.0 - 1.0 / (4.0 * q_val)))
    ra_k = 1.0
    rb_k = ra_k * k_boot / max(1e-6, 1.0 - k_boot)

    # 1. Input AC Source Vin at (80, 208 R0): + at (80, 224), - at (80, 304)
    sch.add_symbol("voltage", 80, 208, "R0", inst_name="Vin", value="0", value2="AC 1")
    sch.add_flag(80, 224, "VIN")
    sch.add_wire(80, 224, 160, 224)
    sch.add_wire(80, 304, 80, 336)
    sch.add_flag(80, 336, "0")
    sch.add_wire(160, 144, 160, 288)

    # 2. Upper T (Low-Pass T: R1, R2 along Y=144, shunt C3=2C up to V_BOOT)
    sch.add_wire(160, 144, 176, 144)
    sch.add_symbol("res", 272, 128, "R90", inst_name="R1", value=r_str,
                   windows=["0 0 56 VBottom 2", "3 32 56 VTop 2"])
    sch.add_wire(256, 144, 336, 144)
    sch.add_flag(304, 144, "VT_TOP")
    sch.add_symbol("res", 432, 128, "R90", inst_name="R2", value=r_str,
                   windows=["0 0 56 VBottom 2", "3 32 56 VTop 2"])
    sch.add_wire(416, 144, 464, 144)
    sch.add_wire(304, 144, 304, 112)
    sch.add_symbol("cap", 288, 48, "R0", inst_name="C3", value=c3_str)
    sch.add_wire(304, 48, 304, 32)
    sch.add_flag(304, 32, "V_BOOT")

    # 3. Lower T (High-Pass T: C1, C2 along Y=288, shunt R3=R/2 down to V_BOOT)
    sch.add_wire(160, 288, 192, 288)
    sch.add_symbol("cap", 192, 304, "R270", inst_name="C1", value=c_str)
    sch.add_wire(256, 288, 352, 288)
    sch.add_flag(304, 288, "VT_BOT")
    sch.add_symbol("cap", 352, 304, "R270", inst_name="C2", value=c_str)
    sch.add_wire(416, 288, 464, 288)
    sch.add_wire(304, 288, 304, 320)
    sch.add_symbol("res", 288, 304, "R0", inst_name="R3", value=r3_str)
    sch.add_wire(304, 400, 304, 432)
    sch.add_flag(304, 432, "V_BOOT")

    # 4. Twin-T Summing Bus -> U1 In+
    sch.add_wire(464, 144, 464, 288)
    sch.add_wire(464, 256, 576, 256)
    sch.add_flag(512, 256, "V_PLUS")

    # 5. Op-Amp U1 (Unity-Gain Output Buffer)
    sch.add_symbol("OpAmps\\UniversalOpAmp2", 608, 240, "R0", inst_name="U1")
    sch.add_wire(608, 208, 608, 176)
    sch.add_flag(608, 176, "+15V")
    sch.add_wire(608, 272, 608, 304)
    sch.add_flag(608, 304, "-15V")
    sch.add_wire_path([(576, 224), (544, 224), (544, 128), (688, 128), (688, 240)])
    sch.add_wire(640, 240, 768, 240)
    sch.add_flag(736, 240, "VOUT")

    # 6. Q-Bootstrapping Feedback Divider (Ra, Rb) + Buffer U2
    sch.add_wire(768, 240, 768, 288)
    sch.add_symbol("res", 752, 272, "R0", inst_name="Ra", value=f"{ra_k:g}k")
    sch.add_wire(768, 368, 768, 400)
    sch.add_flag(768, 384, "V_DIV")
    sch.add_symbol("res", 752, 384, "R0", inst_name="Rb", value=f"{rb_k:g}k")
    sch.add_wire(768, 480, 768, 512)
    sch.add_flag(768, 512, "0")

    sch.add_symbol("OpAmps\\UniversalOpAmp2", 896, 368, "R0", inst_name="U2")
    sch.add_wire(768, 384, 864, 384)
    sch.add_wire(896, 336, 896, 304)
    sch.add_flag(896, 304, "+15V")
    sch.add_wire(896, 400, 896, 432)
    sch.add_flag(896, 432, "-15V")
    sch.add_wire_path([(864, 352), (832, 352), (832, 272), (960, 272), (960, 368)])
    sch.add_wire(928, 368, 992, 368)
    sch.add_flag(992, 368, "V_BOOT")

    # 7. Explicit +/-15V DC Supply Sources
    _add_dual_rails(sch, x_pos=960, y_top=80, rail_v=15.0)

    # 8. Directives & .meas Measurements
    f_start = max(1.0, f_notch_hz / 100.0)
    f_stop = f_notch_hz * 100.0
    directives = [
        f";Active Bootstrapped Twin-T Notch Filter (f_notch = {f_notch_khz:.2f} kHz, Q = {q_val:.2f}, R = {r_str}, C = {c_str})",
        ".options meascplxfmt=cartesian",
        f".ac dec 50 {f_start:g} {f_stop:g}",
        f".meas AC gain_lf FIND mag(V(VOUT)/V(VIN)) AT {f_start:g}",
        f".meas AC gain_hf FIND mag(V(VOUT)/V(VIN)) AT {f_stop:g}",
        ".meas AC passband_gain_db PARAM 20*log10(gain_lf)",
        f".meas AC gain_notch FIND mag(V(VOUT)/V(VIN)) AT {f_notch_hz:g}",
        ".meas AC atten_notch_db PARAM 20*log10(gain_lf/gain_notch)",
        ".meas AC notch_min MIN mag(V(VOUT)/V(VIN))",
        ".meas AC notch_depth_db PARAM 20*log10(gain_lf/notch_min)",
        ".meas AC f_3db_low WHEN mag(V(VOUT)/V(VIN))=0.707107*gain_lf FALL=1",
        ".meas AC f_3db_high WHEN mag(V(VOUT)/V(VIN))=0.707107*gain_lf RISE=1",
        ".meas AC f_notch_hz PARAM sqrt(f_3db_low*f_3db_high)",
        ".meas AC bw_3db_hz PARAM f_3db_high-f_3db_low",
        ".meas AC q_eff PARAM f_notch_hz/bw_3db_hz",
    ]
    sch.add_directive_block(start_x=80, start_y=480, lines=directives, line_height=28)
    return sch


def build_voltage_reference_schematic(
    vin_v: float = 12.0,
    vref_v: float = 5.1,
) -> LTspiceSchematic:
    """
    Synthesizes a precision Zener diode shunt voltage reference.
    100% pin-matched and DRC clean.
    """
    sch = LTspiceSchematic(sheet_width=900, sheet_height=600, grid_size=16)

    # 1. DC Input Source at (80, 160 R0): Pin+ (80, 176), Pin- (80, 256)
    sch.add_symbol("voltage", 80, 160, "R0", inst_name="Vin", value=str(vin_v))
    sch.add_wire(80, 128, 80, 176)
    sch.add_wire(80, 128, 320, 128)
    sch.add_flag(80, 128, "VIN")
    sch.add_wire(80, 256, 80, 352)

    # 2. Dropping Resistor R1 at (304, 128 R0): Pin A (320, 144), Pin B (320, 224)
    sch.add_wire(320, 128, 320, 144)
    sch.add_symbol("res", 304, 128, "R0", inst_name="R1", value="680")

    # 3. Reference Node VREF bus at Y=224: spanning from X=320 to X=480
    sch.add_wire(320, 224, 400, 224)
    sch.add_wire(400, 224, 480, 224)
    sch.add_flag(480, 224, "VREF")

    # 4. Zener Diode D1 placed at (336, 304 R180):
    # Pin 2 (Cathode -) at (320, 240) connects to VREF
    # Pin 1 (Anode +) at (320, 304) connects to Ground
    sch.add_symbol("zener", 336, 304, "R180", inst_name="D1", value="BZX84C")
    sch.add_wire(320, 224, 320, 240)
    sch.add_wire(320, 304, 320, 352)

    # 5. Output Filter Capacitor C1 at (384, 240 R0): Pin A (400, 240), Pin B (400, 304)
    sch.add_symbol("cap", 384, 240, "R0", inst_name="C1", value="10u")
    sch.add_wire(400, 224, 400, 240)
    sch.add_wire(400, 304, 400, 352)

    # 6. Load Resistor Rload at (464, 224 R0): Pin A (480, 240), Pin B (480, 320)
    sch.add_symbol("res", 464, 224, "R0", inst_name="Rload", value="10k")
    sch.add_wire(480, 224, 480, 240)
    sch.add_wire(480, 320, 480, 352)

    # 7. Ground Rail along Y=352
    sch.add_wire(80, 352, 480, 352)
    sch.add_flag(80, 352, "0")

    # 8. Directives & Model definition (ensures LTspice never errors on missing model)
    directives = [
        f";Precision Zener Voltage Reference (Vin = {vin_v}V, Vref = {vref_v}V)",
        f".model BZX84C D(Is=1e-14 Bv={float(vref_v):.3f} Ibv=1m)",
        ".tran 10m",
        ".meas TRAN Vref_dc AVG V(VREF) FROM 5m TO 10m",
        ".meas TRAN I_zener AVG I(D1) FROM 5m TO 10m",
    ]
    sch.add_directive_block(start_x=80, start_y=420, lines=directives, line_height=32)
    return sch


def build_bjt_amplifier_schematic(
    vcc_v: float = 12.0,
    r_c_kohm: float = 2.2,
    r_e_ohm: float = 470.0,
) -> LTspiceSchematic:
    """
    Synthesizes a classic Common-Emitter BJT Audio Pre-Amplifier.
    100% pin-matched and DRC clean.
    """
    sch = LTspiceSchematic(sheet_width=1000, sheet_height=700, grid_size=16)

    # 1. DC Supply Source Vcc at (48, 144 R0): Pin+ (48, 160), Pin- (48, 240)
    sch.add_symbol("voltage", 48, 144, "R0", inst_name="Vcc", value=str(vcc_v),
                   windows=["0 -32 16 Right 2", "3 -32 96 Right 2"])
    sch.add_wire(48, 160, 48, 96)
    sch.add_wire(48, 96, 384, 96)
    sch.add_flag(48, 96, "VCC")
    sch.add_wire(48, 240, 48, 480)

    # 2. Base Bias Divider: R1 (top) and R2 (bottom) along X=224
    # R1 at (208, 128 R0): Pin A (224, 144), Pin B (224, 224)
    sch.add_wire(224, 96, 224, 144)
    sch.add_symbol("res", 208, 128, "R0", inst_name="R1", value="33k")
    sch.add_wire(224, 224, 224, 272)
    # R2 at (208, 288 R0): Pin A (224, 304), Pin B (224, 384)
    sch.add_wire(224, 272, 224, 304)
    sch.add_symbol("res", 208, 288, "R0", inst_name="R2", value="6.8k")
    sch.add_wire(224, 384, 224, 480)

    # 3. NPN Transistor Q1 at (320, 224 R0):
    # Collector (384, 224), Base (320, 272), Emitter (384, 320)
    sch.add_symbol("npn", 320, 224, "R0", inst_name="Q1", value="2N2222")
    sch.add_wire(224, 272, 320, 272)  # Base connection

    # 4. Collector Load Resistor Rc at (368, 112 R0): Pin A (384, 128), Pin B (384, 208)
    sch.add_wire(384, 96, 384, 128)
    sch.add_symbol("res", 368, 112, "R0", inst_name="Rc", value=f"{r_c_kohm}k")
    sch.add_wire(384, 208, 384, 224)

    # 5. Emitter Degeneration Resistor Re at (368, 336 R0): Pin A (384, 352), Pin B (384, 432)
    sch.add_wire(384, 320, 384, 352)
    sch.add_symbol("res", 368, 336, "R0", inst_name="Re", value=f"{int(r_e_ohm)}")
    sch.add_wire(384, 432, 384, 480)

    # 6. Emitter Bypass Capacitor Ce at (448, 352 R0): Pin A (464, 352), Pin B (464, 416)
    sch.add_wire(384, 320, 464, 320)
    sch.add_wire(464, 320, 464, 352)
    sch.add_symbol("cap", 448, 352, "R0", inst_name="Ce", value="47u")
    sch.add_wire(464, 416, 464, 480)

    # 7. Input AC Source Vin & Input Coupling Cap Cin
    sch.add_symbol("voltage", 48, 320, "R0", inst_name="Vin", value="0", value2="AC 10m",
                   windows=["0 -32 16 Right 2", "3 -32 96 Right 2"])
    sch.add_wire(48, 336, 48, 272)
    sch.add_wire(48, 272, 96, 272)
    sch.add_flag(48, 272, "VIN")
    sch.add_wire(48, 416, 48, 480)
    # Cin at (96, 288 R270): Pin A (96, 272), Pin B (160, 272)
    sch.add_symbol("cap", 96, 288, "R270", inst_name="Cin", value="10u")
    sch.add_wire(160, 272, 224, 272)

    # 8. Output Coupling Cap Cout at (448, 240 R270): Pin A (448, 224), Pin B (512, 224)
    sch.add_wire(384, 224, 448, 224)
    sch.add_symbol("cap", 448, 240, "R270", inst_name="Cout", value="10u")
    sch.add_wire(512, 224, 576, 224)
    sch.add_flag(576, 224, "VOUT")

    # 9. Ground Rail along Y=480
    sch.add_wire(48, 480, 464, 480)
    sch.add_flag(48, 480, "0")

    # 10. Directives
    directives = [
        ";BJT Common-Emitter Audio Amplifier",
        ".ac dec 50 10 10Meg",
        ".meas AC midband_gain MAX mag(V(VOUT)/V(VIN))",
        ".meas AC f_low WHEN mag(V(VOUT)/V(VIN))=0.7071*midband_gain",
    ]
    sch.add_directive_block(start_x=80, start_y=540, lines=directives, line_height=32)
    return sch


def build_circuit_topology_metadata_ledger(
    schematics_dir: Union[Path, str] = "outputs",
    output_ledger_path: Optional[Union[Path, str]] = None,
) -> Dict[str, Any]:
    """
    Compiles layout metrics, component spacing, and topological invariants
    from all clean verified schematics into an empirical machine-readable metadata ledger.
    """
    import json
    from tennenanchor.core.circuit_linter import CircuitLinter
    from tennenanchor.paths import get_default_topology_ledger_path
    linter = CircuitLinter()
    src_dir = Path(schematics_dir).resolve()
    dest_path = Path(output_ledger_path).resolve() if output_ledger_path else get_default_topology_ledger_path().resolve()
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    files = sorted(src_dir.rglob("*.asc"))
    corpus_entries: List[Dict[str, Any]] = []

    for f in sorted(files):
        lint_res = linter.lint_file(f)
        if not lint_res.get("is_clean", False):
            continue

        entry = {
            "name": f.stem,
            "relative_path": str(f.relative_to(src_dir.parent)).replace("\\", "/"),
            "quality_score": lint_res["quality_score"],
            "components_count": lint_res["components_count"],
            "wires_count": lint_res["wires_count"],
            "flags_count": lint_res["flags_count"],
            "total_pins": lint_res["total_pins"],
            "directives_count": lint_res["directives_count"],
            "is_clean": True,
        }
        corpus_entries.append(entry)

    ledger_payload = {
        "version": "1.0",
        "description": "Empirical topological metadata ledger of verified clean LTspice schematics.",
        "verified_schematics_count": len(corpus_entries),
        "design_rules": {
            "grid_alignment_px": 16,
            "min_horizontal_column_pitch_px": 128,
            "min_vertical_tier_pitch_px": 96,
            "pin_offset_invariants": {
                "resistor_horizontal_r90": {"pin_b_dx": -96, "pin_a_dx": -16, "dy": 16},
                "capacitor_vertical_r0": {"pin_a_dy": 0, "pin_b_dy": 64, "dx": 16},
                "voltage_source_r0": {"pin_plus_dy": 16, "pin_minus_dy": 96, "dx": 0},
                "mosfet_nmos_r0": {"drain": (48, 0), "gate": (0, 80), "source": (48, 96)},
                "mosfet_pmos_m180": {"source": (48, -96), "gate": (0, -80), "drain": (48, 0)},
            },
            "no_forced_window_coordinates": True,
            "clipboard_paste_path_resolution": True,
        },
        "corpus": corpus_entries,
    }

    dest_path.write_text(json.dumps(ledger_payload, indent=2), encoding="utf-8")
    return ledger_payload


_PARAM_ALIASES: Dict[str, Dict[str, str]] = {
    "rc_filter": {"r": "r_kohm", "c": "c_nf", "r1_kohm": "r_kohm", "c1_nf": "c_nf"},
    "buck_boost": {"v_in": "vin_v", "vin": "vin_v", "ind_uh": "l_uh", "c_out_uf": "c_uf", "r_load": "r_load_ohm"},
    "cmos_ota": {"i_bias_ua": "ibias_ua", "c_comp_pf": "cc_pf", "c_load_pf": "cl_pf", "vdd": "vdd_v"},
    "small_signal_ota": {"c_comp_pf": "cc_pf", "c_load_pf": "cl_pf"},
    "bandpass_filter": {"fc_khz": "f0_khz", "f_center_khz": "f0_khz", "q_factor": "q"},
    "voltage_reference": {"v_in": "vin_v", "v_ref": "vref_v"},
    "bjt_amplifier": {"vcc": "vcc_v", "rc_kohm": "r_c_kohm", "re_ohm": "r_e_ohm"},
    "wien_bridge_oscillator": {"fc_khz": "f0_khz", "freq_khz": "f0_khz"},
    "wien_oscillator": {"fc_khz": "f0_khz", "freq_khz": "f0_khz"},
    "twin_t_notch": {"fc_khz": "f_notch_khz", "f0_khz": "f_notch_khz", "q_factor": "q"},
    "notch_filter": {"fc_khz": "f_notch_khz", "f0_khz": "f_notch_khz", "q_factor": "q"},
    "pll_synthesizer": {"fref_khz": "f_ref_khz", "n": "div_n", "bw_khz": "f_bw_khz"},
    "pll": {"fref_khz": "f_ref_khz", "n": "div_n", "bw_khz": "f_bw_khz"},
    "instrumentation_afe": {"ina_gain": "gain", "f_c_khz": "fc_khz", "v_cm": "vcm_v"},
    "ina_afe": {"ina_gain": "gain", "f_c_khz": "fc_khz", "v_cm": "vcm_v"},
    "pipelined_adc": {"fs_khz": "f_clk_khz", "fin_khz": "f_sig_khz", "f_in_khz": "f_sig_khz", "vref": "v_ref", "v_in": "v_amp"},
    "pipeline_adc": {"fs_khz": "f_clk_khz", "fin_khz": "f_sig_khz", "f_in_khz": "f_sig_khz", "vref": "v_ref", "v_in": "v_amp"},
}


def _normalize_builder_params(
    circuit_type: str,
    builder: Callable[..., Any],
    raw_params: Dict[str, Any],
) -> Dict[str, Any]:
    """Maps common LLM parameter aliases and filters unrecognized kwargs safely."""
    aliases = _PARAM_ALIASES.get(circuit_type, {})
    normalized: Dict[str, Any] = {}
    for k, v in raw_params.items():
        if v is None:
            continue
        target_k = aliases.get(k, k)
        if circuit_type == "small_signal_ota" and k == "r_load_kohm":
            normalized["r2_ohm"] = float(v) * 1e3
            continue
        if circuit_type in ("twin_t_notch", "notch_filter") and k == "f_notch_hz":
            normalized["f_notch_khz"] = float(v) / 1e3
            continue
        if target_k not in normalized:
            normalized[target_k] = v

    sig = inspect.signature(builder)
    has_var_kw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values())
    if has_var_kw:
        return normalized
    accepted = set(sig.parameters.keys())
    return {k: v for k, v in normalized.items() if k in accepted}


def synthesize_circuit_topology(
    circuit_type: str,
    params: Optional[Dict[str, Any]] = None,
    output_path: Optional[Union[str, Path]] = None,
) -> Dict[str, Any]:
    """
    Synthesizes any registered LTspice circuit topology (.asc) to disk.
    Supports standard and hierarchical circuit designs with safe parameter normalization.
    """
    c_params = params or {}
    out_path_str = str(output_path) if output_path else f"outputs/{circuit_type}.asc"
    out_path = Path(out_path_str).resolve()
    out_path.parent.mkdir(parents=True, exist_ok=True)

    builders: Dict[str, Callable[..., LTspiceSchematic]] = {
        "rc_filter": build_rc_filter_schematic,
        "buck_boost": build_buck_boost_schematic,
        "cmos_ota": build_cmos_miller_ota_schematic,
        "small_signal_ota": build_small_signal_miller_schematic,
        "bandpass_filter": build_bandpass_filter_schematic,
        "sallen_key_hpf": build_sallen_key_hpf_schematic,
        "voltage_reference": build_voltage_reference_schematic,
        "bjt_amplifier": build_bjt_amplifier_schematic,
        "bjt_audio_amp": build_bjt_amplifier_schematic,
        "wien_bridge_oscillator": build_wien_bridge_oscillator_schematic,
        "wien_oscillator": build_wien_bridge_oscillator_schematic,
        "twin_t_notch": build_twin_t_notch_schematic,
        "notch_filter": build_twin_t_notch_schematic,
    }

    if circuit_type in builders:
        builder = builders[circuit_type]
        safe_params = _normalize_builder_params(circuit_type, builder, c_params)
        sch = builder(**safe_params)
    elif circuit_type in ("hierarchical_filter", "active_filter"):
        safe_params = _normalize_builder_params(circuit_type, build_hierarchical_active_filter_schematic, c_params)
        top, sub = build_hierarchical_active_filter_schematic(**safe_params)
        top_path = out_path.parent / "hierarchical" / "top_active_filter.asc"
        sub_path = out_path.parent / "hierarchical" / "opamp_core.asc"
        top.save(top_path)
        sub.save(sub_path)
        return {
            "status": "ok",
            "circuit_type": circuit_type,
            "is_hierarchical": True,
            "top_path": str(top_path),
            "sub_path": str(sub_path),
            "summary": (
                f"[CIRCUIT SYNTHESIZED: {circuit_type} (Hierarchical)]\n"
                f"Top Schematic: {top_path}\n"
                f"Subcircuit Block: {sub_path}\n"
                f"Components: {len(top.symbols)} top symbols, {len(sub.symbols)} sub symbols\n"
                f"Ready to simulate via: app_execute_recipe(app='ltspice', recipe='open_schematic', params={{'path': r'{top_path}'}})"
            ),
        }
    elif circuit_type in ("pipelined_adc", "pipeline_adc"):
        from tennenanchor.core.pipelined_adc_builder import generate_pipelined_adc_system

        safe_params = _normalize_builder_params(circuit_type, generate_pipelined_adc_system, c_params)
        target_dir = (
            out_path
            if out_path.suffix == ""
            else out_path.parent / "hierarchical" / "pipelined_adc"
        )
        safe_params.pop("target_dir", None)
        generated = generate_pipelined_adc_system(target_dir=target_dir, **safe_params)
        top_path = generated["top_pipelined_adc.asc"]
        asc_files = [str(v) for k, v in sorted(generated.items()) if k.endswith(".asc")]
        return {
            "status": "ok",
            "circuit_type": "pipelined_adc",
            "is_hierarchical": True,
            "top_path": str(top_path),
            "files": {k: str(v) for k, v in generated.items()},
            "schematics_count": len(asc_files),
            "summary": (
                f"[CIRCUIT SYNTHESIZED: pipelined_adc (3-Level Hierarchical 5-Bit Pipelined ADC)]\n"
                f"Top Schematic: {top_path}\n"
                f"Modules: 6 sub-blocks (th_cell, clk_gen, sha_front, 3x mdac_stage, flash_backend, digital_align_dac)\n"
                f"Artifacts: {len(generated)} files ({len(asc_files)} .asc schematics + 6 .asy symbols + 1 .plt plot)\n"
                f"Ready to simulate via: app_execute_recipe(app='ltspice', recipe='open_schematic', params={{'path': r'{top_path}'}})"
            ),
        }
    elif circuit_type in ("pll_synthesizer", "pll"):
        from tennenanchor.core.hierarchical_circuits import generate_pll_synthesizer_system

        safe_params = _normalize_builder_params(circuit_type, generate_pll_synthesizer_system, c_params)
        target_dir = (
            out_path
            if out_path.suffix == ""
            else out_path.parent / "hierarchical" / "pll_synthesizer"
        )
        safe_params.pop("target_dir", None)
        generated = generate_pll_synthesizer_system(target_dir=target_dir, **safe_params)
        top_path = generated["top_pll_synthesizer.asc"]
        asc_files = [str(v) for k, v in sorted(generated.items()) if k.endswith(".asc")]
        return {
            "status": "ok",
            "circuit_type": "pll_synthesizer",
            "is_hierarchical": True,
            "top_path": str(top_path),
            "files": {k: str(v) for k, v in generated.items()},
            "schematics_count": len(asc_files),
            "summary": (
                f"[CIRCUIT SYNTHESIZED: pll_synthesizer (3-Level Hierarchical Type-II PLL)]\n"
                f"Top Schematic: {top_path}\n"
                f"Modules: loop_filter, vco_core -> phase_det_filter, vco_divider -> top_pll_synthesizer\n"
                f"Artifacts: {len(generated)} files ({len(asc_files)} .asc + 4 .asy + 1 .plt)\n"
                f"Ready to simulate via: app_execute_recipe(app='ltspice', recipe='open_schematic', params={{'path': r'{top_path}'}})"
            ),
        }
    elif circuit_type in ("instrumentation_afe", "ina_afe"):
        from tennenanchor.core.hierarchical_circuits import generate_instrumentation_afe_system

        safe_params = _normalize_builder_params(circuit_type, generate_instrumentation_afe_system, c_params)
        target_dir = (
            out_path
            if out_path.suffix == ""
            else out_path.parent / "hierarchical" / "instrumentation_afe"
        )
        safe_params.pop("target_dir", None)
        generated = generate_instrumentation_afe_system(target_dir=target_dir, **safe_params)
        top_path = generated["top_instrumentation_afe.asc"]
        asc_files = [str(v) for k, v in sorted(generated.items()) if k.endswith(".asc")]
        return {
            "status": "ok",
            "circuit_type": "instrumentation_afe",
            "is_hierarchical": True,
            "top_path": str(top_path),
            "files": {k: str(v) for k, v in generated.items()},
            "schematics_count": len(asc_files),
            "summary": (
                f"[CIRCUIT SYNTHESIZED: instrumentation_afe (3-Level Hierarchical 3-OpAmp INA + Butterworth AAF)]\n"
                f"Top Schematic: {top_path}\n"
                f"Modules: opamp_stage -> ina_3opamp, aaf_butterworth -> top_instrumentation_afe\n"
                f"Artifacts: {len(generated)} files ({len(asc_files)} .asc + 3 .asy)\n"
                f"Ready to simulate via: app_execute_recipe(app='ltspice', recipe='open_schematic', params={{'path': r'{top_path}'}})"
            ),
        }
    else:
        return {"status": "error", "error": f"Unknown circuit_type '{circuit_type}'"}

    sch.save(out_path)
    return {
        "status": "ok",
        "circuit_type": circuit_type,
        "is_hierarchical": False,
        "file": str(out_path),
        "symbols_count": len(sch.symbols),
        "wires_count": len(sch.wires),
        "flags_count": len(sch.flags),
        "directives_count": len(sch.directives),
        "summary": (
            f"[CIRCUIT SYNTHESIZED: {circuit_type}]\n"
            f"File: {out_path}\n"
            f"Components: {len(sch.symbols)} symbols, {len(sch.wires)} wires, {len(sch.flags)} flags\n"
            f"Directives: {len(sch.directives)} text lines\n"
            f"Ready to simulate via: app_execute_recipe(app='ltspice', recipe='open_schematic', params={{'path': r'{out_path}'}})"
        ),
    }




