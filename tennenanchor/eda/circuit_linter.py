"""
Circuit Schematic Linter and Geometric Topology Validator for TennenAnchor EDA.
Provides design-rule checking for pin connectivity, AABB bounding box collision, and routing cleanliness.
"""

from tennenanchor.core.circuit_linter import (
    BoundingBox,
    CircuitLinter,
    format_lint_report,
    parse_asy_pins,
    get_symbol_pins_and_bbox,
)

__all__ = [
    "BoundingBox",
    "CircuitLinter",
    "format_lint_report",
    "parse_asy_pins",
    "get_symbol_pins_and_bbox",
]
