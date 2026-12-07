---
name: eda-hierarchical-design
description: >-
  Use this skill when designing, scaling, or debugging custom flat or multi-level
  hierarchical LTspice schematics (.asc/.asy) beyond built-in topologies—such as
  scaling N-bit pipelined ADCs, building multi-stage analog front-ends, or
  creating new active filters/oscillators/PLLs.
---

# Hierarchical & Custom LTspice EDA Design Runbook

Follow this verified pipeline to synthesize DRC-clean, electrically accurate LTspice schematics without floating pins, wire shorts, or SPICE syntax popups.

## 1. Reuse Grid-Snapped Primitives
- Build `.asc` files with `LTspiceSchematic(grid_size=16)` from `eda/schematic_ast.py` so every symbol, wire, and flag snaps to the 16px grid.
- For hierarchical `BLOCK` symbols (`.asy`), reuse `_build_block_asy` (`core/pipelined_adc_builder.py` / `core/hierarchical_circuits.py`) on the 16px grid with `PINATTR PinName` matching the child `.asc` `FLAG` names 1-for-1.
- For reusable standard subcircuits or supply rails, import `_add_dual_rails` and `_fmt_eng` from `core/circuit_builder.py`.

## 2. Electrical & Geometric Design Rules
1. **Explicit Supply Rails**: Whenever a schematic uses active devices (`UniversalOpAmp2`, op-amps, transistors) and simulation directives (`.ac`, `.tran`, `.dc`, `.op`), drive every rail (`+15V`, `-15V`, `VDD`, `VCC`) with explicit `voltage` sources (`_add_dual_rails`).
2. **Non-Shorting Return Routing**: Never draw a single wire segment whose path passes straight across both terminals of a 2-pin passive (`res`, `cap`, `ind`, `diode`). Route feedback/return paths around components on separate tracks.
3. **Hierarchical Clock & Alignment Scaling** (for N-bit pipelines):
   - Alternate `mdac_stage` phases (`PHI2 -> PHI1 -> PHI2 -> ...`) after a `PHI1` front-end SHA.
   - Match `flash_backend` clock phase to the final `mdac_stage` residual phase.
   - Extend `digital_align_dac` shift-register tap counts (`N-1` taps for `VSH_REF`, `N-2` down to `1` for stage codes) and binary/RSD DAC weights cleanly.

## 3. SPICE Directive & `.meas` Hygiene
- Never nest `min()`/`max()` inside `.meas ... WHEN ...`; capture `MIN`/`MAX` in one `.meas` statement and query crossing thresholds cleanly, or use `sqrt(f_low * f_high)`.
- For `.ac` designs using `.meas AC PARAM` (`20*log10(...)`, `sqrt(...)`), include `.options meascplxfmt=cartesian` to prevent dB-reformatted scalar outputs.
- For `.ac` schematics, skip custom `[AC Analysis]` `.plt` files and rely on `plot_trace` for auto-ranged log Bode plots.

## 4. Two-Gate Verification (DRC + Live `.log` Specs)
1. **Gate 1 — Recursive Structural DRC**:
   - Run `CircuitLinter().lint_hierarchy(top_asc)` (or `app_lint_circuit` via MCP).
   - Require `is_clean == True`, `min_quality_score == 100`, `port_mismatches == []`, and `warnings == []` before opening LTspice.
2. **Gate 2 — Live LTspice Simulation & `.log` Audit**:
   - Run `app_execute_recipe(app="ltspice", recipe="open_schematic", params={"path": "..."})` followed by `app_execute_recipe(app="ltspice", recipe="run_simulation")`.
   - If a leftover `SPICE Output Log` window blocks focus, inspect with `desktop_inspect` and close it with `desktop_step` before retrying.
   - Read the generated `.log` file and assert every `.meas` target electrically (e.g., cutoff/notch frequency, attenuation depth, `SQNR_DB`, `ENOB_BITS`, operating-point convergence).
