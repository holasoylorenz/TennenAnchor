"""
Safety and system protection module for TennenAnchor Desktop Control Harness.
Prevents suicide clicks/closes on the host terminal/agent process tree,
catches fail-safe triggers, and detects UIPI elevation.
"""

from __future__ import annotations

import ctypes
import logging
import os
import re
from typing import Any, Dict, Optional, Set, Tuple

import psutil

logger = logging.getLogger("desktop_harness.safety")

# Cache protected PIDs (this process and its non-OS-shell ancestor chain)
_PROTECTED_PIDS: Set[int] = set()

# OS root / shell processes where ancestor traversal must stop so we never lock out Explorer
_SYSTEM_ROOT_PROCS = {
    "explorer.exe",
    "services.exe",
    "wininit.exe",
    "winlogon.exe",
    "svchost.exe",
    "csrss.exe",
    "smss.exe",
    "system",
    "system idle process",
    "lsass.exe",
}

_ALT_ALIASES = {"alt", "lalt", "ralt", "altleft", "altright", "menu"}
_CTRL_ALIASES = {"ctrl", "control", "lctrl", "rctrl", "ctrlleft", "ctrlright"}
_DEL_ALIASES = {"del", "delete"}


def _normalize_key_tokens(keys: Any) -> Set[str]:
    """Normalizes hotkey inputs (list/tuple or delimited string like 'alt+f4') into lowercase tokens."""
    if not keys:
        return set()
    tokens: Set[str] = set()
    if isinstance(keys, str):
        for part in re.split(r"[+,\s]+", keys.strip()):
            tok = part.strip().lower()
            if tok:
                tokens.add(tok)
        return tokens
    try:
        iterator = iter(keys)
    except TypeError:
        tok = str(keys).strip().lower()
        return {tok} if tok else set()
    for item in iterator:
        if isinstance(item, str) and "+" in item:
            for part in item.split("+"):
                tok = part.strip().lower()
                if tok:
                    tokens.add(tok)
        else:
            tok = str(item).strip().lower()
            if tok:
                tokens.add(tok)
    return tokens


def get_protected_pids() -> Set[int]:
    """
    Returns set of PIDs that must NEVER be closed or forcefully manipulated.
    Walks the full ancestor chain (e.g. Terminal -> CLI -> subshell -> python)
    stopping before OS shell roots like explorer.exe or services.exe.
    """
    global _PROTECTED_PIDS
    if not _PROTECTED_PIDS:
        try:
            current_pid = os.getpid()
            _PROTECTED_PIDS.add(current_pid)
            proc = psutil.Process(current_pid)
            for ancestor in proc.parents():
                try:
                    pname = ancestor.name().lower()
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    break
                if pname in _SYSTEM_ROOT_PROCS:
                    break
                _PROTECTED_PIDS.add(ancestor.pid)
        except Exception as e:
            logger.warning("Could not trace parent process tree: %s", e)
    return _PROTECTED_PIDS


def is_window_protected(hwnd: int) -> bool:
    """Checks if a given window handle belongs to the host terminal/agent or this harness."""
    if not hwnd:
        return False
    try:
        import win32process
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid in get_protected_pids():
            return True
    except Exception:
        pass
    return False


class ActionRiskLevel:
    READ = "READ"                          # Zero side-effects (inspect, query, screenshot)
    LOW_RISK_WRITE = "LOW_RISK_WRITE"      # Reversible input (type, click, scroll)
    HIGH_RISK_WRITE = "HIGH_RISK_WRITE"    # State-modifying / file-altering (hotkey, close, execute)
    CRITICAL_BLOCKED = "CRITICAL_BLOCKED"  # OS-level violation or agent suicide


def classify_action_risk(
    action_name: str,
    hwnd: Optional[int] = None,
    keys: Optional[list] = None,
) -> Dict[str, Any]:
    """
    Classifies the operational risk of a planned desktop action.
    Returns dict with risk level ('READ', 'LOW_RISK_WRITE', 'HIGH_RISK_WRITE', 'CRITICAL_BLOCKED')
    and validation status.
    """
    safe, reason = validate_target_action(hwnd, action_name, keys)
    if not safe:
        return {
            "risk": ActionRiskLevel.CRITICAL_BLOCKED,
            "allowed": False,
            "reason": reason,
        }

    act = action_name.lower().strip()
    if act in ("inspect", "screenshot", "query", "ast", "struggles", "read"):
        return {"risk": ActionRiskLevel.READ, "allowed": True, "reason": "Read-only inspection"}

    if act in ("move", "scroll", "click", "double_click", "right_click", "type", "press_key"):
        return {"risk": ActionRiskLevel.LOW_RISK_WRITE, "allowed": True, "reason": "Standard UI interaction"}

    if act in ("hotkey", "close", "drag", "recipe", "execute", "terminate"):
        return {"risk": ActionRiskLevel.HIGH_RISK_WRITE, "allowed": True, "reason": "State-modifying action"}

    return {"risk": ActionRiskLevel.LOW_RISK_WRITE, "allowed": True, "reason": "Unclassified action default"}


def _get_effective_hwnd(hwnd: Optional[int]) -> Optional[int]:
    """Resolves explicit HWND or falls back to the current foreground window."""
    if hwnd:
        return hwnd
    try:
        fg = ctypes.windll.user32.GetForegroundWindow()
        return int(fg) if fg else None
    except Exception:
        return None


def validate_target_action(hwnd: Optional[int], action_name: str, keys: Optional[list] = None) -> Tuple[bool, str]:
    """
    Validates if an action is safe to execute.
    Blocks closing the host terminal window (even when hwnd=None and foreground is protected)
    and blocks dangerous OS-level hotkeys.
    """
    act = (action_name or "").lower().strip()
    normalized_keys = _normalize_key_tokens(keys)

    # General dangerous hotkey filter (always blocked regardless of target window)
    if act == "hotkey" and normalized_keys:
        if (normalized_keys & _CTRL_ALIASES) and (normalized_keys & _ALT_ALIASES) and (normalized_keys & _DEL_ALIASES):
            return False, "SAFETY_BLOCKED: Ctrl+Alt+Del cannot be synthesized."

    # Check host terminal protection (explicit hwnd or active foreground window for destructive actions)
    is_destructive = act in ("close", "terminate") or (
        act == "hotkey" and bool(normalized_keys & _ALT_ALIASES) and ("f4" in normalized_keys)
    )
    if is_destructive:
        effective_hwnd = _get_effective_hwnd(hwnd)
        if effective_hwnd and is_window_protected(effective_hwnd):
            if act in ("close", "terminate"):
                return False, "SAFETY_BLOCKED: Cannot close the host terminal window."
            return False, "SAFETY_BLOCKED: Alt+F4 on the host terminal is forbidden."

    return True, ""


def is_process_elevated(pid: int) -> bool:
    """Checks if a target process is running as Administrator (UIPI warning)."""
    h_proc = None
    token = None
    try:
        import win32api
        import win32con
        import win32process
        import win32security

        h_proc = win32process.OpenProcess(win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        token = win32security.OpenProcessToken(h_proc, win32con.TOKEN_QUERY)
        elevation = win32security.GetTokenInformation(token, win32security.TokenElevation)
        return bool(elevation)
    except Exception:
        return False
    finally:
        try:
            import win32api
            if token:
                win32api.CloseHandle(token)
            if h_proc:
                win32api.CloseHandle(h_proc)
        except Exception:
            pass
