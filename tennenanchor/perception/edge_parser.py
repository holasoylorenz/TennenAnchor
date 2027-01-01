"""
Tier 1 Edge AI Screen Parser for Windows Desktop Automation.
Uses Windows UI Automation (uiautomation) to extract interactive controls in <35ms.
Features non-blocking threaded timeout protection (2.0s), proper COM lifecycle cleanup,
mode-aware depth/budget controls, unnamed-overlap deduplication, and true delta compression.
"""

from __future__ import annotations

import ctypes
import logging
import re
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

from tennenanchor.core.dpi import ensure_interactive_desktop, init_dpi_awareness

# Suppress noisy comtypes cache/import INFO logs that pollute CLI output
logging.getLogger("comtypes").setLevel(logging.WARNING)
logger = logging.getLogger("desktop_harness.edge_parser")

# Strip Windows Segoe MDL2 / Fluent Private-Use-Area icon glyphs (U+E000..U+F8FF)
_PUA_RE = re.compile(r"[\ue000-\uf8ff]+")

# Target control types that an agent can interact with
INTERACTIVE_CONTROL_TYPES = {
    "ButtonControl": "Btn",
    "EditControl": "Edit",
    "DocumentControl": "Edit",
    "MenuItemControl": "Menu",
    "CheckBoxControl": "Check",
    "RadioButtonControl": "Radio",
    "ComboBoxControl": "Combo",
    "TabItemControl": "Tab",
    "HyperlinkControl": "Link",
    "ListItemControl": "Item",
    "TreeItemControl": "Tree",
}

# Max elements to return in a standard summary to keep token count minimal
DEFAULT_MAX_ELEMENTS = 35
ALL_MODE_MAX_ELEMENTS = 80
DEFAULT_MAX_DEPTH = 8


class EdgeUIAParser:
    """
    Tier 1 Edge Parser: Walks the active foreground window using Windows UI Automation.
    Returns a compact list of interactable controls with their assigned IDs and coordinates.
    """

    def __init__(
        self,
        timeout_sec: float = 2.0,
        max_elements: int = DEFAULT_MAX_ELEMENTS,
        max_depth: int = DEFAULT_MAX_DEPTH,
    ):
        self.timeout_sec = timeout_sec
        self.max_elements = max_elements
        self.max_depth = max_depth
        self.last_cache: Dict[int, Dict[str, Any]] = {}
        self.last_window_info: Dict[str, Any] = {}
        self._prev_window_info: Dict[str, Any] = {}
        self._last_result_id: Optional[int] = None
        init_dpi_awareness()

    def parse_active_window(
        self,
        query: Optional[str] = None,
        mode: str = "summary",
        max_depth: Optional[int] = None,
    ) -> Dict[str, Any]:
        """
        Parses the active foreground window within a strict non-blocking timeout.
        Uses a daemon worker thread so a hung COM/UIA call neither blocks the caller
        nor stalls interpreter shutdown via ThreadPoolExecutor's atexit join.
        If the call times out or finds 0 interactive controls, returns an 'escalate' status.
        """
        mode_norm = (mode or "summary").lower().strip()
        effective_max_elements = ALL_MODE_MAX_ELEMENTS if mode_norm == "all" else self.max_elements
        effective_depth = max_depth if max_depth is not None else self.max_depth

        outcome: Dict[str, Any] = {}

        def _worker() -> None:
            try:
                outcome["result"] = self._crawl_foreground_window(query, effective_max_elements, effective_depth)
            except Exception as exc:
                outcome["error"] = exc

        worker = threading.Thread(target=_worker, name="tennenanchor-uia-crawl", daemon=True)
        worker.start()
        worker.join(timeout=self.timeout_sec)

        if worker.is_alive():
            logger.warning("UIA crawl timed out (> %ss); recommending escalation.", self.timeout_sec)
            return {
                "status": "escalate",
                "reason": f"UIA tree crawl timed out ({self.timeout_sec}s). Application may be unresponsive or rendered via non-UIA canvas.",
                "window": "Unknown (timeout)",
                "elements": [],
            }

        if "error" in outcome:
            err = outcome["error"]
            logger.warning("UIA crawl encountered error: %s", err)
            return {
                "status": "escalate",
                "reason": f"UIA error: {str(err)}",
                "window": "Error",
                "elements": [],
            }

        result = outcome.get("result") or {
            "status": "escalate",
            "reason": "UIA worker returned no result.",
            "window": "Unknown",
            "elements": [],
        }

        if result.get("status") == "ok":
            # Preserve prior full/summary element cache if a filtered query matched 0 controls
            if (not query) or result.get("elements"):
                self._prev_window_info = dict(self.last_window_info)
                self.last_cache = {el["id"]: el for el in result.get("elements", [])}
                self.last_window_info = {
                    "name": result.get("window"),
                    "hwnd": result.get("hwnd"),
                    "rect": result.get("rect"),
                    "element_count": len(result.get("elements", [])),
                }
                self._last_result_id = id(result)
        return result

    @staticmethod
    def _deduplicate_elements(elements: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
        """
        Removes redundant `<unnamed>` controls that overlap a named control of the same type
        at nearly identical coordinates (common in Win32/UWP titlebars), then re-indexes IDs sequentially.
        """
        named_centers: List[Tuple[str, int, int]] = [
            (el["type"], el["center"][0], el["center"][1])
            for el in elements
            if el.get("name") and el["name"] != "<unnamed>"
        ]
        cleaned: List[Dict[str, Any]] = []
        for el in elements:
            if el.get("name") == "<unnamed>":
                cx, cy = el["center"]
                overlaps_named = any(
                    t == el["type"] and abs(nx - cx) <= 12 and abs(ny - cy) <= 12
                    for t, nx, ny in named_centers
                )
                if overlaps_named:
                    continue
            cleaned.append(el)

        for idx, el in enumerate(cleaned, 1):
            el["id"] = idx
        return cleaned

    def _crawl_foreground_window(
        self,
        query: Optional[str] = None,
        max_elements: int = DEFAULT_MAX_ELEMENTS,
        max_depth: int = DEFAULT_MAX_DEPTH,
    ) -> Dict[str, Any]:
        """Internal synchronous crawl of the foreground window with proper COM cleanup."""
        ensure_interactive_desktop()
        com_inited = False
        try:
            hr = ctypes.windll.ole32.CoInitialize(None)
            com_inited = hr in (0, 1)  # S_OK or S_FALSE
        except Exception:
            pass

        try:
            try:
                import uiautomation as auto
            except ImportError:
                return {
                    "status": "escalate",
                    "reason": "uiautomation library is not installed.",
                    "elements": [],
                }

            auto.SetGlobalSearchTimeout(1.0)
            fg_window = auto.GetForegroundControl()
            if not fg_window:
                return {
                    "status": "escalate",
                    "reason": "No active foreground window detected.",
                    "elements": [],
                }

            win_rect = fg_window.BoundingRectangle
            win_info = {
                "name": fg_window.Name.strip() if fg_window.Name else "<Untitled Window>",
                "hwnd": fg_window.NativeWindowHandle,
                "rect": (win_rect.left, win_rect.top, win_rect.width(), win_rect.height()),
            }

            named_elements: List[Dict[str, Any]] = []
            unnamed_elements: List[Dict[str, Any]] = []
            query_lower = query.lower().strip() if query else None
            # Soft internal deadline so deep trees return collected elements instead of timing out
            soft_deadline = time.perf_counter() + max(0.3, self.timeout_sec * 0.8)
            # Collect slight headroom for unnamed-control deduplication while never letting unnamed icons starve named controls
            named_cap = max_elements
            unnamed_cap = max_elements + 6

            try:
                for curr_ctrl, depth in auto.WalkControl(fg_window, includeTop=False, maxDepth=max_depth):
                    if len(named_elements) >= named_cap or time.perf_counter() >= soft_deadline:
                        break
                    try:
                        c_type = curr_ctrl.ControlTypeName
                        if c_type not in INTERACTIVE_CONTROL_TYPES:
                            continue

                        rect = curr_ctrl.BoundingRectangle
                        if rect.width() <= 4 or rect.height() <= 4 or curr_ctrl.IsOffscreen:
                            continue
                        if not getattr(curr_ctrl, "IsEnabled", True):
                            continue

                        raw_name = curr_ctrl.Name.strip() if curr_ctrl.Name else ""
                        name = _PUA_RE.sub("", raw_name).strip()
                        if not name:
                            auto_id = (getattr(curr_ctrl, "AutomationId", "") or "").strip()
                            name = _PUA_RE.sub("", auto_id).strip()
                        short_type = INTERACTIVE_CONTROL_TYPES[c_type]

                        if query_lower:
                            matches_query = (
                                (query_lower in name.lower())
                                or (query_lower in c_type.lower())
                                or (query_lower in short_type.lower())
                            )
                            if not matches_query:
                                continue

                        center_x = rect.left + (rect.width() // 2)
                        center_y = rect.top + (rect.height() // 2)
                        if (
                            win_rect.width() > 0
                            and win_rect.height() > 0
                            and (
                                center_x < win_rect.left - 8
                                or center_x > win_rect.right + 8
                                or center_y < win_rect.top - 8
                                or center_y > win_rect.bottom + 8
                            )
                        ):
                            continue
                        entry = {
                            "id": 0,
                            "name": name or "<unnamed>",
                            "type": short_type,
                            "center": (center_x, center_y),
                            "rect": (rect.left, rect.top, rect.right, rect.bottom),
                            "focused": bool(curr_ctrl.HasKeyboardFocus),
                        }
                        if name:
                            named_elements.append(entry)
                        elif len(unnamed_elements) < unnamed_cap:
                            unnamed_elements.append(entry)
                    except Exception:
                        pass
            except Exception as e:
                logger.debug("WalkControl traversal exception: %s", e)

            elements = self._deduplicate_elements(named_elements + unnamed_elements)[:max_elements]

            if not elements and not query:
                return {
                    "status": "escalate",
                    "reason": "Zero interactive UIA controls found in foreground window (likely custom canvas/DirectX/web-app).",
                    "window": win_info["name"],
                    "hwnd": win_info["hwnd"],
                    "rect": win_info["rect"],
                    "elements": [],
                }

            return {
                "status": "ok",
                "window": win_info["name"],
                "hwnd": win_info["hwnd"],
                "rect": win_info["rect"],
                "elements": elements,
            }
        finally:
            if com_inited:
                try:
                    ctypes.windll.ole32.CoUninitialize()
                except Exception:
                    pass

    def format_compact_text(self, result: Dict[str, Any], delta_only: bool = False) -> str:
        """
        Converts parsed elements into an ultra-compact string (~30-100 tokens)
        designed to never bloat agent conversation context.
        If delta_only=True and the active window (HWND + title) has not changed since the prior turn,
        emits a compact delta summary (~15 tokens).
        """
        if result.get("status") == "escalate":
            return (
                f"[PERCEPTION: ESCALATE TO VISION]\n"
                f"Window: \"{result.get('window', 'Unknown')}\"\n"
                f"Reason: {result.get('reason', 'Edge parsing unavailable')}\n"
                f"Recommendation: Call desktop_escalate() to capture and visually inspect the screen."
            )

        win_name = result.get("window", "Unknown")
        rect = result.get("rect", (0, 0, 0, 0))
        elements = result.get("elements", [])

        # Choose accurate prior-turn baseline:
        # - If `result` came directly from parse_active_window(), compare against `_prev_window_info`
        # - If `result` was constructed externally (e.g. unit test), compare against `last_window_info`
        baseline = self._prev_window_info if (self._last_result_id == id(result)) else self.last_window_info

        # Smart Delta Compression: only emit unchanged summary when BOTH HWND and window title match
        if (
            delta_only
            and baseline.get("hwnd")
            and baseline.get("hwnd") == result.get("hwnd")
            and baseline.get("name") == win_name
        ):
            focused = [el for el in elements if el.get("focused")]
            foc_str = f"Focused: #{focused[0]['id']} [{focused[0]['type']} '{focused[0]['name']}']" if focused else "Focused: None"
            return f"[ACTIVE: \"{win_name}\" | Delta: Unchanged | {foc_str} | Active Controls: {len(elements)}]"

        lines = [f"[ACTIVE: \"{win_name}\" | Rect: {rect[0]},{rect[1]} {rect[2]}x{rect[3]}]"]
        if not elements:
            lines.append("  (No matching controls found)")
        else:
            for el in elements:
                focused_tag = " [FOCUSED]" if el.get("focused") else ""
                lines.append(
                    f"#{el['id']} [{el['type']} \"{el['name']}\"] @({el['center'][0]},{el['center'][1]}){focused_tag}"
                )

        return "\n".join(lines)
