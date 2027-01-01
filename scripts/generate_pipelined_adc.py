"""
CLI runner for synthesizing the 3-level hierarchical 5-Bit Pipelined ADC in LTspice.

Delegates directly to `core.pipelined_adc_builder.generate_pipelined_adc_system`.
"""

from __future__ import annotations

import argparse
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tennenanchor.core.pipelined_adc_builder import generate_pipelined_adc_system


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Synthesize a 3-level hierarchical 5-Bit (3x 1.5-Bit/Stage + 2-Bit Flash) Pipelined ADC for LTspice."
    )
    parser.add_argument(
        "--out",
        default="outputs/hierarchical/pipelined_adc",
        help="Output directory for generated .asc, .asy, and .plt files.",
    )
    parser.add_argument("--f-clk-khz", type=float, default=100.0, help="Sampling clock frequency in kHz (default: 100).")
    parser.add_argument("--f-sig-khz", type=float, default=1.0, help="Input sine frequency in kHz (default: 1.0).")
    parser.add_argument("--v-amp", type=float, default=0.95, help="Input sine amplitude in Volts (default: 0.95).")
    parser.add_argument("--v-ref", type=float, default=1.0, help="Full-scale reference voltage +/-Vref in Volts (default: 1.0).")
    args = parser.parse_args()

    files = generate_pipelined_adc_system(
        target_dir=args.out,
        f_clk_khz=args.f_clk_khz,
        f_sig_khz=args.f_sig_khz,
        v_amp=args.v_amp,
        v_ref=args.v_ref,
    )
    print(f"Synthesized {len(files)} hierarchical Pipelined ADC files in {files['top_pipelined_adc.asc'].parent}")


if __name__ == "__main__":
    main()
