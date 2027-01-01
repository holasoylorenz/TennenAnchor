"""
Tier 2 Visual Escalation Engine for Windows Desktop Automation.
Captures active window or full screen via mss, clamps maximized window rects cleanly,
applies Lanczos downscaling (max 1280px) to constrain multimodal vision tokens (~600-800 tokens),
and outputs coordinate transformation metadata.
"""

from __future__ import annotations

import base64
import ctypes
import logging
from pathlib import Path
import time
from typing import Any, Dict, List, Optional, Union

from tennenanchor.core.dpi import (
    clamp_rect_to_screen,
    ensure_interactive_desktop,
    get_screen_metrics,
    init_dpi_awareness,
    is_desktop_locked,
)

from tennenanchor.paths import get_default_screenshots_dir

logger = logging.getLogger("desktop_harness.escalator")

OUTPUT_DIR = get_default_screenshots_dir()


class ScreenshotEscalator:
    """Captures and optimizes screenshots for Tier 2 multimodal AI vision."""

    def __init__(self, max_dimension: int = 1280, quality: int = 80, max_retained: int = 5):
        self.max_dimension = max_dimension
        self.quality = quality
        self.max_retained = max_retained
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
        init_dpi_awareness()

    @staticmethod
    def cleanup_old_screenshots(max_keep: int = 5) -> int:
        """Prunes older screenshots from output directory, keeping the newest max_keep files."""
        deleted = 0
        try:
            pngs = sorted(OUTPUT_DIR.glob("*.png"), key=lambda p: p.stat().st_mtime)
            to_delete = len(pngs) - max_keep
            if to_delete > 0:
                for old_file in pngs[:to_delete]:
                    try:
                        old_file.unlink()
                        deleted += 1
                    except OSError:
                        pass
        except Exception:
            pass
        return deleted

    def capture(self, target: str = "active_window", hwnd: Optional[int] = None) -> Dict[str, Any]:
        """
        Captures screenshot of either 'active_window' or 'full_screen'.
        Automatically resolves the foreground HWND when target='active_window' and hwnd is None.
        Returns:
            Dict containing:
                - status: 'ok' or 'error'
                - image_path: path to saved compressed image
                - base64_image: base64 encoded string
                - original_rect: (left, top, width, height) in physical screen coords
                - scaled_size: (width, height) of the downscaled image
                - normalized_supported: True (can use [0, 1000] coordinates)
        """
        if is_desktop_locked():
            return {
                "status": "error",
                "reason": "DESKTOP_LOCKED: Windows interactive desktop is locked (LogonUI.exe active).",
            }
        ensure_interactive_desktop()
        try:
            import mss
            from PIL import Image
        except ImportError as e:
            return {
                "status": "error",
                "reason": f"Missing screen capture dependencies (mss/PIL): {e}",
            }

        screen_metrics = get_screen_metrics()

        capture_bbox = None
        target_name = "Desktop"

        if target == "active_window":
            effective_hwnd = hwnd
            if not effective_hwnd:
                try:
                    effective_hwnd = int(ctypes.windll.user32.GetForegroundWindow() or 0) or None
                except Exception:
                    effective_hwnd = None

            if effective_hwnd:
                try:
                    import win32gui
                    if win32gui.IsWindow(effective_hwnd) and not win32gui.IsIconic(effective_hwnd):
                        rect = win32gui.GetWindowRect(effective_hwnd)
                        w = rect[2] - rect[0]
                        h = rect[3] - rect[1]
                        if w > 50 and h > 50:
                            clamped = clamp_rect_to_screen(rect[0], rect[1], w, h)
                            if clamped and clamped["width"] > 50 and clamped["height"] > 50:
                                capture_bbox = clamped
                                target_name = win32gui.GetWindowText(effective_hwnd) or "ActiveWindow"
                except Exception as e:
                    logger.warning("Could not get window rect for hwnd %s: %s", effective_hwnd, e)

        # Fallback to full virtual desktop
        if not capture_bbox:
            capture_bbox = {
                "left": screen_metrics["left"],
                "top": screen_metrics["top"],
                "width": screen_metrics["width"],
                "height": screen_metrics["height"],
            }

        timestamp = int(time.time() * 1000)
        filename = f"escalation_{timestamp}.png"
        filepath = OUTPUT_DIR / filename

        sct_cls = getattr(mss, "MSS", mss.mss)
        with sct_cls() as sct:
            sct_img = sct.grab(capture_bbox)
            img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")

        orig_w, orig_h = img.size

        # Downscale to max_dimension preserving aspect ratio
        scale_factor = 1.0
        if orig_w > self.max_dimension or orig_h > self.max_dimension:
            if orig_w >= orig_h:
                scale_factor = self.max_dimension / float(orig_w)
            else:
                scale_factor = self.max_dimension / float(orig_h)

            new_w = max(1, int(orig_w * scale_factor))
            new_h = max(1, int(orig_h * scale_factor))
            img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
        else:
            new_w, new_h = orig_w, orig_h

        # Save PNG with compression optimization
        img.save(filepath, format="PNG", optimize=True)

        # Automatically prune older screenshots to prevent disk accumulation
        self.cleanup_old_screenshots(self.max_retained)

        # Generate base64
        with open(filepath, "rb") as f:
            encoded_b64 = base64.b64encode(f.read()).decode("utf-8")

        return {
            "status": "ok",
            "image_path": str(filepath),
            "base64_image": encoded_b64,
            "target": target_name,
            "original_rect": (
                capture_bbox["left"],
                capture_bbox["top"],
                capture_bbox["width"],
                capture_bbox["height"],
            ),
            "scaled_size": (new_w, new_h),
            "scale_factor": scale_factor,
            "normalized_supported": True,
            "prompt_hint": (
                f"Screenshot saved to: {filepath.name}\n"
                f"Target: \"{target_name}\" ({orig_w}x{orig_h} downscaled to {new_w}x{new_h}).\n"
                f"Coordinates: Provide clicks as either normalized [0, 1000] coords or image pixels."
            ),
        }

    @staticmethod
    def format_content(res: Dict[str, Any]) -> Union[str, List[Dict[str, Any]]]:
        """Formats escalation result into standard MCP content blocks."""
        if res.get("status") != "ok":
            return f"[ESCALATION FAILED]: {res.get('reason')}"

        text_msg = (
            f"[TIER 2 VISUAL ESCALATION SUCCESS]\n"
            f"Saved: {res['image_path']}\n"
            f"Target: {res['target']} | Physical Rect: {res['original_rect']}\n"
            f"Scaled Size: {res['scaled_size']} (Tokens: ~700)\n"
            f"Instructions: Use desktop_act with coordinates (normalized [0, 1000] or pixels) to interact."
        )
        content: List[Dict[str, Any]] = [{"type": "text", "text": text_msg}]
        if res.get("base64_image"):
            content.append({
                "type": "image",
                "data": res["base64_image"],
                "mimeType": "image/png",
            })
        return content
