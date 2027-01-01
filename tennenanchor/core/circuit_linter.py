"""
Circuit Schematic Linter and Geometric Topology Validator for TennenAnchor.
Validates LTspice (.asc) schematics against physical design rules:
- Pin connectivity (identifies floating / unconnected component pins)
- Symbol bounding box collisions (detects overlapping components)
- Wire-to-pin alignment
- Layout cleanliness score (0 to 100)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union


@dataclass
class BoundingBox:
    x1: int
    y1: int
    x2: int
    y2: int

    def intersects(self, other: BoundingBox, margin: int = 4) -> bool:
        """Checks if two AABBs overlap, accounting for a tolerance margin."""
        return not (
            self.x2 - margin <= other.x1 or
            self.x1 + margin >= other.x2 or
            self.y2 - margin <= other.y1 or
            self.y1 + margin >= other.y2
        )


def _rotate_point(px: int, py: int, rotation: str) -> Tuple[int, int]:
    """Transforms relative (px, py) coordinates using LTspice rotation/mirroring."""
    r = (rotation or "R0").upper()
    if r == "R0":
        return px, py
    elif r == "R90":
        return -py, px
    elif r == "R180":
        return -px, -py
    elif r == "R270":
        return py, -px
    elif r == "M0":
        return -px, py
    elif r == "M90":
        return -py, -px
    elif r == "M180":
        return px, -py
    elif r == "M270":
        return py, px
    return px, py


def _transform_local_symbol(
    x: int,
    y: int,
    rot: str,
    local_pins: List[Tuple[str, int, int]],
    local_bbox: Tuple[int, int, int, int],
) -> Tuple[List[Tuple[str, int, int]], BoundingBox]:
    """Transforms local symbol pins and bounding box corners into schematic coordinates."""
    pins = []
    for pname, px, py in local_pins:
        dx, dy = _rotate_point(px, py, rot)
        pins.append((pname, x + dx, y + dy))
    lx1, ly1, lx2, ly2 = local_bbox
    c1x, c1y = _rotate_point(lx1, ly1, rot)
    c2x, c2y = _rotate_point(lx2, ly2, rot)
    bbox = BoundingBox(x + min(c1x, c2x), y + min(c1y, c2y), x + max(c1x, c2x), y + max(c1y, c2y))
    return pins, bbox


def parse_asy_pins(
    asy_path: Path, x: int, y: int, rot: str
) -> Tuple[List[Tuple[str, int, int]], BoundingBox]:
    """Parses pin coordinates directly from an LTspice symbol file (.asy)."""
    raw_pins: List[Tuple[str, int, int]] = []
    min_x, min_y, max_x, max_y = 0, 0, 32, 32
    if asy_path.exists():
        lines = asy_path.read_text(encoding="utf-8", errors="replace").splitlines()
        cur_pin_coord: Optional[Tuple[int, int]] = None
        for l in lines:
            parts = l.strip().split()
            if not parts:
                continue
            if parts[0].upper() == "PIN" and len(parts) >= 3:
                try:
                    px, py = int(parts[1]), int(parts[2])
                    cur_pin_coord = (px, py)
                except ValueError:
                    pass
            elif parts[0].upper() == "PINATTR" and len(parts) >= 3 and cur_pin_coord:
                if parts[1].upper() == "PINNAME":
                    pname = parts[2]
                    raw_pins.append((pname, cur_pin_coord[0], cur_pin_coord[1]))
                    cur_pin_coord = None
            elif parts[0].upper() == "RECTANGLE" and len(parts) >= 6:
                try:
                    rx1, ry1, rx2, ry2 = int(parts[2]), int(parts[3]), int(parts[4]), int(parts[5])
                    min_x = min(rx1, rx2)
                    min_y = min(ry1, ry2)
                    max_x = max(rx1, rx2)
                    max_y = max(ry1, ry2)
                except ValueError:
                    pass

    return _transform_local_symbol(x, y, rot, raw_pins, (min_x, min_y, max_x, max_y))


def get_symbol_pins_and_bbox(
    name: str, x: int, y: int, rot: str = "R0", parent_dir: Optional[Path] = None
) -> Tuple[List[Tuple[str, int, int]], BoundingBox]:
    """
    Computes exact terminal pin coordinates and bounding box for standard LTspice symbols.
    Geometry extracted directly from native LTspice .asy library.
    """
    norm_name = name.lower().replace(".asy", "").split("\\")[-1]
    rot = rot.upper()
    pins: List[Tuple[str, int, int]] = []
    bbox = BoundingBox(x, y, x + 32, y + 32)

    # Check for local custom .asy first
    if parent_dir:
        asy_candidate = parent_dir / f"{norm_name}.asy"
        if not asy_candidate.exists():
            asy_candidate = parent_dir / f"{name}.asy"
        if asy_candidate.exists():
            return parse_asy_pins(asy_candidate, x, y, rot)

    if norm_name in ("voltage", "vsource", "bv"):
        return _transform_local_symbol(x, y, rot, [("+", 0, 16), ("-", 0, 96)], (-32, 16, 32, 96))

    elif norm_name == "res":
        return _transform_local_symbol(x, y, rot, [("A", 16, 16), ("B", 16, 96)], (0, 16, 32, 96))

    elif norm_name in ("cap", "polcap"):
        return _transform_local_symbol(x, y, rot, [("A", 16, 0), ("B", 16, 64)], (0, 0, 32, 64))

    elif norm_name in ("ind", "inductor"):
        return _transform_local_symbol(x, y, rot, [("A", 16, 16), ("B", 16, 96)], (0, 16, 32, 96))

    elif norm_name in ("diode", "schottky", "zener"):
        return _transform_local_symbol(x, y, rot, [("A", 16, 0), ("K", 16, 64)], (0, 0, 32, 64))

    elif norm_name in ("nmos", "pmos"):
        if rot == "R0":
            pins = [("D", x + 48, y), ("G", x, y + 80), ("S", x + 48, y + 96)]
            bbox = BoundingBox(x, y, x + 48, y + 96)
        elif rot in ("M180", "R180"):
            pins = [("S", x + 48, y - 96), ("G", x, y - 80), ("D", x + 48, y)]
            bbox = BoundingBox(x, y - 96, x + 48, y)
        else:
            pins = [("D", x + 48, y), ("G", x, y + 80), ("S", x + 48, y + 96)]
            bbox = BoundingBox(x, y, x + 48, y + 96)

    elif norm_name in ("npn", "bjt"):
        pins = [("C", x + 64, y), ("B", x, y + 48), ("E", x + 64, y + 96)]
        bbox = BoundingBox(x, y, x + 64, y + 96)

    elif norm_name == "pnp":
        pins = [("C", x + 64, y), ("B", x, y + 48), ("E", x + 64, y + 96)]
        bbox = BoundingBox(x, y, x + 64, y + 96)

    elif norm_name in ("current", "isource", "bi", "bi2"):
        return _transform_local_symbol(x, y, rot, [("+", 0, 16), ("-", 0, 96)], (-32, 16, 32, 96))

    elif norm_name in ("g", "e"):
        # Voltage-controlled sources
        if rot == "R180":
            pins = [("Out+", x, y - 96), ("Out-", x, y - 16), ("NC+", x + 48, y - 32), ("NC-", x + 48, y - 80)]
        else:
            pins = [("Out+", x, y + 16), ("Out-", x, y + 96), ("NC+", x - 48, y + 80), ("NC-", x - 48, y + 32)]
        bbox = BoundingBox(x - 48, y, x + 48, y + 96)

    elif norm_name in ("sw", "switch"):
        # Native LTspice sw.asy: A=(0,16), B=(0,96), NC+=(-48,80), NC-=(-48,32)
        return _transform_local_symbol(
            x,
            y,
            rot,
            [("A", 0, 16), ("B", 0, 96), ("NC+", -48, 80), ("NC-", -48, 32)],
            (-48, 16, 32, 96),
        )

    elif "opamp" in norm_name:
        # Standard LTspice Op-Amp (UniversalOpAmp2, opamp2)
        return _transform_local_symbol(
            x,
            y,
            rot,
            [("IN+", -32, 16), ("IN-", -32, -16), ("V+", 0, -32), ("V-", 0, 32), ("OUT", 32, 0)],
            (-32, -32, 32, 32),
        )

    else:
        # Generic block / IC symbol
        pins = [("P1", x, y), ("P2", x + 32, y + 32)]
        bbox = BoundingBox(x, y, x + 48, y + 48)

    return pins, bbox


def is_point_on_wire(px: int, py: int, x1: int, y1: int, x2: int, y2: int) -> bool:
    """Checks if point (px, py) lies on orthogonal wire segment (x1, y1) -> (x2, y2)."""
    if x1 == x2:  # Vertical wire
        if px == x1 and min(y1, y2) <= py <= max(y1, y2):
            return True
    elif y1 == y2:  # Horizontal wire
        if py == y1 and min(x1, x2) <= px <= max(x1, x2):
            return True
    return False


class CircuitLinter:
    """Evaluates schematic files (.asc) for electrical and geometric design rule violations."""

    def lint_file(self, asc_path: Union[Path, str]) -> Dict[str, Any]:
        p = Path(asc_path).resolve()
        if not p.exists():
            return {"status": "error", "error": f"File not found: {p}"}

        lines = p.read_text(encoding="utf-8", errors="replace").splitlines()

        symbols: List[Dict[str, Any]] = []
        wires: List[Tuple[int, int, int, int]] = []
        flags: List[Tuple[int, int, str]] = []
        directives: List[str] = []

        current_sym: Optional[Dict[str, Any]] = None

        for line in lines:
            line_str = line.strip()
            if not line_str:
                continue

            parts = line_str.split()
            cmd = parts[0].upper()

            if cmd == "SYMBOL":
                if current_sym:
                    symbols.append(current_sym)
                name = parts[1]
                sx, sy = int(parts[2]), int(parts[3])
                rot = parts[4] if len(parts) > 4 else "R0"
                pins, bbox = get_symbol_pins_and_bbox(name, sx, sy, rot, parent_dir=p.parent)
                current_sym = {
                    "name": name,
                    "x": sx,
                    "y": sy,
                    "rotation": rot,
                    "inst_name": None,
                    "value": None,
                    "pins": pins,
                    "bbox": bbox,
                }
            elif cmd == "SYMATTR" and current_sym:
                if len(parts) >= 3:
                    attr_name = parts[1]
                    attr_val = " ".join(parts[2:])
                    if attr_name == "InstName":
                        current_sym["inst_name"] = attr_val
                    elif attr_name == "Value":
                        current_sym["value"] = attr_val
            elif cmd == "WIRE" and len(parts) >= 5:
                if current_sym:
                    symbols.append(current_sym)
                    current_sym = None
                wires.append((int(parts[1]), int(parts[2]), int(parts[3]), int(parts[4])))
            elif cmd == "FLAG" and len(parts) >= 4:
                if current_sym:
                    symbols.append(current_sym)
                    current_sym = None
                flags.append((int(parts[1]), int(parts[2]), parts[3]))
            elif cmd == "TEXT":
                if current_sym:
                    symbols.append(current_sym)
                    current_sym = None
                directives.append(line_str)

        if current_sym:
            symbols.append(current_sym)

        # 1. Connectivity Verification
        unconnected_pins: List[Dict[str, Any]] = []
        for sym in symbols:
            inst = sym["inst_name"] or sym["name"]
            for pin_name, px, py in sym["pins"]:
                # Check if this pin touches any wire segment
                connected = False
                for wx1, wy1, wx2, wy2 in wires:
                    if is_point_on_wire(px, py, wx1, wy1, wx2, wy2):
                        connected = True
                        break
                if not connected:
                    # Check if directly attached to a flag
                    for fx, fy, _ in flags:
                        if px == fx and py == fy:
                            connected = True
                            break

                if not connected:
                    unconnected_pins.append({
                        "component": inst,
                        "pin": pin_name,
                        "location": (px, py),
                    })

        # 2. Collision Detection (AABB bounding box intersections)
        collisions: List[Dict[str, Any]] = []
        for i in range(len(symbols)):
            for j in range(i + 1, len(symbols)):
                s1 = symbols[i]
                s2 = symbols[j]
                if s1["bbox"].intersects(s2["bbox"]):
                    collisions.append({
                        "component1": s1["inst_name"] or s1["name"],
                        "component2": s2["inst_name"] or s2["name"],
                        "bbox1": (s1["bbox"].x1, s1["bbox"].y1, s1["bbox"].x2, s1["bbox"].y2),
                        "bbox2": (s2["bbox"].x1, s2["bbox"].y1, s2["bbox"].x2, s2["bbox"].y2),
                    })

        # 3. Electrical Warnings (undriven supply rails, wire shorting 2-pin passives, SPICE .meas pitfalls)
        warnings = self._detect_undriven_supply_warnings(symbols, wires, flags, directives)
        warnings.extend(self._detect_spice_directive_warnings(directives))
        for sym in symbols:
            base = sym["name"].lower().replace(".asy", "").split("\\")[-1]
            if base in ("res", "cap", "polcap", "ind", "inductor", "diode", "schottky", "zener") and len(sym["pins"]) == 2:
                (_, x1, y1), (_, x2, y2) = sym["pins"]
                for wx1, wy1, wx2, wy2 in wires:
                    if is_point_on_wire(x1, y1, wx1, wy1, wx2, wy2) and is_point_on_wire(x2, y2, wx1, wy1, wx2, wy2):
                        inst = sym["inst_name"] or sym["name"]
                        warnings.append(
                            f"Shorted 2-pin component '{inst}': wire ({wx1},{wy1})-({wx2},{wy2}) bridges both terminals."
                        )
                        break

        # 4. Scoring
        total_pins = sum(len(s["pins"]) for s in symbols)
        pin_penalty = len(unconnected_pins) * 20
        collision_penalty = len(collisions) * 25
        score = max(0, 100 - pin_penalty - collision_penalty)
        is_clean = (len(unconnected_pins) == 0 and len(collisions) == 0)

        return {
            "status": "ok",
            "file": str(p),
            "is_clean": is_clean,
            "quality_score": score,
            "components_count": len(symbols),
            "wires_count": len(wires),
            "flags_count": len(flags),
            "total_pins": total_pins,
            "unconnected_pins": unconnected_pins,
            "collisions": collisions,
            "warnings": warnings,
            "directives_count": len(directives),
        }

    @staticmethod
    def _detect_undriven_supply_warnings(
        symbols: List[Dict[str, Any]],
        wires: List[Tuple[int, int, int, int]],
        flags: List[Tuple[int, int, str]],
        directives: List[str],
    ) -> List[str]:
        """Detects common supply rail flags on simulatable sheets that lack any connected voltage source."""
        import re
        from collections import deque

        has_sim_directive = any(
            re.search(r"!(?:\s*)\.(ac|tran|dc|op)\b", d, re.IGNORECASE)
            for d in directives
        )
        if not has_sim_directive:
            return []

        supply_names = {"+15V", "-15V", "+12V", "-12V", "+5V", "-5V", "VDD", "VCC"}
        present_rails: Dict[str, str] = {}
        for _, _, fname in flags:
            up = fname.upper()
            if up in supply_names and up not in present_rails:
                present_rails[up] = fname
        if not present_rails:
            return []

        # Collect voltage/behavioral source pins as initial driven seeds
        seed_points: List[Tuple[int, int]] = []
        for sym in symbols:
            base = sym["name"].lower().replace(".asy", "").split("\\")[-1]
            if base in ("voltage", "vsource", "bv"):
                for _, px, py in sym["pins"]:
                    seed_points.append((px, py))

        if not seed_points:
            return [
                f"Potentially undriven supply rail '{fname}' (no voltage source connected)."
                for fname in present_rails.values()
            ]

        # BFS over connected wire segments and shared flag names
        visited_wires: set[int] = set()
        driven_flags: set[str] = set()
        queue: deque[Tuple[int, int]] = deque(seed_points)
        visited_pts: set[Tuple[int, int]] = set(seed_points)

        def _enqueue_pt(pt: Tuple[int, int]) -> None:
            if pt not in visited_pts:
                visited_pts.add(pt)
                queue.append(pt)

        while queue:
            px, py = queue.popleft()
            for fx, fy, fname in flags:
                if fx == px and fy == py:
                    up = fname.upper()
                    if up not in driven_flags:
                        driven_flags.add(up)
                        for f2x, f2y, f2name in flags:
                            if f2name.upper() == up:
                                _enqueue_pt((f2x, f2y))

            for idx, (wx1, wy1, wx2, wy2) in enumerate(wires):
                if idx in visited_wires:
                    continue
                if is_point_on_wire(px, py, wx1, wy1, wx2, wy2):
                    visited_wires.add(idx)
                    _enqueue_pt((wx1, wy1))
                    _enqueue_pt((wx2, wy2))
                    for fx, fy, fname in flags:
                        if is_point_on_wire(fx, fy, wx1, wy1, wx2, wy2):
                            up = fname.upper()
                            if up not in driven_flags:
                                driven_flags.add(up)
                                for f2x, f2y, f2name in flags:
                                    if f2name.upper() == up:
                                        _enqueue_pt((f2x, f2y))

        warnings: List[str] = []
        for up, fname in present_rails.items():
            if up not in driven_flags:
                warnings.append(
                    f"Potentially undriven supply rail '{fname}' (no voltage source connected)."
                )
        return warnings

    @staticmethod
    def _detect_spice_directive_warnings(directives: List[str]) -> List[str]:
        """Detects common SPICE .meas syntax and Bode formatting pitfalls before LTspice execution."""
        import re

        warnings: List[str] = []
        has_cartesian = any(re.search(r"meascplxfmt\s*=\s*cartesian", d, re.IGNORECASE) for d in directives)
        nested_when_re = re.compile(r"\.meas\b.*\bwhen\b.*\b(?:min|max|avg|rms|pp)\s*\(", re.IGNORECASE)
        ac_param_re = re.compile(r"\.meas\s+ac\b.*\bparam\b.*\b(?:log10|sqrt)\s*\(", re.IGNORECASE)

        warned_nested = False
        warned_cartesian = False
        for d in directives:
            if not warned_nested and nested_when_re.search(d):
                warnings.append(
                    "Invalid SPICE .meas syntax: nested aggregate (min/max/avg/rms/pp) inside WHEN clause triggers LTspice syntax error."
                )
                warned_nested = True
            if not has_cartesian and not warned_cartesian and ac_param_re.search(d):
                warnings.append(
                    "SPICE .meas AC PARAM uses log10/sqrt without '.options meascplxfmt=cartesian' (LTspice defaults to Bode dB formatting)."
                )
                warned_cartesian = True
        return warnings

    def lint_hierarchy(self, top_asc_path: Union[Path, str]) -> Dict[str, Any]:
        """
        Recursively lints a hierarchical LTspice schematic tree:
        - Runs lint_file on the top sheet and every local sub-block .asc
        - Computes max hierarchy depth (top=1)
        - Checks port parity between each <block>.asy PINNAME and <block>.asc FLAGs
        """
        top_path = Path(top_asc_path).resolve()
        if not top_path.exists():
            return {"status": "error", "error": f"File not found: {top_path}"}

        visited: set[Path] = set()
        sheets: List[Dict[str, Any]] = []
        port_mismatches: List[Dict[str, Any]] = []
        all_warnings: List[str] = []
        max_depth = 1

        def _extract_asy_pin_names(asy_path: Path) -> List[str]:
            pin_names: List[str] = []
            for line in asy_path.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.strip().split()
                if len(parts) >= 3 and parts[0].upper() == "PINATTR" and parts[1].upper() == "PINNAME":
                    pin_names.append(parts[2])
            return pin_names

        def _extract_asc_flags(asc_path: Path) -> set[str]:
            found: set[str] = set()
            for line in asc_path.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.strip().split()
                if len(parts) >= 4 and parts[0].upper() == "FLAG":
                    found.add(parts[3])
            return found

        def _walk(asc_file: Path, depth: int) -> None:
            nonlocal max_depth
            resolved = asc_file.resolve()
            if resolved in visited or not resolved.exists():
                return
            visited.add(resolved)
            max_depth = max(max_depth, depth)

            report = self.lint_file(resolved)
            report["depth"] = depth
            sheets.append(report)
            for w in report.get("warnings", []):
                all_warnings.append(f"{resolved.name}: {w}")

            # Discover child hierarchical blocks in the same directory
            seen_blocks: set[str] = set()
            for line in resolved.read_text(encoding="utf-8", errors="replace").splitlines():
                parts = line.strip().split()
                if len(parts) >= 2 and parts[0].upper() == "SYMBOL":
                    sym_name = parts[1].replace(".asy", "").split("\\")[-1]
                    if sym_name in seen_blocks:
                        continue
                    asy_file = resolved.parent / f"{sym_name}.asy"
                    sub_asc = resolved.parent / f"{sym_name}.asc"
                    if asy_file.exists():
                        seen_blocks.add(sym_name)
                        if not sub_asc.exists():
                            port_mismatches.append({
                                "block": sym_name,
                                "missing_ports": ["<missing .asc file>"],
                            })
                            continue
                        asy_pins = _extract_asy_pin_names(asy_file)
                        asc_flags = _extract_asc_flags(sub_asc)
                        missing = [pn for pn in asy_pins if pn not in asc_flags]
                        if missing:
                            port_mismatches.append({
                                "block": sym_name,
                                "missing_ports": missing,
                            })
                        _walk(sub_asc, depth + 1)

        _walk(top_path, 1)

        min_score = min((s.get("quality_score", 0) for s in sheets), default=0)
        is_clean = (
            all(s.get("is_clean", False) for s in sheets)
            and len(port_mismatches) == 0
        )

        return {
            "status": "ok",
            "top_file": str(top_path),
            "sheets_count": len(sheets),
            "max_depth": max_depth,
            "is_clean": is_clean,
            "min_quality_score": min_score,
            "sheets": sheets,
            "port_mismatches": port_mismatches,
            "warnings": all_warnings,
        }


def format_lint_report(res: Dict[str, Any]) -> str:
    """Formats a CircuitLinter result dictionary into a human- and agent-readable summary string."""
    if res.get("status") == "error":
        return f"Error: {res.get('error')}"

    file_name = Path(res.get("file", "schematic.asc")).name
    score = res.get("quality_score", 0)
    clean = res.get("is_clean", False)
    unconn = res.get("unconnected_pins", [])
    colls = res.get("collisions", [])

    lines = [
        f"[CIRCUIT LINT REPORT: {file_name}]",
        f"Quality Score : {score}/100",
        f"Cleanliness   : {'PASSED (Clean, 0 Floating Pins)' if clean else 'FAILED (Design Rule Violations)'}",
        f"Components    : {res.get('components_count', 0)}",
        f"Wires         : {res.get('wires_count', 0)} segments",
        f"Total Pins    : {res.get('total_pins', 0)}",
    ]
    if unconn:
        lines.append("\nUnconnected / Floating Pins:")
        for u in unconn:
            lines.append(f"  - {u['component']} pin '{u['pin']}' at {u['location']}")
    if colls:
        lines.append("\nComponent Collisions (Overlaps):")
        for c in colls:
            lines.append(f"  - {c['component1']} overlaps {c['component2']}")
    warnings = res.get("warnings", [])
    if warnings:
        lines.append("\nWarnings:")
        for w in warnings:
            lines.append(f"  - {w}")

    return "\n".join(lines)

