"""
Interactive Application Lifecycle Broker (ALM) for Windows Desktop Agents.
Handles fast executable resolution (PATH, Windows App Paths registry, bounded-depth scan),
minimized/visible window discovery via ctypes EnumWindows, and deterministic launching.
"""

from __future__ import annotations

import ctypes
import logging
import os
import shutil
import subprocess
import time
from ctypes import wintypes
from pathlib import Path
from typing import List, Optional, Set, Tuple

import psutil

from tennenanchor.actuation.controller import DesktopController
from tennenanchor.core.app_ast import AppProfile
from tennenanchor.core.dpi import ensure_interactive_desktop

logger = logging.getLogger("desktop_harness.lifecycle")

user32 = ctypes.WinDLL("user32", use_last_error=True)
WNDENUMPROC = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int

# Directories never containing primary GUI app installs (avoids scanning browser/pip/temp caches)
_SKIP_DIRS: Set[str] = {
    "temp",
    "tmp",
    "cache",
    "caches",
    "node_modules",
    ".git",
    "__pycache__",
    "user data",
    "packages",
    "crashdumps",
    "pip",
    "npm-cache",
    "nuget",
    "diagnostics",
    "logs",
    "microsoft",
    "windows",
}

_IGNORED_SHELL_PROCS: Set[str] = {
    "searchhost.exe",
    "shellexperiencehost.exe",
    "explorer.exe",
    "startmenuexperiencehost.exe",
}


class AppLifecycleBroker:
    """
    Manages GUI application lifecycle on Windows.
    Combines fast ctypes window discovery (including minimized windows),
    bounded-depth & registry executable lookup, and resilient launching.
    """

    def __init__(self, controller: Optional[DesktopController] = None):
        self.controller = controller or DesktopController()
        ensure_interactive_desktop()

    @staticmethod
    def _is_window_iconic(hwnd: int) -> bool:
        """Safely checks if HWND is minimized (handles mocked user32 in tests)."""
        try:
            res = user32.IsIconic(hwnd)
            return isinstance(res, int) and res != 0
        except Exception:
            return False

    def hwnd_matches_profile(self, hwnd: int, profile: AppProfile) -> bool:
        """Returns True if an existing, visible HWND belongs to the target AppProfile."""
        if not hwnd:
            return False
        try:
            if not user32.IsWindow(hwnd) or not user32.IsWindowVisible(hwnd):
                return False

            patterns = [p.lower().replace(".exe", "") for p in profile.executable_patterns]
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value > 0:
                try:
                    pname = psutil.Process(pid.value).name().lower()
                    if any(pat in pname for pat in patterns):
                        return True
                    if pname in _IGNORED_SHELL_PROCS:
                        return False
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            length = user32.GetWindowTextLengthW(hwnd)
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.lower()
                if profile.name.lower() in title or profile.app_id.lower() in title:
                    return True
        except Exception:
            pass
        return False

    def find_app_window(self, profile: AppProfile) -> Optional[int]:
        """
        Discovers the primary top-level window for an application profile
        using ctypes EnumWindows (including minimized windows so they are restored instead of duplicated).
        """
        ensure_interactive_desktop()
        patterns = [p.lower().replace(".exe", "") for p in profile.executable_patterns]
        app_name_lower = profile.name.lower()
        app_id_lower = profile.app_id.lower()

        user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
        user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
        user32.GetWindowTextLengthW.argtypes = [wintypes.HWND]
        user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
        user32.IsWindowVisible.argtypes = [wintypes.HWND]

        candidates_by_title: List[Tuple[int, int, str]] = []
        candidates_by_proc: List[Tuple[int, int, str]] = []

        def callback(hwnd: int, lparam: int) -> bool:
            if not user32.IsWindowVisible(hwnd):
                return True

            # Skip non-focusable UWP CoreWindow inner surfaces (the parent ApplicationFrameWindow is the focusable top-level frame)
            cls_buf = ctypes.create_unicode_buffer(128)
            user32.GetClassNameW(hwnd, cls_buf, 128)
            if cls_buf.value == "Windows.UI.Core.CoreWindow":
                return True

            rect = wintypes.RECT()
            user32.GetWindowRect(hwnd, ctypes.byref(rect))
            w = rect.right - rect.left
            h = rect.bottom - rect.top
            is_minimized = False
            if w <= 100 or h <= 100:
                # Minimized windows report (-32000, -32000) small rects; still allow them
                if self._is_window_iconic(hwnd):
                    is_minimized = True
                else:
                    return True

            # Check window title
            length = user32.GetWindowTextLengthW(hwnd)
            title = ""
            if length > 0:
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                title = buf.value.lower()

            # Prefer non-minimized larger windows over minimized ones
            area_score = 1 if is_minimized else max(1, w * h)

            # Check owning process name first
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            pname = ""
            if pid.value > 0:
                try:
                    pname = psutil.Process(pid.value).name().lower()
                    if any(pat in pname for pat in patterns):
                        candidates_by_proc.append((hwnd, area_score, title))
                        return True
                except (psutil.NoSuchProcess, psutil.AccessDenied):
                    pass

            # Exclude known Windows shell/search hosts from title matching
            if pname in _IGNORED_SHELL_PROCS:
                return True

            # Fallback: check window title
            if app_name_lower in title or app_id_lower in title:
                candidates_by_title.append((hwnd, area_score, title))

            return True

        user32.EnumWindows(WNDENUMPROC(callback), 0)
        if candidates_by_proc:
            # Sort by: title match priority first, then visible area descending
            candidates_by_proc.sort(
                key=lambda item: (
                    1 if (app_name_lower in item[2] or app_id_lower in item[2]) else 0,
                    item[1],
                ),
                reverse=True,
            )
            return candidates_by_proc[0][0]
        if candidates_by_title:
            candidates_by_title.sort(key=lambda item: item[1], reverse=True)
            return candidates_by_title[0][0]
        return None

    @staticmethod
    def _lookup_app_paths_registry(exe_name: str) -> Optional[Path]:
        """Checks Windows Registry App Paths (HKLM & HKCU) for registered executables."""
        try:
            import winreg
        except ImportError:
            return None

        subkey = rf"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}"
        for hive in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(hive, subkey) as key:
                    val, _ = winreg.QueryValueEx(key, None)
                    if val:
                        cleaned = os.path.expandvars(str(val).strip().strip('"'))
                        p = Path(cleaned)
                        if p.is_file():
                            return p.resolve()
            except OSError:
                continue
        return None

    @staticmethod
    def _bounded_find_file(root: Path, target_names_lower: Set[str], max_depth: int = 3) -> Optional[Path]:
        """
        Walks a directory up to max_depth levels looking for matching executable filenames,
        pruning large cache/temp directories so lookups always finish in milliseconds.
        """
        if not root.is_dir():
            return None

        stack: List[Tuple[Path, int]] = [(root, 0)]
        while stack:
            current_dir, depth = stack.pop()
            try:
                with os.scandir(current_dir) as it:
                    for entry in it:
                        name_lower = entry.name.lower()
                        if entry.is_file(follow_symlinks=False):
                            if name_lower in target_names_lower:
                                return Path(entry.path).resolve()
                        elif depth < max_depth and entry.is_dir(follow_symlinks=False):
                            if name_lower not in _SKIP_DIRS and not name_lower.startswith("."):
                                stack.append((Path(entry.path), depth + 1))
            except (PermissionError, OSError):
                continue
        return None

    def resolve_executable_path(self, profile: AppProfile) -> Optional[Path]:
        """
        Resolves local absolute path to application executable in <50ms via:
        1. System PATH (`shutil.which`)
        2. Windows Registry App Paths
        3. Bounded-depth (<=3) scan of standard install directories
        """
        if not profile.executable_patterns:
            return None

        # 1. Search PATH
        for pat in profile.executable_patterns:
            cmd = shutil.which(pat)
            if cmd:
                return Path(cmd).resolve()

        # 2. Check Windows Registry App Paths
        for pat in profile.executable_patterns:
            reg_path = self._lookup_app_paths_registry(pat)
            if reg_path:
                return reg_path

        # 3. Check standard install directories with bounded depth (never unbounded AppData glob)
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        program_files = os.environ.get("ProgramFiles", "")
        program_files_x86 = os.environ.get("ProgramFiles(x86)", "")

        target_names = {p.lower() for p in profile.executable_patterns}

        # Direct check in WindowsApps (MSIX aliases like wt.exe)
        if local_appdata:
            win_apps = Path(local_appdata) / "Microsoft" / "WindowsApps"
            for pat in profile.executable_patterns:
                cand = win_apps / pat
                if cand.is_file():
                    return cand.resolve()

        search_roots = []
        if local_appdata:
            search_roots.append((Path(local_appdata) / "Programs", 3))
        if program_files:
            search_roots.append((Path(program_files), 3))
        if program_files_x86:
            search_roots.append((Path(program_files_x86), 3))

        for root, depth in search_roots:
            found = self._bounded_find_file(root, target_names, max_depth=depth)
            if found:
                return found

        return None

    def _launch_via_executable(self, exe_path: Path) -> bool:
        """
        Spawns an executable directly onto the interactive user desktop (`winsta0\\default`)
        using Win32 CreateProcess so background/headless shells never trap GUI apps in a hidden desktop.
        """
        try:
            import win32api
            import win32con
            import win32process

            si = win32process.STARTUPINFO()
            si.lpDesktop = "winsta0\\default"
            si.dwFlags = win32con.STARTF_USESHOWWINDOW
            si.wShowWindow = win32con.SW_SHOWNORMAL

            h_proc, h_thread, pid, _ = win32process.CreateProcess(
                str(exe_path),
                None,
                None,
                None,
                False,
                win32con.CREATE_NEW_PROCESS_GROUP | win32con.DETACHED_PROCESS,
                None,
                str(exe_path.parent),
                si,
            )
            win32api.CloseHandle(h_thread)
            win32api.CloseHandle(h_proc)
            logger.info("Spawned executable on winsta0\\default: %s (PID: %d)", exe_path, pid)
            return True
        except Exception as e:
            logger.debug("Win32 CreateProcess failed for %s (%s); trying subprocess fallback...", exe_path, e)
            try:
                creationflags = (
                    getattr(subprocess, "DETACHED_PROCESS", 0)
                    | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
                )
                subprocess.Popen(
                    [str(exe_path)],
                    cwd=str(exe_path.parent),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                    stdin=subprocess.DEVNULL,
                    creationflags=creationflags,
                    close_fds=True,
                )
                logger.info("Spawned executable via subprocess: %s", exe_path)
                return True
            except Exception as sub_err:
                logger.warning("Direct launch failed for %s: %s", exe_path, sub_err)
                return False

    def _launch_via_searchbar(self, app_name: str) -> None:
        """Fallback launcher using interactive Windows Searchbar."""
        logger.info("Launching '%s' via interactive Windows Searchbar...", app_name)
        self.controller.press_key("win")
        time.sleep(0.5)
        self.controller.type_text(app_name)
        time.sleep(0.6)
        self.controller.press_key("enter")

    def ensure_running(self, profile: AppProfile, timeout_sec: float = 12.0) -> int:
        """
        Guarantees that an application is running in the user's interactive desktop.
        Returns the valid top-level window HWND.
        """
        # Step 1: Check if already open (including minimized)
        hwnd = self.find_app_window(profile)
        if hwnd:
            logger.info("Found existing instance for '%s' (HWND: %s)", profile.app_id, hwnd)
            self.controller.force_focus_window(hwnd)
            return hwnd

        logger.info("Application '%s' is not running. Resolving executable...", profile.app_id)
        t0 = time.perf_counter()

        # Step 2: Prefer deterministic direct executable launch; fallback to Windows Searchbar
        exe_path = self.resolve_executable_path(profile)
        direct_launched = bool(exe_path and self._launch_via_executable(exe_path))

        if direct_launched:
            direct_wait = min(5.0, timeout_sec * 0.6)
            while (time.perf_counter() - t0) < direct_wait:
                time.sleep(0.25)
                hwnd = self.find_app_window(profile)
                if hwnd:
                    logger.info(
                        "Application '%s' ready and visible (HWND: %s) after %.2fs",
                        profile.app_id,
                        hwnd,
                        time.perf_counter() - t0,
                    )
                    self.controller.force_focus_window(hwnd)
                    time.sleep(0.2)
                    return hwnd

        # Step 3: Fallback to interactive Windows Searchbar if direct launch didn't surface a window
        if not direct_launched or not hwnd:
            self._launch_via_searchbar(profile.name)
            while (time.perf_counter() - t0) < timeout_sec:
                time.sleep(0.35)
                hwnd = self.find_app_window(profile)
                if hwnd:
                    logger.info(
                        "Application '%s' ready and visible (HWND: %s) after %.2fs",
                        profile.app_id,
                        hwnd,
                        time.perf_counter() - t0,
                    )
                    self.controller.force_focus_window(hwnd)
                    time.sleep(0.2)
                    return hwnd

        raise TimeoutError(
            f"Application '{profile.app_id}' did not create a visible top-level window within {timeout_sec}s."
        )
