"""
Unified Actuation Controller for Windows Desktop Automation.
Provides safe, DPI-aware mouse and keyboard actions with window focus management and fail-safe recovery.
"""

import time
import logging
from typing import Dict, Any, List, Optional, Tuple

from core.dpi import init_dpi_awareness, transform_to_screen_coords, is_coordinate_within_screen
from core.safety import validate_target_action

logger = logging.getLogger("desktop_harness.controller")


class DesktopController:
    """Controls mouse cursor, clicks, text typing, and keypresses on Windows."""

    def __init__(self, pause_sec: float = 0.08):
        init_dpi_awareness()
        self.pause_sec = pause_sec
        try:
            import pyautogui
            pyautogui.FAILSAFE = True
            pyautogui.PAUSE = pause_sec
        except ImportError:
            pass

    @staticmethod
    def is_window_or_descendant(fg: int, target_hwnd: int) -> bool:
        """Returns True if fg is target_hwnd or an owned/child dialog or same process."""
        if not fg or not target_hwnd:
            return False
        if fg == target_hwnd:
            return True

        import ctypes
        from ctypes import wintypes
        user32 = ctypes.windll.user32

        # Check owner / parent chain
        curr = fg
        for _ in range(5):
            owner = user32.GetWindow(curr, 4)  # GW_OWNER
            parent = user32.GetParent(curr)
            if owner == target_hwnd or parent == target_hwnd:
                return True
            curr = owner or parent
            if not curr:
                break

        # Check process ID
        pid_fg = wintypes.DWORD()
        pid_target = wintypes.DWORD()
        user32.GetWindowThreadProcessId(fg, ctypes.byref(pid_fg))
        user32.GetWindowThreadProcessId(target_hwnd, ctypes.byref(pid_target))
        if pid_fg.value > 0 and pid_fg.value == pid_target.value:
            return True

        return False

    def force_focus_window(self, hwnd: int, allow_descendant: bool = False) -> bool:
        """
        Robust Win32 foreground attachment.
        Attaches thread input queues, un-minimizes window, and asserts focus.
        If allow_descendant is True, already focused modal dialogs belonging to hwnd are preserved.
        """
        try:
            import win32gui
            import win32process
            import win32api
            import win32con

            fg = win32gui.GetForegroundWindow()
            if fg == hwnd:
                return True
            if allow_descendant and self.is_window_or_descendant(fg, hwnd):
                return True

            cur_tid = win32api.GetCurrentThreadId()
            target_tid, _ = win32process.GetWindowThreadProcessId(hwnd)

            attached = False
            if cur_tid != target_tid:
                win32process.AttachThreadInput(cur_tid, target_tid, True)
                attached = True

            try:
                # Simulate menu key press to unblock SetForegroundWindow
                win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
                win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
                win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
                time.sleep(0.05)
                return True
            finally:
                if attached:
                    win32process.AttachThreadInput(cur_tid, target_tid, False)
        except Exception as e:
            logger.debug("force_focus_window failed for hwnd %s: %s", hwnd, e)
            return False

    def click(self, x: int, y: int, button: str = "left") -> Dict[str, Any]:
        """Performs mouse click at physical screen coordinate (x, y)."""
        import pyautogui

        if not is_coordinate_within_screen(x, y):
            return {
                "status": "error",
                "error": f"Coordinates ({x}, {y}) are outside physical desktop boundaries.",
            }

        try:
            if button == "double":
                pyautogui.doubleClick(x, y)
            elif button == "right":
                pyautogui.rightClick(x, y)
            elif button == "middle":
                pyautogui.middleClick(x, y)
            else:
                pyautogui.click(x, y)

            return {"status": "ok", "action": f"{button}_click", "at": (x, y)}
        except pyautogui.FailSafeException:
            return {
                "status": "aborted",
                "error": "SAFETY_ABORT: User moved cursor to screen corner to abort.",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def smooth_glide_and_click(
        self,
        x: int,
        y: int,
        button: str = "left",
        duration: float = 0.45,
        hover_ms: int = 80,
    ) -> Dict[str, Any]:
        """
        Visually natural mouse actuation: glides the cursor smoothly to (x, y) using an
        easeInOutQuad acceleration/deceleration curve, dwells for hover_ms, then clicks.
        """
        import pyautogui

        if not is_coordinate_within_screen(x, y):
            return {
                "status": "error",
                "error": f"Coordinates ({x}, {y}) are outside physical desktop boundaries.",
            }

        try:
            pyautogui.moveTo(x, y, duration=duration, tween=getattr(pyautogui, "easeInOutQuad", None))
            if hover_ms > 0:
                time.sleep(hover_ms / 1000.0)

            if button == "double":
                pyautogui.doubleClick(x, y)
            elif button == "right":
                pyautogui.rightClick(x, y)
            elif button == "middle":
                pyautogui.middleClick(x, y)
            else:
                pyautogui.click(x, y)

            return {"status": "ok", "action": f"smooth_{button}_click", "at": (x, y), "duration": duration}
        except pyautogui.FailSafeException:
            return {
                "status": "aborted",
                "error": "SAFETY_ABORT: User moved cursor to screen corner to abort.",
            }
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def move_cursor(self, x: int, y: int) -> Dict[str, Any]:
        """Moves cursor to coordinate (x, y)."""
        import pyautogui

        if not is_coordinate_within_screen(x, y):
            return {
                "status": "error",
                "error": f"Coordinates ({x}, {y}) are outside physical desktop boundaries.",
            }

        try:
            pyautogui.moveTo(x, y, duration=0.15)
            return {"status": "ok", "action": "mouse_move", "at": (x, y)}
        except pyautogui.FailSafeException:
            return {"status": "aborted", "error": "SAFETY_ABORT: Fail-safe triggered."}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def drag(self, start_x: int, start_y: int, end_x: int, end_y: int) -> Dict[str, Any]:
        """Drags mouse from start to end coordinates."""
        import pyautogui

        try:
            pyautogui.moveTo(start_x, start_y)
            pyautogui.dragTo(end_x, end_y, duration=0.4, button="left")
            return {
                "status": "ok",
                "action": "drag",
                "from": (start_x, start_y),
                "to": (end_x, end_y),
            }
        except pyautogui.FailSafeException:
            return {"status": "aborted", "error": "SAFETY_ABORT: Fail-safe triggered."}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def scroll(self, clicks: int = 3, direction: str = "down") -> Dict[str, Any]:
        """Scrolls mouse wheel up or down."""
        import pyautogui

        amount = -clicks if direction == "down" else clicks
        try:
            pyautogui.scroll(amount * 120)
            return {"status": "ok", "action": f"scroll_{direction}", "clicks": clicks}
        except pyautogui.FailSafeException:
            return {"status": "aborted", "error": "SAFETY_ABORT: Fail-safe triggered."}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def type_text(
        self,
        text: str,
        press_enter: bool = False,
        target_hwnd: Optional[int] = None,
        use_paste: bool = False,
    ) -> Dict[str, Any]:
        """
        Types or pastes text with optional enter key. Focuses target window if hwnd is provided.
        Uses clipboard paste if use_paste=True or if text contains file path characters,
        avoiding character drops or layout mangling (e.g. on German DEU keyboards).
        """
        import pyautogui

        if target_hwnd:
            self.force_focus_window(target_hwnd, allow_descendant=True)

        is_path_like = (":\\" in text) or (":/" in text) or ("\\" in text) or ("/" in text and len(text) > 3)
        if use_paste or is_path_like:
            try:
                import pyperclip
                pyperclip.copy(text)
                time.sleep(0.05)
                pyautogui.hotkey("ctrl", "v")
                time.sleep(0.05)
                if press_enter:
                    pyautogui.press("enter")
                return {
                    "status": "ok",
                    "action": "paste",
                    "length": len(text),
                    "pressed_enter": press_enter,
                }
            except Exception as e:
                logger.debug("Clipboard paste fallback to typewrite: %s", e)

        try:
            pyautogui.typewrite(text, interval=0.015)
            if press_enter:
                pyautogui.press("enter")
            return {
                "status": "ok",
                "action": "type",
                "length": len(text),
                "pressed_enter": press_enter,
            }
        except pyautogui.FailSafeException:
            return {"status": "aborted", "error": "SAFETY_ABORT: Fail-safe triggered."}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def hotkey(self, keys: List[str], target_hwnd: Optional[int] = None) -> Dict[str, Any]:
        """
        Presses a combination of keys (e.g. ['win', 'r'], ['ctrl', 'c'], ['alt', 'tab']).
        Enforces safety filters to prevent terminating the AGY CLI session.
        """
        import pyautogui

        safe, reason = validate_target_action(target_hwnd, "hotkey", keys)
        if not safe:
            return {"status": "error", "error": reason}

        if target_hwnd:
            self.force_focus_window(target_hwnd, allow_descendant=True)

        normalized = [k.strip().lower() for k in keys]
        try:
            pyautogui.hotkey(*normalized)
            time.sleep(0.1)
            return {"status": "ok", "action": "hotkey", "keys": normalized}
        except pyautogui.FailSafeException:
            return {"status": "aborted", "error": "SAFETY_ABORT: Fail-safe triggered."}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def press_key(self, key: str) -> Dict[str, Any]:
        """Presses a single key (e.g. 'enter', 'esc', 'tab', 'backspace')."""
        import pyautogui

        k = key.strip().lower()
        try:
            pyautogui.press(k)
            return {"status": "ok", "action": "press_key", "key": k}
        except pyautogui.FailSafeException:
            return {"status": "aborted", "error": "SAFETY_ABORT: Fail-safe triggered."}
        except Exception as e:
            return {"status": "error", "error": str(e)}

    def resolve_coordinates(
        self,
        params: Dict[str, Any],
        cache: Optional[Dict[int, Dict[str, Any]]] = None,
        reference_rect: Optional[Tuple[int, int, int, int]] = None,
    ) -> Optional[Tuple[int, int]]:
        """
        Resolves physical screen (x, y) from either:
        1. element_id: looked up in cache (#ID from desktop_inspect)
        2. coordinates: {x, y} with optional is_normalized: True ([0, 1000] vision space)
        """
        element_id = params.get("element_id")
        if element_id is not None:
            if cache and element_id in cache:
                cached_el = cache[element_id]
                if "center" in cached_el:
                    return cached_el["center"]
            logger.warning("element_id #%s not found in perception cache.", element_id)
            return None

        coords = params.get("coordinates")
        if coords and "x" in coords and "y" in coords:
            raw_x = float(coords["x"])
            raw_y = float(coords["y"])
            is_norm = coords.get("is_normalized", False)

            if is_norm:
                if reference_rect:
                    rx1, ry1, rx2, ry2 = reference_rect
                    w = rx2 - rx1
                    h = ry2 - ry1
                    px = int(rx1 + (raw_x / 1000.0) * w)
                    py = int(ry1 + (raw_y / 1000.0) * h)
                    return (px, py)
                return transform_to_screen_coords(raw_x, raw_y, is_normalized=True)

            return (int(raw_x), int(raw_y))

        return None

    def execute_action(
        self,
        action: str,
        params: Dict[str, Any],
        target_hwnd: Optional[int] = None,
        cache: Optional[Dict[int, Dict[str, Any]]] = None,
        reference_rect: Optional[Tuple[int, int, int, int]] = None,
    ) -> Dict[str, Any]:
        """
        Unified action dispatcher handling all desktop actuation requests.
        Maps action strings ('click', 'double_click', 'right_click', 'move', 'drag',
        'scroll', 'type', 'hotkey', 'press_key') directly to controller methods.
        """
        act = action.lower().strip()

        if act in ("click", "double_click", "right_click", "move", "smooth_click"):
            coords = self.resolve_coordinates(params, cache=cache, reference_rect=reference_rect)
            if not coords:
                return {
                    "status": "error",
                    "error": (
                        "Target coordinates could not be resolved. "
                        "Specify valid element_id or coordinates {'x': ..., 'y': ...}."
                    ),
                }

            btn = "left"
            if act == "double_click":
                btn = "double"
            elif act == "right_click":
                btn = "right"

            smooth = params.get("smooth", False) or act == "smooth_click"
            duration = float(params.get("duration", 0.45))
            hover_ms = int(params.get("hover_ms", 80))

            if act == "move":
                res = self.move_cursor(coords[0], coords[1])
            elif smooth:
                res = self.smooth_glide_and_click(
                    coords[0], coords[1], button=btn, duration=duration, hover_ms=hover_ms
                )
            else:
                res = self.click(coords[0], coords[1], button=btn)

            if res.get("status") != "ok":
                return {"status": "error", "error": res.get("error", "Click failed")}
            return {"status": "ok", "message": f"Success: {act} at ({coords[0]}, {coords[1]})", "coords": coords}

        elif act == "drag":
            coords_dict = params.get("coordinates", {})
            start_x = int(coords_dict.get("start_x", 0))
            start_y = int(coords_dict.get("start_y", 0))
            end_x = int(coords_dict.get("end_x", 0))
            end_y = int(coords_dict.get("end_y", 0))
            return self.drag(start_x, start_y, end_x, end_y)

        elif act == "scroll":
            direction = params.get("scroll_direction", "down")
            clicks = int(params.get("scroll_clicks", 3))
            return self.scroll(clicks=clicks, direction=direction)

        elif act in ("type", "type_text"):
            text = params.get("text", "")
            press_enter = bool(params.get("press_enter", False))
            res = self.type_text(text, press_enter=press_enter, target_hwnd=target_hwnd)
            if res.get("status") != "ok":
                return {"status": "error", "error": res.get("error", "Type failed")}
            return {"status": "ok", "message": f"Success: Typed {len(text)} characters (Enter={press_enter})"}

        elif act == "hotkey":
            keys = params.get("keys", [])
            if not keys:
                return {"status": "error", "error": "'keys' array required for hotkey action (e.g. ['ctrl', 's'])."}
            res = self.hotkey(keys, target_hwnd=target_hwnd)
            if res.get("status") != "ok":
                return {"status": "error", "error": res.get("error", "Hotkey failed")}
            return {"status": "ok", "message": f"Success: Pressed hotkey {keys}"}

        elif act == "press_key":
            key = params.get("key", "") or params.get("target", "")
            if not key:
                return {"status": "error", "error": "'key' required for press_key action (e.g. 'enter')."}
            res = self.press_key(key)
            if res.get("status") != "ok":
                return {"status": "error", "error": res.get("error", "Key press failed")}
            return {"status": "ok", "message": f"Success: Pressed key '{key}'"}

        return {"status": "error", "error": f"Unknown action: '{action}'"}

