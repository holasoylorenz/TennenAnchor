"""
Universal Modal Interruption & Dialog Resolver for Windows Desktop Automation.
Detects unexpected modal dialogs (Win32 #32770, small popups, and Windows 11 WinUI 3 / XAML dialogs),
extracts prompt text and button choices, and resolves them according to defined intent policies.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass, field
import logging
import re
from typing import Any, List, Optional, Tuple

import psutil
import win32con
import win32gui

from tennenanchor.actuation.controller import DesktopController
from tennenanchor.core.dpi import ensure_interactive_desktop

logger = logging.getLogger("desktop_harness.interruption")

user32 = ctypes.windll.user32


@dataclass
class DialogButton:
    """An interactive action button in a modal dialog."""
    hwnd: int
    text: str
    control_id: int
    is_default: bool = False
    center: Optional[Tuple[int, int]] = None


@dataclass
class DialogInfo:
    """Metadata describing an intercepted modal dialog."""
    hwnd: int
    title: str
    class_name: str
    pid: int
    prompt_text: str
    buttons: List[DialogButton] = field(default_factory=list)

    @property
    def button_texts(self) -> List[str]:
        return [b.text for b in self.buttons if b.text]


class UniversalDialogResolver:
    """
    Introspects and resolves unexpected modal dialogs across all desktop applications.
    Handles save prompts, session restore alerts, overwrite confirmations, and crash alerts
    across Win32 (#32770) and Windows 11 WinUI 3 / XAML dialogs.
    """

    # Button text matches for various intents across English & German OS environments
    DISCARD_KEYWORDS = [
        "don't save",
        "dont save",
        "nicht speichern",
        "discard",
        "verwerfen",
        "no",
        "nein",
        "abbrechen",
    ]
    CONFIRM_KEYWORDS = [
        "save",
        "speichern",
        "yes",
        "ja",
        "ok",
        "wiederherstellen",
        "confirm",
        "replace",
        "overwrite",
        "continue",
    ]
    CANCEL_KEYWORDS = ["cancel", "abbrechen", "close", "schließen", "schliessen"]

    # Negation tokens that disqualify a button from matching 'confirm' intent
    _NEGATION_TOKENS = {"don't", "dont", "not", "nicht", "never", "cancel", "abbrechen", "discard", "verwerfen", "no", "nein"}

    # Standard window-caption chrome buttons (must not cause MDI child panes to look like modal dialogs)
    _CHROME_BUTTON_NAMES = {
        "minimize", "maximize", "restore", "close",
        "minimieren", "maximieren", "wiederherstellen", "schließen", "schliessen",
        "system",
    }
    _STALE_LOG_TITLE_KEYWORDS = ("spice output log", "spice error log")

    def __init__(self, controller: Optional[DesktopController] = None):
        ensure_interactive_desktop()
        self.ctrl = controller or DesktopController()

    @staticmethod
    def _normalize_text(text: str) -> str:
        return (
            text.replace("&", "")
            .replace("\u2019", "'")
            .replace("\u2018", "'")
            .strip()
            .lower()
        )

    @classmethod
    def _button_matches_keyword(cls, btn_text: str, kw: str, intent_lower: str) -> bool:
        """
        Matches a button label against a keyword safely using exact match or whole-word boundaries,
        preventing false substring hits such as 'save' matching 'don't save' or 'no' matching 'ignore'.
        """
        norm = cls._normalize_text(btn_text)
        kw_norm = cls._normalize_text(kw)
        if not norm or not kw_norm:
            return False

        if intent_lower == "confirm":
            tokens = set(re.findall(r"[a-zA-ZäöüßÄÖÜ']+", norm))
            if tokens & cls._NEGATION_TOKENS:
                return False

        if norm == kw_norm:
            return True

        pattern = r"(?<!\w)" + re.escape(kw_norm) + r"(?!\w)"
        return bool(re.search(pattern, norm))

    def _detect_uia_content_dialog(self, fg_hwnd: int, title: str, class_name: str, pid: int) -> Optional[DialogInfo]:
        """
        Fallback detection for modern Windows 11 WinUI 3 / XAML ContentDialogs (e.g. Notepad save prompt)
        that render modal buttons inside the main application HWND rather than a #32770 Win32 child window.
        """
        com_inited = False
        try:
            hr = ctypes.windll.ole32.CoInitialize(None)
            com_inited = hr in (0, 1)
            import uiautomation as auto

            auto.SetGlobalSearchTimeout(0.4)
            root = auto.ControlFromHandle(fg_hwnd)
            if not root:
                return None

            dialog_candidates = []
            for ctrl, depth in auto.WalkControl(root, includeTop=False, maxDepth=7):
                c_type = getattr(ctrl, "ControlTypeName", "") or ""
                auto_id = (getattr(ctrl, "AutomationId", "") or "").lower()
                c_class = (getattr(ctrl, "ClassName", "") or "").lower()
                if (
                    c_type == "WindowControl"
                    or "dialog" in c_class
                    or "contentdialog" in auto_id
                    or "popup" in c_class
                ):
                    dialog_candidates.append(ctrl)

            for dialog_root in dialog_candidates:
                buttons: List[DialogButton] = []
                labels: List[str] = []
                for ctrl, depth in auto.WalkControl(dialog_root, includeTop=False, maxDepth=6):
                    c_type = getattr(ctrl, "ControlTypeName", "") or ""
                    name = (getattr(ctrl, "Name", "") or "").strip()
                    if not name:
                        continue
                    if c_type == "ButtonControl":
                        if self._normalize_text(name) in self._CHROME_BUTTON_NAMES:
                            continue
                        rect = ctrl.BoundingRectangle
                        if rect.width() > 4 and rect.height() > 4 and not ctrl.IsOffscreen:
                            center = (rect.left + rect.width() // 2, rect.top + rect.height() // 2)
                            auto_id = (getattr(ctrl, "AutomationId", "") or "").lower()
                            if auto_id in ("minimize", "maximize", "close", "minimizebutton", "maximizebutton", "closebutton"):
                                # Keep WinUI ContentDialog's CloseButton (e.g. "Abbrechen"/"Cancel"), skip titlebar Close
                                if self._normalize_text(name) in self._CHROME_BUTTON_NAMES:
                                    continue
                            is_def = "primary" in auto_id
                            buttons.append(
                                DialogButton(
                                    hwnd=0,
                                    text=name,
                                    control_id=len(buttons) + 1,
                                    is_default=is_def,
                                    center=center,
                                )
                            )
                    elif c_type == "TextControl" and len(name) > 1:
                        labels.append(name)

                if buttons:
                    return DialogInfo(
                        hwnd=fg_hwnd,
                        title=title,
                        class_name=f"{class_name}:UIA_Dialog",
                        pid=pid,
                        prompt_text=" ".join(labels).strip(),
                        buttons=buttons,
                    )

            return None
        except Exception as e:
            logger.debug("UIA modal dialog check skipped: %s", e)
            return None
        finally:
            if com_inited:
                try:
                    ctypes.windll.ole32.CoUninitialize()
                except Exception:
                    pass

    def dismiss_stale_log_windows(self, target_pid: int) -> int:
        """
        Closes leftover LTspice log windows (e.g. 'SPICE Output Log' or 'SPICE Error Log')
        belonging to `target_pid` so they cannot intercept focus on subsequent recipes.
        """
        if not target_pid or target_pid <= 0:
            return 0
        closed = 0
        try:
            WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

            def _enum_cb(hwnd: int, lparam: Any) -> bool:
                nonlocal closed
                try:
                    if not user32.IsWindowVisible(hwnd):
                        return True
                    win_pid = wintypes.DWORD()
                    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(win_pid))
                    if win_pid.value != target_pid:
                        return True
                    t_len = user32.GetWindowTextLengthW(hwnd)
                    if t_len <= 0:
                        return True
                    t_buf = ctypes.create_unicode_buffer(t_len + 1)
                    user32.GetWindowTextW(hwnd, t_buf, t_len + 1)
                    title_low = t_buf.value.strip().lower()
                    if any(kw in title_low for kw in self._STALE_LOG_TITLE_KEYWORDS):
                        logger.info("Closing stale log window '%s' (HWND: %d)", t_buf.value, hwnd)
                        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
                        closed += 1
                except Exception:
                    pass
                return True

            user32.EnumWindows(WNDENUMPROC(_enum_cb), 0)
        except Exception as e:
            logger.debug("Stale log window scan skipped: %s", e)
        return closed

    def detect_modal_dialog(self, target_pid: Optional[int] = None) -> Optional[DialogInfo]:
        """
        Inspects the active desktop to find if a modal dialog is currently active.
        Checks standard Win32 dialogs (#32770 / small popups) first, then falls back
        to UIA ContentDialog detection for modern Windows 11 apps (e.g. WinUI 3 Notepad).
        If target_pid is specified, only dialogs belonging to that process tree are considered.
        """
        ensure_interactive_desktop()
        fg_hwnd = user32.GetForegroundWindow()
        if not fg_hwnd or not user32.IsWindowVisible(fg_hwnd):
            return None

        # Check PID
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(fg_hwnd, ctypes.byref(pid))
        if target_pid and pid.value != target_pid:
            try:
                proc = psutil.Process(pid.value)
                parent_pids = [p.pid for p in proc.parents()]
                if target_pid not in parent_pids:
                    return None
            except (psutil.NoSuchProcess, psutil.AccessDenied):
                return None

        class_buf = ctypes.create_unicode_buffer(256)
        user32.GetClassNameW(fg_hwnd, class_buf, 256)
        class_name = class_buf.value

        title_len = user32.GetWindowTextLengthW(fg_hwnd)
        title_buf = ctypes.create_unicode_buffer(title_len + 1)
        user32.GetWindowTextW(fg_hwnd, title_buf, title_len + 1)
        title = title_buf.value

        # Standard dialog class or small popup style
        rect = wintypes.RECT()
        user32.GetWindowRect(fg_hwnd, ctypes.byref(rect))
        w = rect.right - rect.left
        h = rect.bottom - rect.top

        is_dialog_class = (class_name == "#32770")
        is_small_popup = (80 < w < 650 and 50 < h < 450)
        is_stale_log = any(kw in title.lower() for kw in self._STALE_LOG_TITLE_KEYWORDS)

        if not (is_dialog_class or is_small_popup or is_stale_log):
            return self._detect_uia_content_dialog(fg_hwnd, title, class_name, pid.value)

        # Enumerate Win32 child controls to extract labels and buttons
        buttons: List[DialogButton] = []
        labels: List[str] = []

        def enum_child_cb(child_hwnd: int, lparam: Any) -> bool:
            if not user32.IsWindowVisible(child_hwnd):
                return True

            c_class = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(child_hwnd, c_class, 128)
            c_type = c_class.value.lower()

            c_len = user32.GetWindowTextLengthW(child_hwnd)
            c_buf = ctypes.create_unicode_buffer(c_len + 1)
            user32.GetWindowTextW(child_hwnd, c_buf, c_len + 1)
            text = c_buf.value.replace("&", "").strip()

            ctrl_id = user32.GetDlgCtrlID(child_hwnd)

            if "button" in c_type:
                style = user32.GetWindowLongW(child_hwnd, win32con.GWL_STYLE)
                is_def = bool(style & 1)
                if text:
                    c_rect = wintypes.RECT()
                    center = None
                    if user32.GetWindowRect(child_hwnd, ctypes.byref(c_rect)):
                        center = (
                            (c_rect.left + c_rect.right) // 2,
                            (c_rect.top + c_rect.bottom) // 2,
                        )
                    buttons.append(
                        DialogButton(
                            hwnd=child_hwnd,
                            text=text,
                            control_id=ctrl_id,
                            is_default=is_def,
                            center=center,
                        )
                    )
            elif "static" in c_type or "edit" in c_type:
                if text and len(text) > 1:
                    labels.append(text)

            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        user32.EnumChildWindows(fg_hwnd, WNDENUMPROC(enum_child_cb), 0)

        if not buttons and not is_dialog_class:
            return self._detect_uia_content_dialog(fg_hwnd, title, class_name, pid.value)

        prompt_text = " ".join(labels).strip()

        return DialogInfo(
            hwnd=fg_hwnd,
            title=title,
            class_name=class_name,
            pid=pid.value,
            prompt_text=prompt_text,
            buttons=buttons,
        )

    def resolve_dialog(self, dialog: DialogInfo, intent: str = "discard") -> bool:
        """
        Resolves the given modal dialog according to the specified intent:
        - 'discard': chooses Discard / Don't Save / No
        - 'confirm': chooses Save / Yes / OK (never matches negated buttons like "Don't Save")
        - 'cancel': chooses Cancel / Abort
        - 'dismiss': sends Escape hotkey
        """
        intent_lower = intent.lower().strip()
        target_button: Optional[DialogButton] = None

        if intent_lower == "discard":
            keywords = self.DISCARD_KEYWORDS
        elif intent_lower == "confirm":
            keywords = self.CONFIRM_KEYWORDS
        elif intent_lower == "cancel":
            keywords = self.CANCEL_KEYWORDS
        else:
            keywords = []

        # Pass 1: Exact text match by keyword priority
        for kw in keywords:
            kw_norm = self._normalize_text(kw)
            for btn in dialog.buttons:
                if self._normalize_text(btn.text) == kw_norm:
                    target_button = btn
                    break
            if target_button:
                break

        # Pass 2: Whole-word / boundary match with negation guards
        if not target_button:
            for kw in keywords:
                for btn in dialog.buttons:
                    if self._button_matches_keyword(btn.text, kw, intent_lower):
                        target_button = btn
                        break
                if target_button:
                    break

        # Fallback if no matching button found
        if not target_button:
            if intent_lower in ("discard", "cancel", "dismiss"):
                logger.info("Dialog '%s': no explicit '%s' button found. Sending Escape.", dialog.title, intent)
                try:
                    win32gui.SetForegroundWindow(dialog.hwnd)
                except Exception:
                    pass
                self.ctrl.press_key("escape")
                return True
            elif intent_lower == "confirm":
                def_btn = next((b for b in dialog.buttons if b.is_default), None)
                if def_btn:
                    target_button = def_btn

        if target_button:
            logger.info(
                "Resolving dialog '%s' via button '%s' (HWND: %d, center: %s)",
                dialog.title,
                target_button.text,
                target_button.hwnd,
                target_button.center,
            )
            if target_button.hwnd and target_button.hwnd > 0:
                win32gui.SendMessage(target_button.hwnd, win32con.BM_CLICK, 0, 0)
                return True
            elif target_button.center:
                res = self.ctrl.click(target_button.center[0], target_button.center[1])
                return res.get("status") == "ok"

        return False
