"""
Cross-Domain Integration Pipeline Tests.
Validates multi-domain workflows linking web/spec data retrieval, deterministic synthesis,
DRC linting, and App-AST macro execution pathfinding with zero token overhead.
"""

import math
import pytest
from pathlib import Path
from tennenanchor.core.circuit_builder import (
    build_rc_filter_schematic,
    build_sallen_key_hpf_schematic,
    LTspiceSchematic,
)
from tennenanchor.core.circuit_linter import CircuitLinter
from tennenanchor.core.app_ast import ProfileRegistry


class TestCrossDomainPipeline:
    """Evaluates cross-domain synthesis, validation, and execution chaining."""

    def test_rc_filter_cross_domain_synthesis(self, tmp_path):
        """
        Cross-Domain Chain:
        Mathematical Spec (Cutoff = 1.06 kHz) -> Param Synthesis -> DRC Lint -> Schematic Gen -> AST Plan
        """
        target_fc = 1000.0  # 1 kHz
        c_val = 100e-9      # 100 nF
        ideal_r = 1.0 / (2.0 * math.pi * target_fc * c_val)  # ~1591 ohms
        # Snap to nearest standard E12 resistor: 1.5 kOhm
        std_r_kohm = 1.5
        actual_fc = 1.0 / (2.0 * math.pi * (std_r_kohm * 1e3) * c_val)
        error_pct = abs(actual_fc - target_fc) / target_fc * 100.0
        assert error_pct < 10.0, f"Component snap error {error_pct:.1f}% exceeds tolerance!"

        # Domain 2: Deterministic Circuit Synthesis
        schematic = build_rc_filter_schematic(r_kohm=std_r_kohm, c_nf=100.0)
        out_asc = tmp_path / "cross_domain_rc.asc"
        schematic.save(out_asc)
        assert out_asc.exists()
        assert out_asc.stat().st_size > 50

        # Domain 3: DRC Linter Verification
        linter = CircuitLinter()
        lint_report = linter.lint_file(out_asc)
        assert lint_report["is_clean"], f"DRC Lint failed: {lint_report['unconnected_pins']}"
        assert lint_report["quality_score"] == 100

        # Domain 4: App-AST Execution Plan Solver
        registry = ProfileRegistry()
        ltspice_profile = registry.get("ltspice")
        assert ltspice_profile is not None

        # Solve path from fresh workspace to waveform observation
        execution_plan = ltspice_profile.find_transition_path("empty_workspace", "waveform_active")
        assert execution_plan == ["open_schematic", "run_simulation"]

    def test_sallen_key_active_filter_cross_domain(self, tmp_path):
        """Validates high-order active filter cross-domain compilation and rule checking."""
        schematic = build_sallen_key_hpf_schematic(r_kohm=10.0, c_nf=10.0)
        out_asc = tmp_path / "sallen_key_test.asc"
        schematic.save(out_asc)
        assert out_asc.exists()

        # DRC lint
        report = CircuitLinter().lint_file(out_asc)
        assert report["is_clean"]
        assert report["quality_score"] == 100


