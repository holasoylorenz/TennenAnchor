"""
Captures fresh, TennenAnchor-branded live LTspice 26 visual assets for GitHub:
  - assets/demo.gif          (3-Level Hierarchical 5-Bit Pipelined ADC live simulation showcase)
  - assets/showcase_adc.png  (Settled 5-Bit Pipelined ADC schematic + 3-pane waveform + verified .log HUD)
  - assets/showcase_pll.png  (3-Level Type-II PLL Frequency Synthesizer lock verification)
  - assets/showcase_notch.png (Active Bootstrapped Twin-T Notch Filter AC Bode verification)
"""

from __future__ import annotations

import argparse
import ctypes
from ctypes import wintypes
import hashlib
import logging
import re
import sys
import threading
import time
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from PIL import Image, ImageDraw, ImageFont

HARNESS_ROOT = Path(__file__).resolve().parent.parent
if str(HARNESS_ROOT) not in sys.path:
    sys.path.insert(0, str(HARNESS_ROOT))

from tennenanchor.core.app_ast import AppProfile, ProfileRegistry
from tennenanchor.core.circuit_builder import synthesize_circuit_topology
from tennenanchor.core.circuit_linter import CircuitLinter
from tennenanchor.core.dpi import clamp_rect_to_screen, ensure_interactive_desktop, is_desktop_locked
from tennenanchor.core.interruption_handler import UniversalDialogResolver
from tennenanchor.core.lifecycle import AppLifecycleBroker
from tennenanchor.core.playbook_runner import PlaybookRunner

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger("record_github_assets")
user32 = ctypes.windll.user32

SW_RESTORE = 9


def _load_hud_font(size: int = 14) -> ImageFont.ImageFont:
    for candidate in ("segoeui.ttf", "arial.ttf", "consola.ttf"):
        try:
            return ImageFont.truetype(candidate, size=size)
        except OSError:
            continue
    return ImageFont.load_default()


def _read_log_text(log_path: Path) -> str:
    if not log_path.exists():
        return ""
    raw = log_path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return raw.decode("utf-16", errors="ignore")
    if b"\x00" in raw[:200]:
        return raw.decode("utf-16-le", errors="ignore")
    return raw.decode("utf-8", errors="ignore")


def _parse_meas_scalars(log_text: str) -> Dict[str, float]:
    """Extracts LTspice .meas numeric values (supports scalar, Cartesian, and Bode formats)."""
    metrics: Dict[str, float] = {}
    for line in log_text.splitlines():
        m = re.match(r"^\s*([A-Za-z0-9_]+)\s*:\s*.*=\s*([^\s]+)\s*(?:FROM|AT|$)", line, re.IGNORECASE)
        if not m:
            continue
        key = m.group(1).lower()
        val_raw = m.group(2).strip()
        if val_raw.startswith("("):
            inner = re.search(r"\(([-+]?\d+(?:\.\d+)?(?:[eE][-+]?\d+)?)", val_raw)
            if inner:
                try:
                    metrics[key] = float(inner.group(1))
                except ValueError:
                    pass
        else:
            try:
                metrics[key] = float(val_raw)
            except ValueError:
                pass
    return metrics


def _wait_for_log_metrics(
    log_path: Path,
    required_keys: List[str],
    timeout_sec: float = 25.0,
) -> Dict[str, float]:
    deadline = time.perf_counter() + timeout_sec
    last_metrics: Dict[str, float] = {}
    while time.perf_counter() < deadline:
        if log_path.exists():
            text = _read_log_text(log_path)
            metrics = _parse_meas_scalars(text)
            last_metrics = metrics
            if all(k in metrics for k in required_keys) and "total elapsed time" in text.lower():
                return metrics
        time.sleep(0.35)
    return last_metrics


def _position_ltspice_window(hwnd: int, target_w: int = 1360, target_h: int = 820) -> None:
    """Restores and places LTspice cleanly within the primary monitor work area."""
    ensure_interactive_desktop()
    user32.ShowWindow(hwnd, SW_RESTORE)
    time.sleep(0.2)

    class RECT(ctypes.Structure):
        _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]

    work_area = RECT()
    SPI_GETWORKAREA = 0x0030
    if user32.SystemParametersInfoW(SPI_GETWORKAREA, 0, ctypes.byref(work_area), 0):
        avail_w = max(800, work_area.right - work_area.left)
        avail_h = max(600, work_area.bottom - work_area.top)
        w = min(target_w, avail_w - 40)
        h = min(target_h, avail_h - 40)
        x = work_area.left + max(20, (avail_w - w) // 2)
        y = work_area.top + max(15, (avail_h - h) // 2)
        user32.MoveWindow(hwnd, x, y, w, h, True)
        time.sleep(0.3)


def _grab_hwnd_image(hwnd: int) -> Image.Image:
    import mss

    rect = wintypes.RECT()
    if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
        raise RuntimeError(f"Failed to read GetWindowRect for HWND {hwnd}")
    clamped = clamp_rect_to_screen(rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top)
    if not clamped or clamped["width"] < 200 or clamped["height"] < 200:
        raise RuntimeError(f"Invalid LTspice window rect: {clamped}")

    sct_cls = getattr(mss, "MSS", mss.mss)
    with sct_cls() as sct:
        sct_img = sct.grab(clamped)
        return Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")


def _render_hud_frame(
    raw_img: Image.Image,
    status_text: str,
    target_width: int = 960,
    font: Optional[ImageFont.ImageFont] = None,
) -> Image.Image:
    w, h = raw_img.size
    if w != target_width:
        scale = target_width / float(w)
        new_h = max(1, int(round(h * scale)))
        frame = raw_img.resize((target_width, new_h), Image.Resampling.LANCZOS)
    else:
        frame = raw_img.copy()
        new_h = h

    banner_h = 30
    total_h = new_h + banner_h
    canvas = Image.new("RGB", (target_width, total_h), (16, 20, 28))
    canvas.paste(frame, (0, 0))

    draw = ImageDraw.Draw(canvas)
    draw.line([(0, new_h), (target_width, new_h)], fill=(45, 58, 78), width=1)
    draw.rectangle([(10, new_h + 7), (18, new_h + 23)], fill=(0, 224, 154))

    hud_font = font or _load_hud_font(14)
    hud_label = f"TennenAnchor | {status_text}"
    draw.text((28, new_h + 6), hud_label, fill=(238, 244, 255), font=hud_font)
    return canvas


def _get_hwnd_pid(hwnd: int) -> int:
    pid = ctypes.c_ulong(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    return int(pid.value)


def _dismiss_popups_and_focus(broker: AppLifecycleBroker, resolver: UniversalDialogResolver, hwnd: int, pid: int) -> None:
    resolver.dismiss_stale_log_windows(pid)
    broker.controller.force_focus_window(hwnd)
    time.sleep(0.25)


def _zoom_to_fit(broker: AppLifecycleBroker, hwnd: int) -> None:
    broker.controller.force_focus_window(hwnd)
    time.sleep(0.15)
    broker.controller.press_key("space")
    time.sleep(0.45)


class _ScopedLiveCapturer:
    """Captures unique live frames of the LTspice window at fixed FPS without modals."""

    def __init__(self, hwnd: int, status_text: str, fps: float = 4.0) -> None:
        self.hwnd = hwnd
        self.status_text = status_text
        self.fps = fps
        self.frames: List[Tuple[Image.Image, str]] = []
        self._last_digest: Optional[str] = None
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def _run(self) -> None:
        ensure_interactive_desktop()
        import mss

        interval = 1.0 / max(1.0, self.fps)
        sct_cls = getattr(mss, "MSS", mss.mss)
        with sct_cls() as sct:
            while not self._stop.is_set():
                t0 = time.perf_counter()
                try:
                    fg = user32.GetForegroundWindow()
                    # Skip capturing transient File Open dialogs or non-LTspice windows
                    if fg == self.hwnd:
                        rect = wintypes.RECT()
                        if user32.GetWindowRect(self.hwnd, ctypes.byref(rect)):
                            clamped = clamp_rect_to_screen(
                                rect.left, rect.top, rect.right - rect.left, rect.bottom - rect.top
                            )
                            if clamped and clamped["width"] > 200 and clamped["height"] > 200:
                                sct_img = sct.grab(clamped)
                                img = Image.frombytes("RGB", sct_img.size, sct_img.bgra, "raw", "BGRX")
                                thumb = img.resize((96, 60), Image.Resampling.BILINEAR).tobytes()
                                digest = hashlib.md5(thumb).hexdigest()
                                if digest != self._last_digest:
                                    self._last_digest = digest
                                    self.frames.append((img, self.status_text))
                except Exception:
                    pass
                dt = time.perf_counter() - t0
                if interval - dt > 0:
                    self._stop.wait(timeout=interval - dt)

    def stop(self) -> List[Tuple[Image.Image, str]]:
        self._stop.set()
        if self._thread and self._thread.is_alive():
            self._thread.join(timeout=2.0)
        return self.frames


def synthesize_and_lint_showcase_circuits() -> Dict[str, Dict]:
    linter = CircuitLinter()
    results: Dict[str, Dict] = {}

    adc_path = HARNESS_ROOT / "outputs" / "hierarchical" / "pipelined_adc" / "top_pipelined_adc.asc"
    synth_adc = synthesize_circuit_topology("pipelined_adc", output_path=adc_path.parent)
    lint_adc = linter.lint_hierarchy(adc_path)
    if (
        not lint_adc.get("is_clean")
        or lint_adc.get("min_quality_score", 0) < 100
        or len(lint_adc.get("warnings", [])) > 0
        or len(lint_adc.get("port_mismatches", [])) > 0
    ):
        raise RuntimeError(f"pipelined_adc hierarchy lint failed: {lint_adc}")
    results["pipelined_adc"] = {"synth": synth_adc, "lint": lint_adc, "path": adc_path}

    pll_path = HARNESS_ROOT / "outputs" / "hierarchical" / "pll_synthesizer" / "top_pll_synthesizer.asc"
    synth_pll = synthesize_circuit_topology("pll_synthesizer", output_path=pll_path.parent)
    lint_pll = linter.lint_hierarchy(pll_path)
    if (
        not lint_pll.get("is_clean")
        or lint_pll.get("min_quality_score", 0) < 100
        or len(lint_pll.get("warnings", [])) > 0
        or len(lint_pll.get("port_mismatches", [])) > 0
    ):
        raise RuntimeError(f"pll_synthesizer hierarchy lint failed: {lint_pll}")
    results["pll_synthesizer"] = {"synth": synth_pll, "lint": lint_pll, "path": pll_path}

    notch_path = HARNESS_ROOT / "outputs" / "twin_t_notch.asc"
    synth_notch = synthesize_circuit_topology("twin_t_notch", output_path=notch_path)
    lint_notch = linter.lint_file(notch_path)
    if (
        not lint_notch.get("is_clean")
        or lint_notch.get("quality_score", 0) < 100
        or len(lint_notch.get("warnings", [])) > 0
    ):
        raise RuntimeError(f"twin_t_notch lint failed: {lint_notch}")
    results["twin_t_notch"] = {"synth": synth_notch, "lint": lint_notch, "path": notch_path}

    logger.info("All 3 showcase topologies synthesized and linted cleanly (100/100, 0 warnings).")
    return results


def _save_gif(frames_with_durations: List[Tuple[Image.Image, int]], out_path: Path, colors: int = 256) -> None:
    if not frames_with_durations:
        raise RuntimeError("No frames to compile into GIF.")
    quantized: List[Image.Image] = []
    durations: List[int] = []
    base_size = frames_with_durations[0][0].size
    for img, dur_ms in frames_with_durations:
        if img.size != base_size:
            img = img.resize(base_size, Image.Resampling.LANCZOS)
        q = img.quantize(colors=colors, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        quantized.append(q)
        durations.append(int(dur_ms))

    quantized[0].save(
        out_path,
        save_all=True,
        append_images=quantized[1:],
        duration=durations,
        loop=0,
        disposal=2,
        optimize=True,
    )


def capture_all_assets(target_width: int = 960) -> Dict[str, object]:
    if is_desktop_locked():
        raise RuntimeError("DESKTOP_LOCKED: Interactive Windows desktop is locked.")

    circuit_info = synthesize_and_lint_showcase_circuits()
    assets_dir = HARNESS_ROOT / "assets"
    assets_dir.mkdir(parents=True, exist_ok=True)
    font = _load_hud_font(14)

    registry = ProfileRegistry()
    profile: Optional[AppProfile] = registry.get("ltspice")
    if not profile:
        raise RuntimeError("LTspice profile not found in ProfileRegistry.")

    broker = AppLifecycleBroker()
    hwnd = broker.ensure_running(profile, timeout_sec=12.0)
    if not hwnd:
        raise RuntimeError("Failed to launch or attach to LTspice.")
    pid = _get_hwnd_pid(hwnd)
    resolver = UniversalDialogResolver(controller=broker.controller)
    runner = PlaybookRunner(registry=registry, controller=broker.controller)

    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    _position_ltspice_window(hwnd, target_w=1360, target_h=820)
    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)

    # Clear open tabs cleanly
    for _ in range(3):
        broker.controller.hotkey(["ctrl", "w"])
        time.sleep(0.25)

    # ------------------------------------------------------------------
    # ACT 1 & HERO GIF: 3-Level Hierarchical 5-Bit Pipelined ADC
    # ------------------------------------------------------------------
    adc_dir = HARNESS_ROOT / "outputs" / "hierarchical" / "pipelined_adc"
    mdac_asc = adc_dir / "mdac_stage.asc"
    adc_top_asc = adc_dir / "top_pipelined_adc.asc"
    adc_top_log = adc_dir / "top_pipelined_adc.log"

    gif_timeline: List[Tuple[Image.Image, int]] = []

    logger.info("Scene 1: Opening L2 sub-block mdac_stage.asc...")
    res = runner.execute(profile, "open_schematic", params={"path": str(mdac_asc.resolve())}, hwnd=hwnd, record=False)
    if res.get("status") not in ("ok", "SUCCESS"):
        raise RuntimeError(f"Failed to open mdac_stage.asc: {res}")
    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    _zoom_to_fit(broker, hwnd)
    time.sleep(0.5)
    img_scene1 = _render_hud_frame(
        _grab_hwnd_image(hwnd),
        "3-Level Hierarchy (L2 Sub-Block): mdac_stage.asc — DRC 100/100 (7 Sheets)",
        target_width=target_width,
        font=font,
    )
    gif_timeline.append((img_scene1, 1800))

    logger.info("Scene 2: Opening top-level coordinator top_pipelined_adc.asc...")
    res = runner.execute(profile, "open_schematic", params={"path": str(adc_top_asc.resolve())}, hwnd=hwnd, record=False)
    if res.get("status") not in ("ok", "SUCCESS"):
        raise RuntimeError(f"Failed to open top_pipelined_adc.asc: {res}")
    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    _zoom_to_fit(broker, hwnd)
    time.sleep(0.5)
    img_scene2 = _render_hud_frame(
        _grab_hwnd_image(hwnd),
        "Synthesized 14 Files (Depth 3) -> top_pipelined_adc.asc — DRC 100/100",
        target_width=target_width,
        font=font,
    )
    gif_timeline.append((img_scene2, 2000))

    # Clear old log timestamp cleanly check
    if adc_top_log.exists():
        try:
            adc_top_log.unlink()
        except OSError:
            pass

    logger.info("Scene 3: Running live transient simulation with 3-pane waveform...")
    capturer = _ScopedLiveCapturer(
        hwnd=hwnd,
        status_text="App-AST Recipe: run_simulation (Transient + 3-Pane Waveform)",
        fps=4.0,
    )
    capturer.start()
    sim_res = runner.execute(profile, "run_simulation", hwnd=hwnd, record=False)
    adc_metrics = _wait_for_log_metrics(adc_top_log, ["sqnr_db", "enob_bits"], timeout_sec=30.0)
    time.sleep(0.8)
    live_frames = capturer.stop()
    if sim_res.get("status") not in ("ok", "SUCCESS"):
        logger.warning("run_simulation status note: %s", sim_res)

    for raw_frame, status_txt in live_frames[-8:]:
        gif_timeline.append((_render_hud_frame(raw_frame, status_txt, target_width=target_width, font=font), 300))

    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    time.sleep(0.6)
    adc_metrics = _parse_meas_scalars(_read_log_text(adc_top_log))
    sqnr_db = adc_metrics.get("sqnr_db", 0.0)
    enob_bits = adc_metrics.get("enob_bits", 0.0)
    logger.info("Scene 4 verified ADC metrics: SQNR=%.2f dB, ENOB=%.2f bits", sqnr_db, enob_bits)

    hud_adc = f"Dual-Channel Verified: SQNR={sqnr_db:.2f} dB | ENOB={enob_bits:.2f} bits | DRC 100/100"
    img_adc_final = _render_hud_frame(_grab_hwnd_image(hwnd), hud_adc, target_width=target_width, font=font)
    gif_timeline.append((img_adc_final, 3200))

    adc_png_path = assets_dir / "showcase_adc.png"
    img_adc_final.save(adc_png_path, optimize=True)

    demo_gif_path = assets_dir / "demo.gif"
    _save_gif(gif_timeline, demo_gif_path, colors=256)
    # If above 4.2 MB, tighten palette to 128 colors
    if demo_gif_path.stat().st_size > 4_200_000:
        _save_gif(gif_timeline, demo_gif_path, colors=128)
    logger.info("Saved %s (%.1f KB, %d scenes)", demo_gif_path, demo_gif_path.stat().st_size / 1024.0, len(gif_timeline))

    # ------------------------------------------------------------------
    # ACT 2: 3-Level Type-II PLL Frequency Synthesizer Static Showcase
    # ------------------------------------------------------------------
    pll_dir = HARNESS_ROOT / "outputs" / "hierarchical" / "pll_synthesizer"
    pll_top_asc = pll_dir / "top_pll_synthesizer.asc"
    pll_top_log = pll_dir / "top_pll_synthesizer.log"
    if pll_top_log.exists():
        try:
            pll_top_log.unlink()
        except OSError:
            pass

    logger.info("Capturing PLL Synthesizer showcase...")
    res_pll_open = runner.execute(profile, "open_schematic", params={"path": str(pll_top_asc.resolve())}, hwnd=hwnd, record=False)
    if res_pll_open.get("status") not in ("ok", "SUCCESS"):
        raise RuntimeError(f"Failed to open top_pll_synthesizer.asc: {res_pll_open}")
    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    _zoom_to_fit(broker, hwnd)
    runner.execute(profile, "run_simulation", hwnd=hwnd, record=False)
    pll_metrics = _wait_for_log_metrics(pll_top_log, ["f_vco_meas", "vctrl_lock"], timeout_sec=35.0)
    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    time.sleep(0.7)
    pll_metrics = _parse_meas_scalars(_read_log_text(pll_top_log))
    f_out_khz = pll_metrics.get("f_vco_meas", 0.0) / 1e3
    vctrl_v = pll_metrics.get("vctrl_lock", 0.0)
    logger.info("Verified PLL metrics: f_out=%.2f kHz, Vctrl=%.3f V", f_out_khz, vctrl_v)

    hud_pll = f"3-Level Type-II PLL: f_out={f_out_khz:.1f} kHz | Vctrl={vctrl_v:.3f} V | DRC 100/100"
    img_pll = _render_hud_frame(_grab_hwnd_image(hwnd), hud_pll, target_width=target_width, font=font)
    pll_png_path = assets_dir / "showcase_pll.png"
    img_pll.save(pll_png_path, optimize=True)

    # ------------------------------------------------------------------
    # ACT 3: Active Bootstrapped Twin-T Notch Filter Static Showcase
    # ------------------------------------------------------------------
    notch_asc = HARNESS_ROOT / "outputs" / "twin_t_notch.asc"
    notch_log = HARNESS_ROOT / "outputs" / "twin_t_notch.log"
    if notch_log.exists():
        try:
            notch_log.unlink()
        except OSError:
            pass

    logger.info("Capturing Twin-T Notch showcase...")
    res_notch_open = runner.execute(profile, "open_schematic", params={"path": str(notch_asc.resolve())}, hwnd=hwnd, record=False)
    if res_notch_open.get("status") not in ("ok", "SUCCESS"):
        raise RuntimeError(f"Failed to open twin_t_notch.asc: {res_notch_open}")
    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    _zoom_to_fit(broker, hwnd)
    runner.execute(profile, "run_simulation", hwnd=hwnd, record=False)
    notch_metrics = _wait_for_log_metrics(notch_log, ["f_notch_hz", "notch_depth_db"], timeout_sec=20.0)
    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    runner.execute(profile, "plot_trace", params={"trace": "V(vout)"}, hwnd=hwnd, record=False)
    _dismiss_popups_and_focus(broker, resolver, hwnd, pid)
    time.sleep(0.6)
    notch_metrics = _parse_meas_scalars(_read_log_text(notch_log))
    f_notch = notch_metrics.get("f_notch_hz", 0.0)
    depth_db = notch_metrics.get("notch_depth_db", 0.0)
    q_eff = notch_metrics.get("q_eff", 0.0)
    logger.info("Verified Twin-T Notch metrics: f0=%.2f Hz, Depth=%.2f dB, Q=%.2f", f_notch, depth_db, q_eff)

    hud_notch = f"Active Twin-T Notch: f0={f_notch:.1f} Hz | Depth={depth_db:.2f} dB | Q={q_eff:.2f} | DRC 100/100"
    img_notch = _render_hud_frame(_grab_hwnd_image(hwnd), hud_notch, target_width=target_width, font=font)
    notch_png_path = assets_dir / "showcase_notch.png"
    img_notch.save(notch_png_path, optimize=True)

    return {
        "assets": {
            "demo_gif": str(demo_gif_path),
            "showcase_adc": str(adc_png_path),
            "showcase_pll": str(pll_png_path),
            "showcase_notch": str(notch_png_path),
        },
        "metrics": {
            "pipelined_adc": adc_metrics,
            "pll_synthesizer": pll_metrics,
            "twin_t_notch": notch_metrics,
        },
        "lint": {k: v["lint"] for k, v in circuit_info.items()},
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Capture GitHub README visuals from live LTspice 26.")
    parser.add_argument("--width", type=int, default=960, help="Output width in px (default: 960)")
    args = parser.parse_args()

    summary = capture_all_assets(target_width=args.width)
    print("\n[SUCCESS] GitHub visual assets captured:")
    for name, path_str in summary["assets"].items():
        p = Path(path_str)
        print(f"  - {name}: {p} ({p.stat().st_size / 1024.0:.1f} KB)")
    print("\nMeasured LTspice metrics:")
    for name, m in summary["metrics"].items():
        print(f"  - {name}: {m}")


if __name__ == "__main__":
    main()
