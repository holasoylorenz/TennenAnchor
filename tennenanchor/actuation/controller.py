"""
Unified Actuation Controller for Windows Desktop Automation.
Provides safe, DPI-aware mouse and keyboard actions with window focus management,
clipboard-preserving text injection, and fail-safe recovery.
"""

from __future__ import annotations

import ctypes
import logging
import time
from typing import Any, Dict, List, Optional, Tuple

from tennenanchor.core.dpi import (
    get_screen_metrics,
    init_dpi_awareness,
    is_coordinate_within_screen,
    transform_to_screen_coords,
)
from tennenanchor.core.safety import validate_target_action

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
    def get_foreground_hwnd() -> int:
        """Returns the current Win32 foreground window handle (HWND), or 0 if unavailable."""
        try:
            return int(ctypes.windll.user32.GetForegroundWindow() or 0)
        except Exception:
            return 0

    @staticmethod
    def is_window_or_descendant(fg: int, target_hwnd: int) -> bool:
        """Returns True if fg is target_hwnd or an owned/child dialog or same process."""
        if not fg or not target_hwnd:
            return False
        if fg == target_hwnd:
            return True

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
        Attaches thread input queues, un-minimizes only if minimized (preserving maximized state),
        and asserts foreground focus.
        If allow_descendant is True, already focused modal dialogs belonging to hwnd are preserved.
        """
        try:
            import win32api
            import win32con
            import win32gui
            import win32process

            fg = win32gui.GetForegroundWindow()
            if fg == hwnd:
                return True
            if allow_descendant and self.is_window_or_descendant(fg, hwnd):
                return True

            cur_tid = win32api.GetCurrentThreadId()
            target_tid, _ = win32process.GetWindowThreadProcessId(hwnd)

            attached = False
            if cur_tid != target_tid and target_tid:
                try:
                    win32process.AttachThreadInput(cur_tid, target_tid, True)
                    attached = True
                except Exception:
                    attached = False

            try:
                # Simulate menu key press to unblock SetForegroundWindow
                win32api.keybd_event(win32con.VK_MENU, 0, 0, 0)
                win32api.keybd_event(win32con.VK_MENU, 0, win32con.KEYEVENTF_KEYUP, 0)
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                else:
                    win32gui.ShowWindow(hwnd, win32con.SW_SHOW)
                win32gui.SetForegroundWindow(hwnd)
                time.sleep(0.05)
                return True
            finally:
                if attached:
                    try:
                        win32process.AttachThreadInput(cur_tid, target_tid, False)
                    except Exception:
                        pass
        except Exception as e:
            logger.debug("force_focus_window failed for hwnd %s: %s", hwnd, e)
            return False

    def click(
        self,
        x: int,
        y: int,
        button: str = "left",
        target_hwnd: Optional[int] = None,
    ) -> Dict[str, Any]:
        """Performs mouse click at physical screen coordinate (x, y)."""
        import pyautogui

        if not is_coordinate_within_screen(x, y):
            return {
                "status": "error",
                "error": f"Coordinates ({x}, {y}) are outside physical desktop boundaries.",
            }

        if target_hwnd:
            self.force_focus_window(target_hwnd, allow_descendant=True)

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
        target_hwnd: Optional[int] = None,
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

        if target_hwnd:
            self.force_focus_window(target_hwnd, allow_descendant=True)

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
        """Drags mouse from start to end coordinates after validating desktop bounds."""
        import pyautogui

        if not is_coordinate_within_screen(start_x, start_y):
            return {
                "status": "error",
                "error": f"Start coordinates ({start_x}, {start_y}) are outside physical desktop boundaries.",
            }
        if not is_coordinate_within_screen(end_x, end_y):
            return {
                "status": "error",
                "error": f"End coordinates ({end_x}, {end_y}) are outside physical desktop boundaries.",
            }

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

    @staticmethod
    def _clipboard_paste(text: str) -> bool:
        """
        Pastes text via native Win32 clipboard (win32clipboard) while preserving
        and restoring any prior Unicode clipboard text. Avoids external pyperclip dependency
        and keyboard layout mangling (e.g., DEU/AZERTY keyboards).
        """
        import pyautogui
        import win32clipboard
        import win32con

        prev_text: Optional[str] = None
        had_text = False
        try:
            win32clipboard.OpenClipboard()
            try:
                if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                    prev_text = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                    had_text = True
                win32clipboard.EmptyClipboard()
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
            finally:
                win32clipboard.CloseClipboard()

            time.sleep(0.05)
            pyautogui.hotkey("ctrl", "v")
            time.sleep(0.12)
            return True
        except Exception as e:
            logger.debug("Native win32clipboard paste failed: %s", e)
            return False
        finally:
            if had_text and prev_text is not None:
                try:
                    time.sleep(0.12)
                    win32clipboard.OpenClipboard()
                    try:
                        win32clipboard.EmptyClipboard()
                        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, prev_text)
                    finally:
                        win32clipboard.CloseClipboard()
                except Exception:
                    pass

    def type_text(
        self,
        text: str,
        press_enter: bool = False,
        target_hwnd: Optional[int] = None,
        use_paste: bool = False,
    ) -> Dict[str, Any]:
        """
        Types or pastes text with optional enter key. Focuses target window if hwnd is provided.
        Automatically uses clipboard-preserving paste for paths, URLs, multiline strings,
        or non-ASCII/layout-sensitive symbols to prevent character drops and keyboard-layout mangling.
        """
        import pyautogui

        if target_hwnd:
            self.force_focus_window(target_hwnd, allow_descendant=True)

        is_path_like = (":\\" in text) or (":/" in text) or ("\\" in text) or ("/" in text and len(text) > 3)
        needs_layout_safe_paste = (
            use_paste
            or is_path_like
            or ("\n" in text)
            or ("\r" in text)
            or any(ord(ch) > 127 for ch in text)
            or any(ch in text for ch in ("@", "{", "}", "[", "]", "|", "~", "^", "`", ":", ";", "="))
        )

        if needs_layout_safe_paste:
            if self._clipboard_paste(text):
                if press_enter:
                    pyautogui.press("enter")
                return {
                    "status": "ok",
                    "action": "paste",
                    "length": len(text),
                    "pressed_enter": press_enter,
                }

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
        Enforces safety filters to prevent terminating the host terminal session.
        """
        import pyautogui

        safe, reason = validate_target_action(target_hwnd, "hotkey", keys)
        if not safe:
            return {"status": "error", "error": reason}

        if not isinstance(keys, (list, tuple)) or not keys or any(not isinstance(k, str) or not k.strip() for k in keys):
            return {"status": "error", "error": "'keys' must be a non-empty array of key strings (e.g. ['ctrl', 's'])."}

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

    def press_key(self, key: str, target_hwnd: Optional[int] = None) -> Dict[str, Any]:
        """Presses a single key (e.g. 'enter', 'esc', 'tab', 'backspace')."""
        import pyautogui

        if target_hwnd:
            self.force_focus_window(target_hwnd, allow_descendant=True)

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
        img_size: Optional[Tuple[int, int]] = None,
    ) -> Optional[Tuple[int, int]]:
        """
        Resolves physical screen (x, y) from either:
        1. element_id: looked up in cache (#ID from desktop_inspect)
        2. coordinates: {x, y} with optional is_normalized: True ([0, 1000] vision space)
           or is_image_pixels: True (downscaled Tier 2 image pixel space).

        Note: `reference_rect` uses `(left, top, width, height)` format, consistent with
        `EdgeUIAParser`, `ScreenshotEscalator`, and `transform_to_screen_coords`.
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
        if isinstance(coords, dict) and "x" in coords and "y" in coords:
            try:
                raw_x = float(coords["x"])
                raw_y = float(coords["y"])
            except (TypeError, ValueError):
                logger.warning("Invalid coordinate values: %r", coords)
                return None
            is_norm = bool(coords.get("is_normalized", False))
            is_img_px = bool(coords.get("is_image_pixels", False))

            if is_norm:
                rect = reference_rect
                if rect is None:
                    metrics = get_screen_metrics()
                    rect = (metrics["left"], metrics["top"], metrics["width"], metrics["height"])
                return transform_to_screen_coords(raw_x, raw_y, rect, is_normalized=True)

            if is_img_px and reference_rect is not None and img_size is not None:
                return transform_to_screen_coords(raw_x, raw_y, reference_rect, img_size=img_size, is_normalized=False)

            return (int(raw_x), int(raw_y))

        return None

    def execute_action(
        self,
        action: str,
        params: Dict[str, Any],
        target_hwnd: Optional[int] = None,
        cache: Optional[Dict[int, Dict[str, Any]]] = None,
        reference_rect: Optional[Tuple[int, int, int, int]] = None,
        img_size: Optional[Tuple[int, int]] = None,
    ) -> Dict[str, Any]:
        """
        Unified action dispatcher handling all desktop actuation requests.
        Maps action strings ('click', 'double_click', 'right_click', 'move', 'drag',
        'scroll', 'type', 'hotkey', 'press_key') directly to controller methods.
        """
        if not isinstance(action, str) or not action.strip():
            return {"status": "error", "error": "Invalid 'action': must be a non-empty string."}

        act = action.lower().strip()

        if act in ("click", "double_click", "right_click", "move", "smooth_click"):
            coords = self.resolve_coordinates(
                params,
                cache=cache,
                reference_rect=reference_rect,
                img_size=img_size,
            )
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

            smooth = bool(params.get("smooth", False)) or act == "smooth_click"
            try:
                duration = float(params.get("duration", 0.45))
                hover_ms = int(params.get("hover_ms", 80))
            except (TypeError, ValueError):
                return {"status": "error", "error": "Invalid 'duration' or 'hover_ms': must be numeric."}

            if act == "move":
                res = self.move_cursor(coords[0], coords[1])
            elif smooth:
                res = self.smooth_glide_and_click(
                    coords[0], coords[1], button=btn, duration=duration, hover_ms=hover_ms, target_hwnd=target_hwnd
                )
            else:
                res = self.click(coords[0], coords[1], button=btn, target_hwnd=target_hwnd)

            if res.get("status") != "ok":
                return {"status": "error", "error": res.get("error", "Click failed")}
            return {"status": "ok", "message": f"Success: {act} at ({coords[0]}, {coords[1]})", "coords": coords}

        elif act == "drag":
            coords_dict = params.get("coordinates")
            required_keys = ("start_x", "start_y", "end_x", "end_y")
            if not isinstance(coords_dict, dict) or not all(k in coords_dict for k in required_keys):
                return {
                    "status": "error",
                    "error": "Drag requires coordinates dict with 'start_x', 'start_y', 'end_x', and 'end_y'.",
                }
            try:
                sx = int(coords_dict["start_x"])
                sy = int(coords_dict["start_y"])
                ex = int(coords_dict["end_x"])
                ey = int(coords_dict["end_y"])
            except (TypeError, ValueError):
                return {"status": "error", "error": "Drag coordinates ('start_x', 'start_y', 'end_x', 'end_y') must be numeric."}
            return self.drag(sx, sy, ex, ey)

        elif act == "scroll":
            raw_dir = params.get("scroll_direction", "down")
            if not isinstance(raw_dir, str) or raw_dir.lower().strip() not in ("up", "down"):
                return {"status": "error", "error": "Invalid 'scroll_direction': must be 'up' or 'down'."}
            direction = raw_dir.lower().strip()
            try:
                clicks = int(params.get("scroll_clicks", 3))
            except (TypeError, ValueError):
                return {"status": "error", "error": "Invalid 'scroll_clicks': must be an integer."}
            return self.scroll(clicks=clicks, direction=direction)

        elif act in ("type", "type_text"):
            raw_text = params.get("text")
            if raw_text is None:
                text = ""
            elif not isinstance(raw_text, str):
                return {"status": "error", "error": "'text' must be a string."}
            else:
                text = raw_text
            press_enter = bool(params.get("press_enter", False))
            res = self.type_text(text, press_enter=press_enter, target_hwnd=target_hwnd)
            if res.get("status") != "ok":
                return {"status": "error", "error": res.get("error", "Type failed")}
            return {"status": "ok", "message": f"Success: Typed {len(text)} characters (Enter={press_enter})"}

        elif act == "hotkey":
            keys = params.get("keys")
            safe, reason = validate_target_action(target_hwnd, "hotkey", keys)
            if not safe:
                return {"status": "error", "error": reason}
            if not isinstance(keys, (list, tuple)) or not keys or any(not isinstance(k, str) or not k.strip() for k in keys):
                return {"status": "error", "error": "'keys' must be a non-empty array of key strings (e.g. ['ctrl', 's'])."}
            res = self.hotkey(list(keys), target_hwnd=target_hwnd)
            if res.get("status") != "ok":
                return {"status": "error", "error": res.get("error", "Hotkey failed")}
            return {"status": "ok", "message": f"Success: Pressed hotkey {list(keys)}"}

        elif act == "press_key":
            key = params.get("key") or params.get("target") or ""
            if not isinstance(key, str) or not key.strip():
                return {"status": "error", "error": "'key' must be a non-empty string for press_key action (e.g. 'enter')."}
            res = self.press_key(key, target_hwnd=target_hwnd)
            if res.get("status") != "ok":
                return {"status": "error", "error": res.get("error", "Key press failed")}
            return {"status": "ok", "message": f"Success: Pressed key '{key}'"}

        return {"status": "error", "error": f"Unknown action: '{action}'"}
