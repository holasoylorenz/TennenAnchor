"""
Universal Modal Interruption & Dialog Resolver for Windows Desktop Automation.
Detects unexpected modal dialogs (Win32 #32770, popups, confirmation prompts),
extracts prompt text and button choices, and resolves them according to defined intent policies.
"""

from __future__ import annotations

import ctypes
import logging
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional
from ctypes import wintypes

import win32gui
import win32con
import psutil

from actuation.controller import DesktopController
from core.dpi import ensure_interactive_desktop

logger = logging.getLogger("desktop_harness.interruption")

user32 = ctypes.windll.user32


@dataclass
class DialogButton:
    """An interactive action button in a modal dialog."""
    hwnd: int
    text: str
    control_id: int
    is_default: bool = False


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
    Handles save prompts, session restore alerts, overwrite confirmations, and crash alerts.
    """

    # Button text matches for various intents across English & German OS environments
    DISCARD_KEYWORDS = ["don't save", "dont save", "no", "nicht speichern", "nein", "verwerfen", "discard", "abbrechen"]
    CONFIRM_KEYWORDS = ["save", "yes", "speichern", "ja", "ok", "wiederherstellen", "confirm", "replace", "overwrite", "continue"]
    CANCEL_KEYWORDS = ["cancel", "abbrechen", "close", "schließen"]

    def __init__(self, controller: Optional[DesktopController] = None):
        ensure_interactive_desktop()
        self.ctrl = controller or DesktopController()

    def detect_modal_dialog(self, target_pid: Optional[int] = None) -> Optional[DialogInfo]:
        """
        Inspects the active desktop to find if a modal dialog is currently active.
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
            # Check parent / root process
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

        # Check if window is a dialog: class #32770, or small modal popup (<650x450)
        is_dialog_class = (class_name == "#32770")
        is_small_popup = (w < 650 and h < 450 and w > 80 and h > 50)

        if not (is_dialog_class or is_small_popup):
            return None

        # Enumerate child controls to extract labels and buttons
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
                # Check style for default button (BS_DEFPUSHBUTTON = 1)
                style = user32.GetWindowLongW(child_hwnd, win32con.GWL_STYLE)
                is_def = bool(style & 1)
                if text:
                    buttons.append(DialogButton(hwnd=child_hwnd, text=text, control_id=ctrl_id, is_default=is_def))
            elif "static" in c_type or "edit" in c_type:
                if text and len(text) > 1:
                    labels.append(text)

            return True

        WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
        user32.EnumChildWindows(fg_hwnd, WNDENUMPROC(enum_child_cb), 0)

        # If it has 0 buttons and is not #32770, it's not an actionable modal dialog
        if not buttons and not is_dialog_class:
            return None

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
        - 'confirm': chooses Save / Yes / OK
        - 'cancel': chooses Cancel / Abort
        - 'dismiss': sends Escape hotkey
        """
        intent_lower = intent.lower()
        target_button: Optional[DialogButton] = None

        if intent_lower == "discard":
            keywords = self.DISCARD_KEYWORDS
        elif intent_lower == "confirm":
            keywords = self.CONFIRM_KEYWORDS
        elif intent_lower == "cancel":
            keywords = self.CANCEL_KEYWORDS
        else:
            keywords = []

        # Find matching button by keyword priority
        for kw in keywords:
            for btn in dialog.buttons:
                if kw in btn.text.lower():
                    target_button = btn
                    break
            if target_button:
                break

        # If no explicit keyword match found and intent is discard/cancel, fallback to escape
        if not target_button:
            if intent_lower in ("discard", "cancel", "dismiss"):
                logger.info("Dialog '%s': no explicit '%s' button found. Sending Escape.", dialog.title, intent)
                win32gui.SetForegroundWindow(dialog.hwnd)
                self.ctrl.press_key("escape")
                return True
            # Fallback to default button if confirm
            elif intent_lower == "confirm":
                def_btn = next((b for b in dialog.buttons if b.is_default), None)
                if def_btn:
                    target_button = def_btn

        if target_button:
            logger.info("Resolving dialog '%s' via button '%s' (HWND: %d)", dialog.title, target_button.text, target_button.hwnd)
            # Click button via BM_CLICK message or coordinate click
            win32gui.SendMessage(target_button.hwnd, win32con.BM_CLICK, 0, 0)
            return True

        return False
