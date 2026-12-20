"""High-FPS Smart-ROI thermal-optical compositor engine and worker thread."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from functools import lru_cache
import math
import threading
import time
from typing import Optional

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont
from PySide6.QtCore import QThread, Signal
from PySide6.QtGui import QImage

from core.calibration import MetricRuler, ThermalAligner
from core.capture_threads import WAITING_MESSAGE
from core.config_manager import AlignmentProfile, RulerProfile
from core.thermal_parser import ThermalFrame, ThermalParser
from utils.paths import resource_path


class DisplayMode(str, Enum):
    SPLIT_SCREEN = "SPLIT_SCREEN"
    OVERLAY = "OVERLAY"
    PIP = "PIP"
    MICROSCOPE_ONLY = "MICROSCOPE_ONLY"
    SPLIT_FREEZE = "SPLIT_FREEZE"
    THERMAL_ONLY = "THERMAL_ONLY"


@dataclass
class CompositeState:
    display_mode: DisplayMode = DisplayMode.OVERLAY
    digital_zoom: float = 1.0
    pan_norm_x: float = 0.5
    pan_norm_y: float = 0.5
    thermal_zoom: float = 1.0
    thermal_pan_nx: float = 0.5
    thermal_pan_ny: float = 0.5
    sync_zoom: bool = False
    swap_panels: bool = False
    split_ratio: float = 0.5
    pip_rect_norm: list[float] = field(default_factory=lambda: [0.66, 0.62, 0.31, 0.34])

    opacity: float = 0.55
    palette: str = "Ironbow"
    emissivity: float = 0.95
    ambient_c: float = 24.0
    offset_c: float = 0.0
    alarm_enabled: bool = True
    alarm_threshold_c: float = 65.0
    hotspot_enabled: bool = True
    isotherm_enabled: bool = False
    isotherm_threshold_c: float = 45.0
    msx_enabled: bool = False
    msx_strength: float = 0.35

    grid_enabled: bool = False
    grid_spacing_mm: float = 1.0

    # Normalized [0..1] canvas coordinates for interactive annotations
    roi_norm: Optional[tuple[float, float, float, float]] = None
    lines_norm: list[tuple[tuple[float, float], tuple[float, float]]] = field(
        default_factory=list
    )
    rects_norm: list[tuple[tuple[float, float], tuple[float, float]]] = field(
        default_factory=list
    )
    calibration_line_norm: Optional[tuple[tuple[float, float], tuple[float, float]]] = None
    show_homography_handles: bool = False

    alignment: AlignmentProfile = field(default_factory=AlignmentProfile)
    ruler: RulerProfile = field(default_factory=RulerProfile)
    micro_flip_h: bool = False
    micro_flip_v: bool = False
    micro_rotation: int = 0
    micro_aspect_mode: str = "fit"
    thermal_flip_h: bool = False
    thermal_flip_v: bool = False
    thermal_rotation: int = 0
    thermal_aspect_mode: str = "fit"
    colorbar_enabled: bool = True
    span_lock_enabled: bool = False
    span_min_c: float = 20.0
    span_max_c: float = 90.0
    spot_pins_norm: list[tuple[float, float]] = field(default_factory=list)
    reticle_enabled: bool = True
    reticle_pinned: bool = False
    reticle_pos_norm: tuple[float, float] = (0.5, 0.5)
    reticle_sample_size: int = 3
    peak_hold_enabled: bool = False
    peak_hold_decay_sec: float = 10.0
    micro_disconnected_msg: str = ""
    thermal_disconnected_msg: str = ""


@dataclass
class CompositeMeta:
    canvas_w: int
    canvas_h: int
    display_mode: DisplayMode
    micro_src_w: int
    micro_src_h: int
    digital_zoom: float
    raw_radiometric: bool
    is_delta: bool
    min_c: Optional[float]
    max_c: Optional[float]
    roi_stats: Optional[dict[str, float]]
    alarm_active: bool
    pip_rect_px: Optional[tuple[int, int, int, int]]
    homography_handles_px: list[tuple[int, int]]
    temp_map_canvas: Optional[np.ndarray]
    composed_bgr: np.ndarray
    target_temp_c: Optional[float] = None
    reticle_canvas_px: Optional[tuple[int, int]] = None
    thermal_dst_rect: Optional[tuple[int, int, int, int]] = None
    thermal_zoom: float = 1.0
    micro_dst_rect: Optional[tuple[int, int, int, int]] = None
    swap_panels: bool = False
    split_ratio: float = 0.5
    split_divider_x: Optional[int] = None
    panel_drag_handles: list[tuple[str, tuple[int, int, int, int]]] = field(default_factory=list)


class PeakHoldTracker:
    """Tracks per-pixel thermal peak retention with optional exponential decay."""

    def __init__(self) -> None:
        self._peak_map: Optional[np.ndarray] = None
        self._last_ts: Optional[float] = None

    def reset(self) -> None:
        self._peak_map = None
        self._last_ts = None

    def current(self) -> Optional[np.ndarray]:
        return None if self._peak_map is None else self._peak_map.copy()

    def update(
        self,
        temp_c: np.ndarray,
        decay_sec: float,
        now: Optional[float] = None,
    ) -> np.ndarray:
        ts = time.monotonic() if now is None else float(now)
        live = np.asarray(temp_c, dtype=np.float32)
        if self._peak_map is None or self._peak_map.shape != live.shape:
            self._peak_map = live.copy()
            self._last_ts = ts
            return self._peak_map.copy()

        dt = max(0.0, ts - (self._last_ts if self._last_ts is not None else ts))
        self._last_ts = ts

        if decay_sec > 0.0 and dt > 0.0:
            tau = max(0.1, float(decay_sec) * 0.5)
            alpha = min(1.0, 1.0 - math.exp(-dt / tau))
            decayed = self._peak_map + alpha * (live - self._peak_map)
        else:
            decayed = self._peak_map

        self._peak_map = np.fmax(decayed, live).astype(np.float32)
        return self._peak_map.copy()


@lru_cache(maxsize=16)
def _render_waiting_panel(w: int, h: int, title: str, subtitle: str) -> np.ndarray:
    """Render a cached dark UTF-8 waiting/reconnect panel as BGR ndarray."""
    cw = max(160, int(w))
    ch = max(120, int(h))
    img = Image.new("RGB", (cw, ch), (18, 20, 23))
    draw = ImageDraw.Draw(img)

    box_w = min(cw - 24, 520)
    box_h = min(ch - 20, 120)
    bx0 = (cw - box_w) // 2
    by0 = (ch - box_h) // 2
    draw.rounded_rectangle(
        [bx0, by0, bx0 + box_w, by0 + box_h],
        radius=10,
        fill=(27, 31, 36),
        outline=(245, 158, 11),
        width=2,
    )

    try:
        font_bold = ImageFont.truetype(str(resource_path("assets/fonts/DejaVuSans-Bold.ttf")), 16)
        font_reg = ImageFont.truetype(str(resource_path("assets/fonts/DejaVuSans.ttf")), 13)
    except Exception:
        font_bold = ImageFont.load_default()
        font_reg = ImageFont.load_default()

    draw.text((cw // 2, by0 + box_h * 0.34), title, fill=(245, 158, 11), font=font_bold, anchor="mm")
    draw.text((cw // 2, by0 + box_h * 0.68), subtitle, fill=(226, 232, 240), font=font_reg, anchor="mm")
    rgb = np.asarray(img, dtype=np.uint8)
    return cv2.cvtColor(rgb, cv2.COLOR_RGB2BGR)


@lru_cache(maxsize=32)
def _render_utf8_badge(
    text: str,
    bg_rgb: tuple[int, int, int],
    fg_rgb: tuple[int, int, int],
    border_rgb: tuple[int, int, int] = (245, 158, 11),
) -> np.ndarray:
    """Render a crisp UTF-8 status badge as BGR ndarray."""
    try:
        font = ImageFont.truetype(str(resource_path("assets/fonts/DejaVuSans-Bold.ttf")), 13)
    except Exception:
        font = ImageFont.load_default()
    dummy = Image.new("RGB", (10, 10))
    d0 = ImageDraw.Draw(dummy)
    bbox = d0.textbbox((0, 0), text, font=font)
    tw = max(10, bbox[2] - bbox[0]) + 20
    th = max(14, bbox[3] - bbox[1]) + 12
    img = Image.new("RGB", (tw, th), bg_rgb)
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, tw - 1, th - 1], outline=border_rgb, width=1)
    draw.text((tw // 2, th // 2), text, fill=fg_rgb, font=font, anchor="mm")
    return cv2.cvtColor(np.asarray(img, dtype=np.uint8), cv2.COLOR_RGB2BGR)


def _draw_pill_label(
    img: np.ndarray,
    text: str,
    org: tuple[int, int],
    bg_color: tuple[int, int, int],
    fg_color: tuple[int, int, int] = (255, 255, 255),
    font_scale: float = 0.5,
) -> tuple[int, int, int, int]:
    font = cv2.FONT_HERSHEY_SIMPLEX
    thickness = 1
    (tw, th), baseline = cv2.getTextSize(text, font, font_scale, thickness)
    h, w = img.shape[:2]
    px = max(4, min(org[0], w - tw - 12))
    py = max(th + 8, min(org[1], h - 6))
    x0 = px - 4
    y0 = py - th - 5
    x1 = px + tw + 5
    y1 = py + baseline + 3
    cv2.rectangle(img, (x0, y0), (x1, y1), bg_color, -1)
    cv2.putText(img, text, (px, py), font, font_scale, fg_color, thickness, cv2.LINE_AA)
    return (x0, y0, x1 - x0, y1 - y0)


def _draw_crosshair(
    img: np.ndarray, x: int, y: int, color: tuple[int, int, int], label: str
) -> None:
    size = 9
    cv2.line(img, (x - size, y), (x + size, y), (0, 0, 0), 3, cv2.LINE_AA)
    cv2.line(img, (x, y - size), (x, y + size), (0, 0, 0), 3, cv2.LINE_AA)
    cv2.line(img, (x - size, y), (x + size, y), color, 1, cv2.LINE_AA)
    cv2.line(img, (x, y - size), (x, y + size), color, 1, cv2.LINE_AA)
    _draw_pill_label(img, label, (x + 12, y - 6), bg_color=color)


def _sample_temp_at(
    temp_map: Optional[np.ndarray], x: int, y: int, sample_size: int = 3
) -> Optional[float]:
    """Sample temperature at (x, y) using 1x1 or noise-filtered NxN neighborhood."""
    if temp_map is None or temp_map.size == 0:
        return None
    h, w = temp_map.shape[:2]
    if x < 0 or x >= w or y < 0 or y >= h:
        return None
    if sample_size <= 1:
        val = float(temp_map[y, x])
        return None if np.isnan(val) else val
    r = max(1, int(sample_size) // 2)
    patch = temp_map[max(0, y - r) : min(h, y + r + 1), max(0, x - r) : min(w, x + r + 1)]
    valid = patch[~np.isnan(patch)]
    if valid.size == 0:
        return None
    return float(np.mean(valid))


def _project_micro_norm_to_thermal_px(
    th_w: int,
    th_h: int,
    src_w: int,
    src_h: int,
    profile: AlignmentProfile,
    sx_n: float,
    sy_n: float,
) -> Optional[tuple[float, float]]:
    """Project source microscope normalized coords (0..1) into thermal pixel coords."""
    if th_w <= 0 or th_h <= 0 or src_w <= 0 or src_h <= 0:
        return None
    m_full = ThermalAligner.compute_transform_matrix(th_w, th_h, src_w, src_h, profile)
    try:
        m_inv = np.linalg.inv(m_full)
    except np.linalg.LinAlgError:
        return None
    pt = m_inv @ np.array([sx_n * src_w, sy_n * src_h, 1.0], dtype=np.float64)
    if abs(pt[2]) < 1e-6:
        return None
    return (float(pt[0] / pt[2]), float(pt[1] / pt[2]))


def _map_src_norm_to_canvas(
    src_nx: float,
    src_ny: float,
    src_w: int,
    src_h: int,
    crop_rect: tuple[int, int, int, int],
    dst_rect: tuple[int, int, int, int],
    offset_x: int = 0,
) -> tuple[int, int]:
    x0, y0, cw, ch = crop_rect
    ox, oy, nw, nh = dst_rect
    cx = offset_x + ox + (src_nx * src_w - x0) * (nw / float(max(1, cw)))
    cy = oy + (src_ny * src_h - y0) * (nh / float(max(1, ch)))
    return int(round(cx)), int(round(cy))


def _map_canvas_to_src_norm(
    cx: float,
    cy: float,
    src_w: int,
    src_h: int,
    crop_rect: tuple[int, int, int, int],
    dst_rect: tuple[int, int, int, int],
    offset_x: int = 0,
) -> tuple[float, float]:
    x0, y0, cw, ch = crop_rect
    ox, oy, nw, nh = dst_rect
    sx = (x0 + (cx - offset_x - ox) * (cw / float(max(1, nw)))) / float(max(1, src_w))
    sy = (y0 + (cy - oy) * (ch / float(max(1, nh)))) / float(max(1, src_h))
    return float(np.clip(sx, 0.0, 1.0)), float(np.clip(sy, 0.0, 1.0))


def _draw_precision_reticle(
    canvas: np.ndarray,
    rx: int,
    ry: int,
    tick_px: Optional[float],
    target_c: Optional[float],
    unit: str,
    is_pinned: bool,
    show_badge: bool = True,
) -> None:
    """Draw TBK R-2201 style precision crosshair with optional 1 mm ticks and live readout."""
    ch, cw = canvas.shape[:2]
    arm_len = max(56, min(140, int(min(cw, ch) * 0.22)))
    gap = 14
    outer = (10, 12, 16)
    inner = (20, 195, 255) if is_pinned else (235, 210, 20)

    segments = [
        ((rx - arm_len, ry), (rx - gap, ry)),
        ((rx + gap, ry), (rx + arm_len, ry)),
        ((rx, ry - arm_len), (rx, ry - gap)),
        ((rx, ry + gap), (rx, ry + arm_len)),
    ]
    for p1, p2 in segments:
        cv2.line(canvas, p1, p2, outer, 3, cv2.LINE_AA)
        cv2.line(canvas, p1, p2, inner, 1, cv2.LINE_AA)

    if tick_px is not None and 6.0 <= tick_px <= arm_len:
        mm_idx = 1
        while True:
            dist = tick_px * mm_idx
            if dist > arm_len - 4:
                break
            d_int = int(round(dist))
            if d_int >= gap + 2:
                half = 7 if (mm_idx % 5 == 0) else 4
                for p1, p2 in (
                    ((rx - d_int, ry - half), (rx - d_int, ry + half)),
                    ((rx + d_int, ry - half), (rx + d_int, ry + half)),
                    ((rx - half, ry - d_int), (rx + half, ry - d_int)),
                    ((rx - half, ry + d_int), (rx + half, ry + d_int)),
                ):
                    cv2.line(canvas, p1, p2, outer, 3, cv2.LINE_AA)
                    cv2.line(canvas, p1, p2, inner, 1, cv2.LINE_AA)
            mm_idx += 1

    cv2.circle(canvas, (rx, ry), 10, outer, 3, cv2.LINE_AA)
    cv2.circle(canvas, (rx, ry), 10, inner, 1, cv2.LINE_AA)

    if not show_badge:
        return

    unit_disp = "ΔT" if unit == "dT" else "°C"
    prefix = "Hedef [K]" if is_pinned else "Hedef"
    txt = f"{prefix}: {target_c:.1f} {unit_disp}" if target_c is not None else f"{prefix}: -"
    border_rgb = (245, 158, 11) if is_pinned else (6, 182, 212)
    fg_rgb = (254, 243, 199) if is_pinned else (224, 247, 250)
    badge = _render_utf8_badge(txt, (16, 20, 26), fg_rgb, border_rgb=border_rgb)
    bh, bw = badge.shape[:2]
    if cw <= bw + 12 or ch <= bh + 12:
        return
    bx = max(6, min(cw - bw - 6, rx + 16))
    by = max(6, min(ch - bh - 6, ry - bh - 14))
    canvas[by : by + bh, bx : bx + bw] = badge


def _extract_msx_edges(bgr: np.ndarray) -> np.ndarray:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    edges = cv2.Canny(blurred, 45, 130)
    return edges


def _apply_flip(arr: np.ndarray, flip_h: bool, flip_v: bool) -> np.ndarray:
    if flip_h and flip_v:
        return cv2.flip(arr, -1)
    if flip_h:
        return cv2.flip(arr, 1)
    if flip_v:
        return cv2.flip(arr, 0)
    return arr


def _apply_rotate(arr: np.ndarray, angle: int) -> np.ndarray:
    deg = int(angle) % 360
    if deg == 90:
        return cv2.rotate(arr, cv2.ROTATE_90_CLOCKWISE)
    if deg == 180:
        return cv2.rotate(arr, cv2.ROTATE_180)
    if deg == 270:
        return cv2.rotate(arr, cv2.ROTATE_90_COUNTERCLOCKWISE)
    return arr


def _draw_colorbar(
    canvas: np.ndarray,
    palette_name: str,
    t_min: float,
    t_max: float,
    unit: str,
) -> None:
    """Draw a vertical palette colorbar with min/mid/max labels on the right edge."""
    ch_out, cw_out = canvas.shape[:2]
    bar_w = 16
    bar_h = min(180, max(80, ch_out - 140))
    panel_w = 72
    panel_h = bar_h + 36
    px0 = cw_out - panel_w - 12
    py0 = (ch_out - panel_h) // 2
    if px0 < 20 or py0 < 40:
        return

    overlay = canvas.copy()
    cv2.rectangle(
        overlay,
        (px0, py0),
        (px0 + panel_w, py0 + panel_h),
        (18, 20, 23),
        -1,
    )
    canvas[:] = cv2.addWeighted(canvas, 0.25, overlay, 0.75, 0.0)
    cv2.rectangle(canvas, (px0, py0), (px0 + panel_w, py0 + panel_h), (55, 65, 81), 1)

    bx = px0 + panel_w - bar_w - 8
    by = py0 + 18
    lut = ThermalParser.get_palette_lut(palette_name)
    grad = np.linspace(255, 0, bar_h, dtype=np.uint8).reshape(bar_h, 1)
    grad_bgr = cv2.LUT(cv2.cvtColor(np.repeat(grad, bar_w, axis=1), cv2.COLOR_GRAY2BGR), lut)
    canvas[by : by + bar_h, bx : bx + bar_w] = grad_bgr
    cv2.rectangle(canvas, (bx, by), (bx + bar_w, by + bar_h), (203, 213, 225), 1)

    t_mid = 0.5 * (t_min + t_max)
    font = cv2.FONT_HERSHEY_SIMPLEX
    labels = [
        (f"{t_max:.1f}{unit}", by + 8),
        (f"{t_mid:.1f}", by + bar_h // 2 + 4),
        (f"{t_min:.1f}{unit}", by + bar_h),
    ]
    for txt, ly in labels:
        cv2.putText(canvas, txt, (px0 + 5, ly), font, 0.36, (241, 245, 249), 1, cv2.LINE_AA)


def _fit_aspect_crop(
    src_bgr: np.ndarray, target_w: int, target_h: int
) -> np.ndarray:
    """Letterbox/fit src_bgr into target_w x target_h preserving aspect ratio."""
    sh, sw = src_bgr.shape[:2]
    scale = min(target_w / float(sw), target_h / float(sh))
    nw = max(1, int(round(sw * scale)))
    nh = max(1, int(round(sh * scale)))
    resized = cv2.resize(src_bgr, (nw, nh), interpolation=cv2.INTER_AREA)
    out = np.zeros((target_h, target_w, 3), dtype=np.uint8)
    ox = (target_w - nw) // 2
    oy = (target_h - nh) // 2
    out[oy : oy + nh, ox : ox + nw] = resized
    return out


class CompositorEngine:
    """Stateless high-speed thermal-optical compositor with Smart 4K ROI zooming."""

    @staticmethod
    def _compute_aspect_crop_and_dst(
        src_w: int,
        src_h: int,
        dst_w: int,
        dst_h: int,
        zoom: float,
        pan_nx: float,
        pan_ny: float,
        aspect_mode: str = "fit",
        *,
        min_cw: int = 32,
        min_ch: int = 18,
    ) -> tuple[tuple[int, int, int, int], tuple[int, int, int, int]]:
        """Compute `(crop_rect, dst_rect)` for fit/fill/stretch aspect modes with zoom & pan."""
        z = max(1.0, min(8.0, float(zoom)))
        mode = str(aspect_mode or "fit").strip().lower()
        if mode not in ("fit", "fill", "stretch"):
            mode = "fit"

        if mode == "fill":
            src_ar = src_w / float(max(1, src_h))
            dst_ar = dst_w / float(max(1, dst_h))
            if src_ar > dst_ar:
                base_h = float(src_h)
                base_w = base_h * dst_ar
            else:
                base_w = float(src_w)
                base_h = base_w / dst_ar
            cw = max(min_cw, min(src_w, int(round(base_w / z))))
            ch = max(min_ch, min(src_h, int(round(base_h / z))))
            dst_rect = (0, 0, dst_w, dst_h)
        else:
            cw = max(min_cw, min(src_w, int(round(src_w / z))))
            ch = max(min_ch, min(src_h, int(round(src_h / z))))
            if mode == "stretch":
                dst_rect = (0, 0, dst_w, dst_h)
            else:
                scale = min(dst_w / float(max(1, cw)), dst_h / float(max(1, ch)))
                nw = max(1, min(dst_w, int(round(cw * scale))))
                nh = max(1, min(dst_h, int(round(ch * scale))))
                ox = (dst_w - nw) // 2
                oy = (dst_h - nh) // 2
                dst_rect = (ox, oy, nw, nh)

        cx = float(np.clip(pan_nx, 0.0, 1.0)) * src_w
        cy = float(np.clip(pan_ny, 0.0, 1.0)) * src_h
        x0 = int(round(np.clip(cx - cw * 0.5, 0, max(0, src_w - cw))))
        y0 = int(round(np.clip(cy - ch * 0.5, 0, max(0, src_h - ch))))
        return (x0, y0, cw, ch), dst_rect

    @classmethod
    def _crop_and_resize_microscope(
        cls,
        micro_bgr: np.ndarray,
        zoom: float,
        pan_nx: float,
        pan_ny: float,
        dst_w: int,
        dst_h: int,
        aspect_mode: str = "fit",
    ) -> tuple[np.ndarray, tuple[int, int, int, int], tuple[int, int, int, int]]:
        src_h, src_w = micro_bgr.shape[:2]
        z = max(1.0, min(8.0, float(zoom)))
        crop_rect, dst_rect = cls._compute_aspect_crop_and_dst(
            src_w, src_h, dst_w, dst_h, z, pan_nx, pan_ny, aspect_mode, min_cw=32, min_ch=18
        )
        x0, y0, cw, ch = crop_rect
        ox, oy, nw, nh = dst_rect
        crop = micro_bgr[y0 : y0 + ch, x0 : x0 + cw]
        interp = cv2.INTER_LINEAR if (z > 1.5 or nw > cw or nh > ch) else cv2.INTER_AREA
        resized = cv2.resize(crop, (nw, nh), interpolation=interp)
        if ox == 0 and oy == 0 and nw == dst_w and nh == dst_h:
            return resized, crop_rect, dst_rect
        view = np.zeros((dst_h, dst_w, 3), dtype=np.uint8)
        view[oy : oy + nh, ox : ox + nw] = resized
        return view, crop_rect, dst_rect

    @classmethod
    def _crop_and_resize_thermal(
        cls,
        th_colored: np.ndarray,
        th_temp_c: Optional[np.ndarray],
        zoom: float,
        pan_nx: float,
        pan_ny: float,
        dst_w: int,
        dst_h: int,
        aspect_mode: str = "fit",
    ) -> tuple[
        np.ndarray,
        Optional[np.ndarray],
        tuple[int, int, int, int],
        tuple[int, int, int, int],
    ]:
        """Apply digital zoom, pan crop, and aspect mode to thermal colormap and temperature matrix."""
        th_h, th_w = th_colored.shape[:2]
        crop_rect, dst_rect = cls._compute_aspect_crop_and_dst(
            th_w, th_h, dst_w, dst_h, zoom, pan_nx, pan_ny, aspect_mode, min_cw=16, min_ch=12
        )
        x0, y0, cw, ch = crop_rect
        _, _, nw, nh = dst_rect

        th_crop = th_colored[y0 : y0 + ch, x0 : x0 + cw]
        th_resized = cv2.resize(th_crop, (nw, nh), interpolation=cv2.INTER_LINEAR)
        temp_resized: Optional[np.ndarray] = None
        if th_temp_c is not None:
            temp_crop = th_temp_c[y0 : y0 + ch, x0 : x0 + cw]
            temp_resized = cv2.resize(temp_crop, (nw, nh), interpolation=cv2.INTER_NEAREST)

        return th_resized, temp_resized, crop_rect, dst_rect

    @staticmethod
    def _micro_grid_spacing_px(
        state: CompositeState,
        src_w: int,
        crop_rect: Optional[tuple[int, int, int, int]],
        dst_rect: Optional[tuple[int, int, int, int]],
        fallback_ref_w: int,
    ) -> tuple[float, float]:
        if crop_rect is None or dst_rect is None:
            sp = MetricRuler.grid_spacing_px(
                state.grid_spacing_mm, state.ruler, fallback_ref_w, state.digital_zoom
            )
            return sp, sp
        px_per_mm_src = MetricRuler.effective_px_per_mm(state.ruler, src_w, 1.0)
        _, _, cw, ch = crop_rect
        _, _, nw, nh = dst_rect
        return (
            max(0.1, float(state.grid_spacing_mm) * px_per_mm_src * (float(nw) / float(max(1, cw)))),
            max(0.1, float(state.grid_spacing_mm) * px_per_mm_src * (float(nh) / float(max(1, ch)))),
        )

    @staticmethod
    def _thermal_grid_spacing_px(
        state: CompositeState,
        src_w: int,
        src_h: int,
        th_w: int,
        th_h: int,
        crop_rect: Optional[tuple[int, int, int, int]],
        dst_rect: Optional[tuple[int, int, int, int]],
    ) -> tuple[float, float]:
        """Compute physical X/Y mm-grid spacings in screen pixels for the thermal camera."""
        micro_px_per_mm = MetricRuler.effective_px_per_mm(state.ruler, src_w, 1.0)
        mat = ThermalAligner.compute_transform_matrix(
            max(1, th_w), max(1, th_h), max(1, src_w), max(1, src_h), state.alignment
        )
        cx, cy = th_w * 0.5, th_h * 0.5
        pts = np.array(
            [[cx, cy], [cx + 1.0, cy], [cx, cy + 1.0]], dtype=np.float64
        ).reshape(-1, 1, 2)
        warped = cv2.perspectiveTransform(pts, mat).reshape(-1, 2)
        sx_m = float(np.hypot(warped[1, 0] - warped[0, 0], warped[1, 1] - warped[0, 1]))
        sy_m = float(np.hypot(warped[2, 0] - warped[0, 0], warped[2, 1] - warped[0, 1]))
        micro_px_per_th_px = max(0.05, 0.5 * (sx_m + sy_m))
        th_src_px_per_mm = micro_px_per_mm / micro_px_per_th_px
        cw = crop_rect[2] if crop_rect is not None else max(1, th_w)
        ch = crop_rect[3] if crop_rect is not None else max(1, th_h)
        nw = dst_rect[2] if dst_rect is not None else max(1, cw)
        nh = dst_rect[3] if dst_rect is not None else max(1, ch)
        return (
            max(0.1, float(state.grid_spacing_mm) * th_src_px_per_mm * (float(nw) / float(max(1, cw)))),
            max(0.1, float(state.grid_spacing_mm) * th_src_px_per_mm * (float(nh) / float(max(1, ch)))),
        )

    @staticmethod
    def _draw_region_grid(
        canvas: np.ndarray,
        dst_rect: Optional[tuple[int, int, int, int]],
        spacing_x_px: float,
        spacing_y_px: Optional[float] = None,
        crop_rect: Optional[tuple[int, int, int, int]] = None,
        *,
        major_every: int = 5,
    ) -> None:
        """Draw world-anchored major/minor mm grid strictly clipped to dst_rect."""
        if dst_rect is None:
            return
        sp_x = float(spacing_x_px)
        sp_y = float(spacing_x_px if spacing_y_px is None else spacing_y_px)
        ch_c, cw_c = canvas.shape[:2]
        ox, oy, nw, nh = dst_rect
        x_start = max(0, int(ox))
        y_start = max(0, int(oy))
        x_end = min(cw_c, int(ox + nw))
        y_end = min(ch_c, int(oy + nh))
        rw = x_end - x_start
        rh = y_end - y_start
        if rw < 8 or rh < 8 or sp_x <= 0.0 or sp_y <= 0.0:
            return

        draw_minor_x = sp_x >= 6.0
        draw_minor_y = sp_y >= 6.0
        major_step_x = sp_x * max(2, int(major_every))
        major_step_y = sp_y * max(2, int(major_every))
        if (not draw_minor_x and major_step_x < 8.0) or (not draw_minor_y and major_step_y < 8.0):
            return

        if crop_rect is not None:
            cx0, cy0, cw_src, ch_src = crop_rect
            world_ox = float(cx0) * (float(nw) / float(max(1, cw_src)))
            world_oy = float(cy0) * (float(nh) / float(max(1, ch_src)))
        else:
            world_ox = 0.0
            world_oy = 0.0

        roi = canvas[y_start:y_end, x_start:x_end]
        minor_layer = roi.copy()
        major_layer = roi.copy()
        has_minor = False
        has_major = False

        # Vertical grid lines
        k_min = int(math.ceil(world_ox / sp_x))
        k_max = int(math.floor((world_ox + float(rw - 1)) / sp_x))
        for k in range(k_min, k_max + 1):
            lx = int(round(float(k) * sp_x - world_ox))
            if not (0 <= lx < rw):
                continue
            if major_every > 1 and (k % major_every == 0):
                cv2.line(major_layer, (lx, 0), (lx, rh - 1), (150, 245, 255), 1)
                has_major = True
            elif draw_minor_x:
                cv2.line(minor_layer, (lx, 0), (lx, rh - 1), (70, 200, 215), 1)
                has_minor = True

        # Horizontal grid lines
        k_min_y = int(math.ceil(world_oy / sp_y))
        k_max_y = int(math.floor((world_oy + float(rh - 1)) / sp_y))
        for k in range(k_min_y, k_max_y + 1):
            ly = int(round(float(k) * sp_y - world_oy))
            if not (0 <= ly < rh):
                continue
            if major_every > 1 and (k % major_every == 0):
                cv2.line(major_layer, (0, ly), (rw - 1, ly), (150, 245, 255), 1)
                has_major = True
            elif draw_minor_y:
                cv2.line(minor_layer, (0, ly), (rw - 1, ly), (70, 200, 215), 1)
                has_minor = True

        blended = roi
        if has_minor:
            blended = cv2.addWeighted(blended, 0.82, minor_layer, 0.18, 0.0)
        if has_major:
            blended = cv2.addWeighted(blended, 0.65, major_layer, 0.35, 0.0)
        canvas[y_start:y_end, x_start:x_end] = blended

    @staticmethod
    def _compose_view_alignment_matrix(
        th_w: int,
        th_h: int,
        src_w: int,
        src_h: int,
        crop_rect: tuple[int, int, int, int],
        dst_rect: tuple[int, int, int, int],
        profile: AlignmentProfile,
    ) -> np.ndarray:
        """Combine thermal->full_microscope matrix with crop->viewport matrix."""
        m_full = ThermalAligner.compute_transform_matrix(
            th_w, th_h, src_w, src_h, profile
        )
        x0, y0, cw, ch = crop_rect
        ox, oy, nw, nh = dst_rect
        sx = nw / float(cw)
        sy = nh / float(ch)
        m_crop = np.array(
            [
                [sx, 0.0, ox - x0 * sx],
                [0.0, sy, oy - y0 * sy],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )
        return m_crop @ m_full

    @classmethod
    def compose(
        cls,
        micro_bgr: Optional[np.ndarray],
        raw_thermal: Optional[np.ndarray],
        state: CompositeState,
        canvas_size: tuple[int, int],
        frozen_ref_bgr: Optional[np.ndarray] = None,
        baseline_temp_c: Optional[np.ndarray] = None,
        peak_hold_temp_c: Optional[np.ndarray] = None,
        peak_hold_tracker: Optional[PeakHoldTracker] = None,
    ) -> CompositeMeta:
        cw_out = max(320, int(canvas_size[0]))
        ch_out = max(240, int(canvas_size[1]))

        micro_missing = micro_bgr is None or micro_bgr.size == 0
        if micro_missing:
            if state.micro_disconnected_msg:
                micro_bgr = _render_waiting_panel(
                    cw_out,
                    ch_out,
                    "4K MİKROSKOP BAĞLANTISI YOK",
                    state.micro_disconnected_msg,
                )
            else:
                micro_bgr = np.zeros((1080, 1920, 3), dtype=np.uint8)
        else:
            if state.micro_flip_h or state.micro_flip_v:
                micro_bgr = _apply_flip(micro_bgr, state.micro_flip_h, state.micro_flip_v)
            if int(state.micro_rotation) % 360 != 0:
                micro_bgr = _apply_rotate(micro_bgr, state.micro_rotation)
        src_h, src_w = micro_bgr.shape[:2]

        # Parse thermal frame
        th_frame: Optional[ThermalFrame] = None
        th_colored: Optional[np.ndarray] = None
        th_iso_alpha: Optional[np.ndarray] = None

        if raw_thermal is not None and raw_thermal.size > 0:
            th_frame = ThermalParser.parse_frame(
                raw_thermal,
                emissivity=state.emissivity,
                ambient_c=state.ambient_c,
                offset_c=state.offset_c,
                baseline_temp_c=baseline_temp_c,
            )
            if state.peak_hold_enabled and not th_frame.is_delta and th_frame.temp_c is not None:
                held: Optional[np.ndarray] = None
                if (
                    peak_hold_temp_c is not None
                    and peak_hold_temp_c.shape == th_frame.temp_c.shape
                ):
                    held = peak_hold_temp_c.astype(np.float32, copy=True)
                elif peak_hold_tracker is not None:
                    held = peak_hold_tracker.update(th_frame.temp_c, state.peak_hold_decay_sec)
                if held is not None:
                    th_frame.temp_c = held
                    if not np.all(np.isnan(held)):
                        th_frame.min_c = float(np.nanmin(held))
                        th_frame.max_c = float(np.nanmax(held))
            manual_rng = (
                (state.span_min_c, state.span_max_c)
                if (
                    state.span_lock_enabled
                    and not th_frame.is_delta
                    and state.span_max_c > state.span_min_c
                )
                else None
            )
            th_colored, th_iso_alpha = ThermalParser.render_colormap(
                th_frame.temp_c,
                th_frame.preview_bgr,
                palette_name=state.palette,
                isotherm_enabled=state.isotherm_enabled,
                isotherm_threshold_c=state.isotherm_threshold_c,
                manual_range=manual_rng,
            )
            if state.thermal_flip_h or state.thermal_flip_v:
                th_colored = _apply_flip(
                    th_colored, state.thermal_flip_h, state.thermal_flip_v
                )
                if th_iso_alpha is not None:
                    th_iso_alpha = _apply_flip(
                        th_iso_alpha, state.thermal_flip_h, state.thermal_flip_v
                    )
                if th_frame.temp_c is not None:
                    th_frame.temp_c = _apply_flip(
                        th_frame.temp_c, state.thermal_flip_h, state.thermal_flip_v
                    )
            if int(state.thermal_rotation) % 360 != 0:
                th_colored = _apply_rotate(th_colored, state.thermal_rotation)
                if th_iso_alpha is not None:
                    th_iso_alpha = _apply_rotate(th_iso_alpha, state.thermal_rotation)
                if th_frame.temp_c is not None:
                    th_frame.temp_c = _apply_rotate(th_frame.temp_c, state.thermal_rotation)

        canvas = np.zeros((ch_out, cw_out, 3), dtype=np.uint8)
        temp_canvas: Optional[np.ndarray] = None
        pip_rect_px: Optional[tuple[int, int, int, int]] = None
        homography_handles_px: list[tuple[int, int]] = []
        ruler_ref_w = cw_out
        micro_crop_rect: Optional[tuple[int, int, int, int]] = None
        micro_dst_rect: Optional[tuple[int, int, int, int]] = None
        micro_meta_dst_rect: Optional[tuple[int, int, int, int]] = None
        left_ref_crop_rect: Optional[tuple[int, int, int, int]] = None
        left_ref_dst_rect: Optional[tuple[int, int, int, int]] = None
        th_crop_rect: Optional[tuple[int, int, int, int]] = None
        th_dst_rect: Optional[tuple[int, int, int, int]] = None
        split_th_rect: Optional[tuple[int, int, int, int]] = None
        pip_th_dst_rect: Optional[tuple[int, int, int, int]] = None
        swap_panels = bool(state.swap_panels)
        split_ratio = max(0.30, min(0.70, float(state.split_ratio)))
        split_divider_x: Optional[int] = None
        split_micro_bounds: tuple[int, int] = (0, cw_out)
        split_therm_bounds: tuple[int, int] = (0, cw_out)
        panel_drag_handles: list[tuple[str, tuple[int, int, int, int]]] = []

        mode = state.display_mode

        if mode == DisplayMode.MICROSCOPE_ONLY:
            canvas, micro_crop_rect, micro_dst_rect = cls._crop_and_resize_microscope(
                micro_bgr,
                state.digital_zoom,
                state.pan_norm_x,
                state.pan_norm_y,
                cw_out,
                ch_out,
                state.micro_aspect_mode,
            )
            micro_meta_dst_rect = micro_dst_rect
            ruler_ref_w = micro_dst_rect[2]

        elif mode == DisplayMode.THERMAL_ONLY:
            if th_colored is not None and th_frame is not None:
                th_res, temp_res, th_crop_rect, th_dst_rect = cls._crop_and_resize_thermal(
                    th_colored,
                    th_frame.temp_c,
                    state.thermal_zoom,
                    state.thermal_pan_nx,
                    state.thermal_pan_ny,
                    cw_out,
                    ch_out,
                    state.thermal_aspect_mode,
                )
                ox, oy, nw, nh = th_dst_rect
                canvas[oy : oy + nh, ox : ox + nw] = th_res
                if temp_res is not None:
                    temp_canvas = np.full((ch_out, cw_out), np.nan, dtype=np.float32)
                    temp_canvas[oy : oy + nh, ox : ox + nw] = temp_res
            elif state.thermal_disconnected_msg:
                canvas = _render_waiting_panel(
                    cw_out,
                    ch_out,
                    "TERMAL KAMERA (P2 PRO)",
                    state.thermal_disconnected_msg,
                )
            _draw_pill_label(canvas, "TERMAL P2 PRO", (14, 28), (30, 35, 42))

        elif mode == DisplayMode.SPLIT_FREEZE:
            half_w = cw_out // 2
            right_w = cw_out - half_w
            if frozen_ref_bgr is not None:
                ref_src = frozen_ref_bgr
                if state.micro_flip_h or state.micro_flip_v:
                    ref_src = _apply_flip(ref_src, state.micro_flip_h, state.micro_flip_v)
                if int(state.micro_rotation) % 360 != 0:
                    ref_src = _apply_rotate(ref_src, state.micro_rotation)
            else:
                ref_src = micro_bgr
            left_view, left_ref_crop_rect, left_ref_dst_rect = cls._crop_and_resize_microscope(
                ref_src,
                state.digital_zoom,
                state.pan_norm_x,
                state.pan_norm_y,
                half_w,
                ch_out,
                state.micro_aspect_mode,
            )
            right_view, micro_crop_rect, micro_dst_rect = cls._crop_and_resize_microscope(
                micro_bgr,
                state.digital_zoom,
                state.pan_norm_x,
                state.pan_norm_y,
                right_w,
                ch_out,
                state.micro_aspect_mode,
            )
            canvas[:, :half_w] = left_view
            canvas[:, half_w:] = right_view
            micro_meta_dst_rect = (
                half_w + micro_dst_rect[0],
                micro_dst_rect[1],
                micro_dst_rect[2],
                micro_dst_rect[3],
            )
            cv2.line(canvas, (half_w, 0), (half_w, ch_out), (245, 158, 11), 2)
            _draw_pill_label(
                canvas,
                "REFERANS (DONDURULDU)" if frozen_ref_bgr is not None else "REFERANS YOK",
                (14, 28),
                (38, 44, 52),
                (245, 190, 80),
            )
            _draw_pill_label(canvas, "CANLI KART", (half_w + 14, 28), (20, 90, 45))
            ruler_ref_w = micro_dst_rect[2]

        elif mode == DisplayMode.SPLIT_SCREEN:
            left_w = max(120, min(cw_out - 120, int(round(cw_out * split_ratio))))
            right_w = cw_out - left_w
            split_divider_x = left_w
            if swap_panels:
                therm_x, therm_w = 0, left_w
                micro_x, micro_w = left_w, right_w
            else:
                micro_x, micro_w = 0, left_w
                therm_x, therm_w = left_w, right_w
            split_micro_bounds = (micro_x, micro_x + micro_w)
            split_therm_bounds = (therm_x, therm_x + therm_w)

            micro_view, micro_crop_rect, local_micro_dst = cls._crop_and_resize_microscope(
                micro_bgr,
                state.digital_zoom,
                state.pan_norm_x,
                state.pan_norm_y,
                micro_w,
                ch_out,
                state.micro_aspect_mode,
            )
            canvas[:, micro_x : micro_x + micro_w] = micro_view
            micro_dst_rect = (
                micro_x + local_micro_dst[0],
                local_micro_dst[1],
                local_micro_dst[2],
                local_micro_dst[3],
            )
            micro_meta_dst_rect = micro_dst_rect
            ruler_ref_w = micro_dst_rect[2]

            if th_colored is not None and th_frame is not None:
                th_res, temp_res, th_crop_rect, local_th_dst = cls._crop_and_resize_thermal(
                    th_colored,
                    th_frame.temp_c,
                    state.thermal_zoom,
                    state.thermal_pan_nx,
                    state.thermal_pan_ny,
                    therm_w,
                    ch_out,
                    state.thermal_aspect_mode,
                )
                ox = therm_x + local_th_dst[0]
                oy = local_th_dst[1]
                nw = local_th_dst[2]
                nh = local_th_dst[3]
                split_th_rect = (ox, oy, nw, nh)
                th_dst_rect = split_th_rect

                if state.msx_enabled:
                    edges = _extract_msx_edges(cv2.resize(micro_view, (nw, nh)))
                    edge_mask = edges > 0
                    th_res[edge_mask] = np.clip(
                        th_res[edge_mask].astype(np.int16)
                        + int(180 * state.msx_strength),
                        0,
                        255,
                    ).astype(np.uint8)
                canvas[oy : oy + nh, ox : ox + nw] = th_res

                if temp_res is not None:
                    temp_canvas = np.full((ch_out, cw_out), np.nan, dtype=np.float32)
                    temp_canvas[oy : oy + nh, ox : ox + nw] = temp_res
            elif state.thermal_disconnected_msg:
                canvas[:, therm_x : therm_x + therm_w] = _render_waiting_panel(
                    therm_w,
                    ch_out,
                    "TERMAL KAMERA (P2 PRO)",
                    state.thermal_disconnected_msg,
                )

            cv2.line(canvas, (left_w, 0), (left_w, ch_out), (55, 65, 81), 2)
            cv2.line(canvas, (left_w, ch_out // 2 - 18), (left_w, ch_out // 2 + 18), (6, 182, 212), 4)
            m_badge = _draw_pill_label(canvas, ":: 4K MIKROSKOP", (micro_x + 14, 28), (30, 35, 42))
            t_badge = _draw_pill_label(canvas, ":: TERMAL P2 PRO", (therm_x + 14, 28), (30, 35, 42))
            panel_drag_handles = [("micro", m_badge), ("thermal", t_badge)]

        elif mode == DisplayMode.PIP:
            rx, ry, rw, rh = state.pip_rect_norm
            pw = max(120, min(cw_out - 20, int(round(rw * cw_out))))
            ph = max(90, min(ch_out - 20, int(round(rh * ch_out))))
            px = max(8, min(cw_out - pw - 8, int(round(rx * cw_out))))
            py = max(8, min(ch_out - ph - 8, int(round(ry * ch_out))))
            pip_rect_px = (px, py, pw, ph)

            if not swap_panels:
                canvas, micro_crop_rect, micro_dst_rect = cls._crop_and_resize_microscope(
                    micro_bgr,
                    state.digital_zoom,
                    state.pan_norm_x,
                    state.pan_norm_y,
                    cw_out,
                    ch_out,
                    state.micro_aspect_mode,
                )
                micro_meta_dst_rect = micro_dst_rect
                ruler_ref_w = micro_dst_rect[2]

                # Draw 4K grid BEFORE compositing PiP box so 4K grid never bleeds onto PiP
                if state.grid_enabled:
                    m_spx, m_spy = cls._micro_grid_spacing_px(
                        state, src_w, micro_crop_rect, micro_dst_rect, ruler_ref_w
                    )
                    cls._draw_region_grid(canvas, micro_dst_rect, m_spx, m_spy, micro_crop_rect)

                pip_th_dst_rect = pip_rect_px
                if th_colored is not None and th_frame is not None:
                    th_pip, temp_pip, th_crop_rect, local_pip_dst = cls._crop_and_resize_thermal(
                        th_colored,
                        th_frame.temp_c,
                        state.thermal_zoom,
                        state.thermal_pan_nx,
                        state.thermal_pan_ny,
                        pw,
                        ph,
                        state.thermal_aspect_mode,
                    )
                    lox, loy, lnw, lnh = local_pip_dst
                    dx = px + lox
                    dy = py + loy
                    pip_th_dst_rect = (dx, dy, lnw, lnh)
                    th_dst_rect = pip_th_dst_rect

                    if lnw < pw or lnh < ph:
                        canvas[py : py + ph, px : px + pw] = 0
                    if state.msx_enabled:
                        micro_roi = canvas[dy : dy + lnh, dx : dx + lnw]
                        edges = _extract_msx_edges(micro_roi)
                        em = edges > 0
                        th_pip[em] = np.clip(
                            th_pip[em].astype(np.int16) + int(180 * state.msx_strength),
                            0,
                            255,
                        ).astype(np.uint8)
                    canvas[dy : dy + lnh, dx : dx + lnw] = th_pip

                    if temp_pip is not None:
                        temp_canvas = np.full((ch_out, cw_out), np.nan, dtype=np.float32)
                        temp_canvas[dy : dy + lnh, dx : dx + lnw] = temp_pip
                elif state.thermal_disconnected_msg:
                    canvas[py : py + ph, px : px + pw] = _render_waiting_panel(
                        pw, ph, "TERMAL P2 PRO", state.thermal_disconnected_msg
                    )

                if state.grid_enabled and th_colored is not None:
                    th_h, th_w = th_colored.shape[:2]
                    th_spx, th_spy = cls._thermal_grid_spacing_px(
                        state, src_w, src_h, th_w, th_h, th_crop_rect, pip_th_dst_rect
                    )
                    cls._draw_region_grid(canvas, pip_th_dst_rect, th_spx, th_spy, th_crop_rect)

                bg_badge = _draw_pill_label(canvas, ":: 4K MIKROSKOP", (14, 28), (30, 35, 42))
                pip_badge = _draw_pill_label(canvas, ":: TERMAL", (px + 8, py + 22), (25, 32, 42))
                panel_drag_handles = [("micro", bg_badge), ("thermal", pip_badge)]
            else:
                # Swapped PiP: Thermal is full background, 4K Microscope is inside PiP
                if th_colored is not None and th_frame is not None:
                    th_bg, temp_bg, th_crop_rect, th_dst_rect = cls._crop_and_resize_thermal(
                        th_colored,
                        th_frame.temp_c,
                        state.thermal_zoom,
                        state.thermal_pan_nx,
                        state.thermal_pan_ny,
                        cw_out,
                        ch_out,
                        state.thermal_aspect_mode,
                    )
                    ox, oy, nw, nh = th_dst_rect
                    canvas[oy : oy + nh, ox : ox + nw] = th_bg
                    if temp_bg is not None:
                        temp_canvas = np.full((ch_out, cw_out), np.nan, dtype=np.float32)
                        temp_canvas[oy : oy + nh, ox : ox + nw] = temp_bg
                        temp_canvas[py : py + ph, px : px + pw] = np.nan
                    if state.grid_enabled:
                        th_h, th_w = th_colored.shape[:2]
                        th_spx, th_spy = cls._thermal_grid_spacing_px(
                            state, src_w, src_h, th_w, th_h, th_crop_rect, th_dst_rect
                        )
                        cls._draw_region_grid(canvas, th_dst_rect, th_spx, th_spy, th_crop_rect)
                elif state.thermal_disconnected_msg:
                    canvas = _render_waiting_panel(
                        cw_out,
                        ch_out,
                        "TERMAL KAMERA (P2 PRO)",
                        state.thermal_disconnected_msg,
                    )

                micro_pip, micro_crop_rect, local_micro_pip = cls._crop_and_resize_microscope(
                    micro_bgr,
                    state.digital_zoom,
                    state.pan_norm_x,
                    state.pan_norm_y,
                    pw,
                    ph,
                    state.micro_aspect_mode,
                )
                lox, loy, lnw, lnh = local_micro_pip
                dx = px + lox
                dy = py + loy
                micro_dst_rect = (dx, dy, lnw, lnh)
                micro_meta_dst_rect = micro_dst_rect
                ruler_ref_w = lnw
                canvas[py : py + ph, px : px + pw] = micro_pip

                if state.grid_enabled:
                    m_spx, m_spy = cls._micro_grid_spacing_px(
                        state, src_w, micro_crop_rect, micro_dst_rect, ruler_ref_w
                    )
                    cls._draw_region_grid(canvas, micro_dst_rect, m_spx, m_spy, micro_crop_rect)

                bg_badge = _draw_pill_label(canvas, ":: TERMAL P2 PRO", (14, 28), (30, 35, 42))
                pip_badge = _draw_pill_label(canvas, ":: 4K", (px + 8, py + 22), (25, 32, 42))
                panel_drag_handles = [("thermal", bg_badge), ("micro", pip_badge)]

            cv2.rectangle(canvas, (px, py), (px + pw, py + ph), (6, 182, 212), 2)
            # Resize grip indicator at bottom-right
            cv2.rectangle(
                canvas, (px + pw - 12, py + ph - 12), (px + pw, py + ph), (245, 158, 11), -1
            )

        else:  # DisplayMode.OVERLAY
            micro_view, micro_crop_rect, micro_dst_rect = cls._crop_and_resize_microscope(
                micro_bgr,
                state.digital_zoom,
                state.pan_norm_x,
                state.pan_norm_y,
                cw_out,
                ch_out,
                state.micro_aspect_mode,
            )
            canvas = micro_view
            micro_meta_dst_rect = micro_dst_rect
            ruler_ref_w = micro_dst_rect[2]

            if th_colored is not None and th_frame is not None:
                th_h, th_w = th_colored.shape[:2]
                mat = cls._compose_view_alignment_matrix(
                    th_w, th_h, src_w, src_h, micro_crop_rect, micro_dst_rect, state.alignment
                )

                warped_th = cv2.warpPerspective(
                    th_colored,
                    mat,
                    (cw_out, ch_out),
                    flags=cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_CONSTANT,
                    borderValue=(0, 0, 0),
                )

                if state.msx_enabled:
                    edges = _extract_msx_edges(canvas)
                    em = edges > 0
                    warped_th[em] = np.clip(
                        warped_th[em].astype(np.int16) + int(180 * state.msx_strength),
                        0,
                        255,
                    ).astype(np.uint8)

                if th_frame.temp_c is not None:
                    temp_canvas = cv2.warpPerspective(
                        th_frame.temp_c.astype(np.float32),
                        mat,
                        (cw_out, ch_out),
                        flags=cv2.INTER_NEAREST,
                        borderMode=cv2.BORDER_CONSTANT,
                        borderValue=float("nan"),
                    )

                valid_mask = (
                    ~np.isnan(temp_canvas)
                    if temp_canvas is not None
                    else cv2.warpPerspective(
                        np.ones((th_h, th_w), dtype=np.uint8) * 255,
                        mat,
                        (cw_out, ch_out),
                        flags=cv2.INTER_NEAREST,
                    )
                    > 0
                )

                opacity = float(np.clip(state.opacity, 0.0, 1.0))
                if state.isotherm_enabled and th_iso_alpha is not None:
                    warped_iso = cv2.warpPerspective(
                        th_iso_alpha,
                        mat,
                        (cw_out, ch_out),
                        flags=cv2.INTER_LINEAR,
                        borderMode=cv2.BORDER_CONSTANT,
                        borderValue=0.0,
                    )
                    alpha_2d = np.where(valid_mask, warped_iso * opacity, 0.0).astype(
                        np.float32
                    )
                    alpha_3d = alpha_2d[:, :, None]
                    canvas = (
                        canvas.astype(np.float32) * (1.0 - alpha_3d)
                        + warped_th.astype(np.float32) * alpha_3d
                    ).astype(np.uint8)
                elif opacity > 0.005:
                    # Fast blend only inside valid thermal mask
                    blended = cv2.addWeighted(
                        canvas, 1.0 - opacity, warped_th, opacity, 0.0
                    )
                    canvas = np.where(valid_mask[:, :, None], blended, canvas)

                if state.show_homography_handles:
                    x0, y0, c_w, c_h = micro_crop_rect
                    ox, oy, nw, nh = micro_dst_rect
                    sx = nw / float(c_w)
                    sy = nh / float(c_h)
                    for idx, pt_norm in enumerate(state.alignment.homography_dst_norm):
                        hx = int(round(ox + (pt_norm[0] * src_w - x0) * sx))
                        hy = int(round(oy + (pt_norm[1] * src_h - y0) * sy))
                        homography_handles_px.append((hx, hy))
                    if len(homography_handles_px) == 4:
                        pts_arr = np.array(homography_handles_px, dtype=np.int32)
                        cv2.polylines(canvas, [pts_arr], True, (6, 182, 212), 2, cv2.LINE_AA)
                        for idx, (hx, hy) in enumerate(homography_handles_px):
                            cv2.circle(canvas, (hx, hy), 9, (245, 158, 11), -1)
                            cv2.circle(canvas, (hx, hy), 9, (255, 255, 255), 2)
                            cv2.putText(
                                canvas,
                                str(idx + 1),
                                (hx - 4, hy + 4),
                                cv2.FONT_HERSHEY_SIMPLEX,
                                0.45,
                                (15, 18, 22),
                                2,
                            )
            elif state.thermal_disconnected_msg:
                badge = _render_utf8_badge(
                    f"Termal P2 Pro: {state.thermal_disconnected_msg}",
                    (30, 35, 42),
                    (245, 190, 80),
                )
                bh, bw = badge.shape[:2]
                if cw_out > bw + 24 and ch_out > bh + 24:
                    canvas[14 : 14 + bh, cw_out - bw - 14 : cw_out - 14] = badge

        # Per-camera clipped & world-anchored Metric Grid Overlay (F10)
        if state.grid_enabled:
            if mode == DisplayMode.THERMAL_ONLY:
                if th_colored is not None and th_dst_rect is not None:
                    th_h, th_w = th_colored.shape[:2]
                    th_spx, th_spy = cls._thermal_grid_spacing_px(
                        state, src_w, src_h, th_w, th_h, th_crop_rect, th_dst_rect
                    )
                    cls._draw_region_grid(canvas, th_dst_rect, th_spx, th_spy, th_crop_rect)
            elif mode == DisplayMode.SPLIT_SCREEN:
                m_spx, m_spy = cls._micro_grid_spacing_px(
                    state, src_w, micro_crop_rect, micro_dst_rect, ruler_ref_w
                )
                cls._draw_region_grid(canvas, micro_dst_rect, m_spx, m_spy, micro_crop_rect)
                if th_colored is not None and split_th_rect is not None:
                    th_h, th_w = th_colored.shape[:2]
                    th_spx, th_spy = cls._thermal_grid_spacing_px(
                        state, src_w, src_h, th_w, th_h, th_crop_rect, split_th_rect
                    )
                    cls._draw_region_grid(canvas, split_th_rect, th_spx, th_spy, th_crop_rect)
            elif mode == DisplayMode.SPLIT_FREEZE:
                m_spx, m_spy = cls._micro_grid_spacing_px(
                    state, src_w, left_ref_crop_rect, left_ref_dst_rect, ruler_ref_w
                )
                cls._draw_region_grid(canvas, left_ref_dst_rect, m_spx, m_spy, left_ref_crop_rect)
                m_spx2, m_spy2 = cls._micro_grid_spacing_px(
                    state, src_w, micro_crop_rect, micro_meta_dst_rect, ruler_ref_w
                )
                cls._draw_region_grid(canvas, micro_meta_dst_rect, m_spx2, m_spy2, micro_crop_rect)
            elif mode != DisplayMode.PIP:
                m_spx, m_spy = cls._micro_grid_spacing_px(
                    state, src_w, micro_crop_rect, micro_dst_rect, ruler_ref_w
                )
                cls._draw_region_grid(canvas, micro_dst_rect, m_spx, m_spy, micro_crop_rect)

            _draw_pill_label(
                canvas,
                f"Izgara: {state.grid_spacing_mm:.1f} mm",
                (14, ch_out - 16),
                (20, 50, 60),
                (160, 240, 255),
            )

        # Metric Lines & Rectangles
        for p1n, p2n in state.lines_norm:
            p1 = (int(round(p1n[0] * cw_out)), int(round(p1n[1] * ch_out)))
            p2 = (int(round(p2n[0] * cw_out)), int(round(p2n[1] * ch_out)))
            res = MetricRuler.measure_line(p1, p2, state.ruler, ruler_ref_w, state.digital_zoom)
            cv2.line(canvas, p1, p2, (245, 158, 11), 2, cv2.LINE_AA)
            cv2.circle(canvas, p1, 4, (255, 255, 255), -1)
            cv2.circle(canvas, p2, 4, (255, 255, 255), -1)
            mid = ((p1[0] + p2[0]) // 2, (p1[1] + p2[1]) // 2 - 8)
            _draw_pill_label(
                canvas,
                f"{res['mm']:.2f} mm ({res['mil']:.1f} mil)",
                mid,
                (140, 82, 8),
            )

        for p1n, p2n in state.rects_norm:
            p1 = (int(round(p1n[0] * cw_out)), int(round(p1n[1] * ch_out)))
            p2 = (int(round(p2n[0] * cw_out)), int(round(p2n[1] * ch_out)))
            res = MetricRuler.measure_rect(p1, p2, state.ruler, ruler_ref_w, state.digital_zoom)
            cv2.rectangle(canvas, p1, p2, (6, 182, 212), 2, cv2.LINE_AA)
            top_left = (min(p1[0], p2[0]), max(18, min(p1[1], p2[1]) - 6))
            _draw_pill_label(
                canvas,
                f"{res['w_mm']:.2f}x{res['h_mm']:.2f} mm ({res['area_mm2']:.2f} mm2)",
                top_left,
                (14, 116, 144),
            )

        if state.calibration_line_norm is not None:
            p1n, p2n = state.calibration_line_norm
            p1 = (int(round(p1n[0] * cw_out)), int(round(p1n[1] * ch_out)))
            p2 = (int(round(p2n[0] * cw_out)), int(round(p2n[1] * ch_out)))
            cv2.line(canvas, p1, p2, (34, 197, 94), 2, cv2.LINE_AA)
            cv2.circle(canvas, p1, 5, (34, 197, 94), -1)
            cv2.circle(canvas, p2, 5, (34, 197, 94), -1)

        # Temperature telemetry (Min / Max / Hotspots / ROI / Alarm)
        min_c: Optional[float] = None
        max_c: Optional[float] = None
        roi_stats: Optional[dict[str, float]] = None
        is_delta = bool(th_frame.is_delta) if th_frame is not None else False
        raw_rad = bool(th_frame.raw_radiometric) if th_frame is not None else False
        unit = "dT" if is_delta else "C"

        if temp_canvas is not None and not np.all(np.isnan(temp_canvas)):
            min_c = float(np.nanmin(temp_canvas))
            max_c = float(np.nanmax(temp_canvas))

            if state.hotspot_enabled:
                # Find max/min pixel coordinates safely ignoring NaNs
                filled_max = np.where(np.isnan(temp_canvas), -1e9, temp_canvas)
                max_idx = int(np.argmax(filled_max))
                my, mx = divmod(max_idx, cw_out)

                filled_min = np.where(np.isnan(temp_canvas), 1e9, temp_canvas)
                min_idx = int(np.argmin(filled_min))
                ny, nx = divmod(min_idx, cw_out)

                _draw_crosshair(
                    canvas, mx, my, (42, 42, 235), f"MAX {max_c:.1f} {unit}"
                )
                _draw_crosshair(
                    canvas, nx, ny, (225, 130, 30), f"MIN {min_c:.1f} {unit}"
                )

            if state.roi_norm is not None:
                rx0, ry0, rx1, ry1 = state.roi_norm
                px0, py0 = int(round(rx0 * cw_out)), int(round(ry0 * ch_out))
                px1, py1 = int(round(rx1 * cw_out)), int(round(ry1 * ch_out))
                roi_stats = ThermalParser.compute_roi_stats(
                    temp_canvas, px0, py0, px1, py1
                )
                cv2.rectangle(canvas, (px0, py0), (px1, py1), (250, 204, 21), 2)
                if roi_stats is not None:
                    lbl = (
                        f"ROI Min:{roi_stats['min_c']:.1f} "
                        f"Ort:{roi_stats['avg_c']:.1f} "
                        f"Max:{roi_stats['max_c']:.1f} {unit}"
                    )
                    _draw_pill_label(
                        canvas,
                        lbl,
                        (min(px0, px1), max(22, min(py0, py1) - 8)),
                        (30, 35, 42),
                        (250, 204, 21),
                    )

            if state.spot_pins_norm:
                valid_pin_temps: list[float] = []
                for idx, (nx, ny) in enumerate(state.spot_pins_norm, start=1):
                    px = max(0, min(cw_out - 1, int(round(nx * (cw_out - 1)))))
                    py = max(0, min(ch_out - 1, int(round(ny * (ch_out - 1)))))
                    pval = float(temp_canvas[py, px])
                    if np.isnan(pval):
                        plabel = f"P{idx}: -"
                    else:
                        valid_pin_temps.append(pval)
                        plabel = f"P{idx}: {pval:.1f} {unit}"
                    _draw_crosshair(canvas, px, py, (212, 182, 6), plabel)
                if len(valid_pin_temps) >= 2:
                    dt_y = ch_out - 44 if state.grid_enabled else ch_out - 16
                    _draw_pill_label(
                        canvas,
                        f"dT(P2-P1): {valid_pin_temps[1] - valid_pin_temps[0]:+.1f} {unit}",
                        (14, dt_y),
                        (20, 45, 58),
                        (103, 232, 249),
                    )
        elif th_frame is not None and th_frame.temp_c is not None:
            min_c = th_frame.min_c
            max_c = th_frame.max_c

        if (
            state.colorbar_enabled
            and mode
            in (
                DisplayMode.OVERLAY,
                DisplayMode.SPLIT_SCREEN,
                DisplayMode.PIP,
                DisplayMode.THERMAL_ONLY,
            )
            and th_frame is not None
            and th_frame.temp_c is not None
            and cw_out >= 420
            and ch_out >= 280
        ):
            if (
                state.span_lock_enabled
                and not is_delta
                and state.span_max_c > state.span_min_c
            ):
                cb_min, cb_max = float(state.span_min_c), float(state.span_max_c)
            else:
                cb_min, cb_max = min_c, max_c
            if cb_min is not None and cb_max is not None:
                _draw_colorbar(canvas, state.palette, cb_min, cb_max, unit)

        # Precision Center / Pinned Target Reticle (TBK R-2201 style)
        target_temp_c: Optional[float] = None
        reticle_canvas_px: Optional[tuple[int, int]] = None
        th_temp_mat = th_frame.temp_c if th_frame is not None else None
        th_mat_h, th_mat_w = th_temp_mat.shape[:2] if th_temp_mat is not None else (0, 0)
        tick_px = (
            MetricRuler.grid_spacing_px(1.0, state.ruler, ruler_ref_w, state.digital_zoom)
            if state.ruler.px_per_mm > 0
            else None
        )
        sx_pin = float(np.clip(state.reticle_pos_norm[0], 0.0, 1.0))
        sy_pin = float(np.clip(state.reticle_pos_norm[1], 0.0, 1.0))
        sample_sz = int(max(1, state.reticle_sample_size))

        if mode == DisplayMode.SPLIT_SCREEN:
            mx0, mx1 = split_micro_bounds
            tx0, tx1 = split_therm_bounds
            if not state.reticle_pinned:
                lx = (mx0 + mx1) // 2
                ly = ch_out // 2
                if split_th_rect is not None:
                    rx_th = split_th_rect[0] + split_th_rect[2] // 2
                    ry_th = split_th_rect[1] + split_th_rect[3] // 2
                else:
                    rx_th, ry_th = (tx0 + tx1) // 2, ch_out // 2
                target_temp_c = _sample_temp_at(temp_canvas, rx_th, ry_th, sample_sz)
            else:
                if micro_crop_rect is not None and micro_dst_rect is not None:
                    lx, ly = _map_src_norm_to_canvas(
                        sx_pin, sy_pin, src_w, src_h, micro_crop_rect, micro_dst_rect
                    )
                else:
                    lx, ly = (mx0 + mx1) // 2, ch_out // 2
                rx_th, ry_th = (tx0 + tx1) // 2, ch_out // 2
                if th_temp_mat is not None:
                    tpt = _project_micro_norm_to_thermal_px(
                        th_mat_w, th_mat_h, src_w, src_h, state.alignment, sx_pin, sy_pin
                    )
                    if tpt is not None:
                        target_temp_c = _sample_temp_at(
                            th_temp_mat, int(round(tpt[0])), int(round(tpt[1])), sample_sz
                        )
                        if th_crop_rect is not None and split_th_rect is not None:
                            rx_th, ry_th = _map_src_norm_to_canvas(
                                tpt[0] / float(max(1, th_mat_w)),
                                tpt[1] / float(max(1, th_mat_h)),
                                th_mat_w,
                                th_mat_h,
                                th_crop_rect,
                                split_th_rect,
                            )
            reticle_canvas_px = (lx, ly)
            if state.reticle_enabled:
                if mx0 <= lx < mx1 and 0 <= ly < ch_out:
                    _draw_precision_reticle(
                        canvas,
                        lx,
                        ly,
                        tick_px,
                        target_temp_c,
                        unit,
                        state.reticle_pinned,
                        show_badge=(split_th_rect is None),
                    )
                if split_th_rect is not None and tx0 <= rx_th < tx1 and 0 <= ry_th < ch_out:
                    _draw_precision_reticle(
                        canvas,
                        rx_th,
                        ry_th,
                        None,
                        target_temp_c,
                        unit,
                        state.reticle_pinned,
                        show_badge=True,
                    )

        elif mode == DisplayMode.THERMAL_ONLY or (mode == DisplayMode.PIP and swap_panels):
            if not state.reticle_pinned:
                rx, ry = cw_out // 2, ch_out // 2
                target_temp_c = _sample_temp_at(temp_canvas, rx, ry, sample_sz)
            else:
                rx, ry = cw_out // 2, ch_out // 2
                if th_temp_mat is not None:
                    tpt = _project_micro_norm_to_thermal_px(
                        th_mat_w, th_mat_h, src_w, src_h, state.alignment, sx_pin, sy_pin
                    )
                    if tpt is not None:
                        target_temp_c = _sample_temp_at(
                            th_temp_mat, int(round(tpt[0])), int(round(tpt[1])), sample_sz
                        )
                        if th_crop_rect is not None and th_dst_rect is not None:
                            rx, ry = _map_src_norm_to_canvas(
                                tpt[0] / float(max(1, th_mat_w)),
                                tpt[1] / float(max(1, th_mat_h)),
                                th_mat_w,
                                th_mat_h,
                                th_crop_rect,
                                th_dst_rect,
                            )
            reticle_canvas_px = (rx, ry)
            if state.reticle_enabled and 0 <= rx < cw_out and 0 <= ry < ch_out:
                _draw_precision_reticle(
                    canvas,
                    rx,
                    ry,
                    None,
                    target_temp_c,
                    unit,
                    state.reticle_pinned,
                    show_badge=True,
                )

        else:
            offset_x = (cw_out // 2) if mode == DisplayMode.SPLIT_FREEZE else 0
            if not state.reticle_pinned:
                rx = (
                    (cw_out // 2) + (cw_out - (cw_out // 2)) // 2
                    if mode == DisplayMode.SPLIT_FREEZE
                    else cw_out // 2
                )
                ry = ch_out // 2
                if micro_crop_rect is not None and micro_dst_rect is not None:
                    src_target = _map_canvas_to_src_norm(
                        rx, ry, src_w, src_h, micro_crop_rect, micro_dst_rect, offset_x=offset_x
                    )
                else:
                    src_target = (0.5, 0.5)
            else:
                src_target = (sx_pin, sy_pin)
                if micro_crop_rect is not None and micro_dst_rect is not None:
                    rx, ry = _map_src_norm_to_canvas(
                        sx_pin,
                        sy_pin,
                        src_w,
                        src_h,
                        micro_crop_rect,
                        micro_dst_rect,
                        offset_x=offset_x,
                    )
                else:
                    rx, ry = cw_out // 2, ch_out // 2

            if mode == DisplayMode.OVERLAY:
                target_temp_c = _sample_temp_at(temp_canvas, rx, ry, sample_sz)
            elif mode == DisplayMode.PIP and pip_rect_px is not None:
                px, py, pw, ph = pip_rect_px
                if px <= rx < px + pw and py <= ry < py + ph:
                    target_temp_c = _sample_temp_at(temp_canvas, rx, ry, sample_sz)

            if target_temp_c is None and th_temp_mat is not None:
                tpt = _project_micro_norm_to_thermal_px(
                    th_mat_w,
                    th_mat_h,
                    src_w,
                    src_h,
                    state.alignment,
                    src_target[0],
                    src_target[1],
                )
                if tpt is not None:
                    target_temp_c = _sample_temp_at(
                        th_temp_mat, int(round(tpt[0])), int(round(tpt[1])), sample_sz
                    )

            reticle_canvas_px = (rx, ry)
            if state.reticle_enabled and 0 <= rx < cw_out and 0 <= ry < ch_out:
                _draw_precision_reticle(
                    canvas,
                    rx,
                    ry,
                    tick_px,
                    target_temp_c,
                    unit,
                    state.reticle_pinned,
                    show_badge=True,
                )

        # Peak Hold badge
        if (
            state.peak_hold_enabled
            and th_frame is not None
            and not th_frame.is_delta
            and mode
            in (
                DisplayMode.OVERLAY,
                DisplayMode.SPLIT_SCREEN,
                DisplayMode.PIP,
                DisplayMode.THERMAL_ONLY,
            )
        ):
            pk_lbl = (
                "TEPE TUT (SONSUZ)"
                if state.peak_hold_decay_sec <= 0
                else f"TEPE TUT ({int(round(state.peak_hold_decay_sec))}s)"
            )
            _draw_pill_label(canvas, pk_lbl, (14, 56), (15, 53, 120), (255, 255, 255))

        # Alarm Border
        alarm_active = bool(
            state.alarm_enabled
            and max_c is not None
            and not is_delta
            and max_c >= state.alarm_threshold_c
        )
        if alarm_active:
            cv2.rectangle(canvas, (2, 2), (cw_out - 3, ch_out - 3), (45, 45, 240), 5)
            _draw_pill_label(
                canvas,
                f"SICAKLIK ALARMI! {max_c:.1f} C >= {state.alarm_threshold_c:.1f} C",
                (cw_out // 2 - 140, 28),
                (35, 35, 210),
                (255, 255, 255),
                0.58,
            )

        return CompositeMeta(
            canvas_w=cw_out,
            canvas_h=ch_out,
            display_mode=mode,
            micro_src_w=src_w,
            micro_src_h=src_h,
            digital_zoom=state.digital_zoom,
            raw_radiometric=raw_rad,
            is_delta=is_delta,
            min_c=min_c,
            max_c=max_c,
            roi_stats=roi_stats,
            alarm_active=alarm_active,
            pip_rect_px=pip_rect_px,
            homography_handles_px=homography_handles_px,
            temp_map_canvas=temp_canvas,
            composed_bgr=canvas,
            target_temp_c=target_temp_c,
            reticle_canvas_px=reticle_canvas_px,
            thermal_dst_rect=th_dst_rect,
            thermal_zoom=state.thermal_zoom,
            micro_dst_rect=micro_meta_dst_rect,
            swap_panels=swap_panels,
            split_ratio=split_ratio,
            split_divider_x=split_divider_x,
            panel_drag_handles=panel_drag_handles,
        )


class CompositorThread(QThread):
    """Pulls latest microscope & thermal frames and emits ready-to-paint QImages."""

    frame_composed = Signal(QImage, object)  # QImage (RGB888), CompositeMeta

    def __init__(self, micro_thread, thermal_thread, parent=None) -> None:
        super().__init__(parent)
        self._micro = micro_thread
        self._thermal = thermal_thread
        self._lock = threading.Lock()
        self._running = True
        self._sleeping = False
        self._frozen = False
        self._canvas_size = (1280, 720)
        self._state = CompositeState()
        self._frozen_micro_bgr: Optional[np.ndarray] = None
        self._frozen_raw_thermal: Optional[np.ndarray] = None
        self._frozen_ref_board_bgr: Optional[np.ndarray] = None
        self._baseline_temp_c: Optional[np.ndarray] = None
        self._latest_meta: Optional[CompositeMeta] = None
        self._peak_tracker = PeakHoldTracker()
        self._prev_peak_enabled = False

    def reset_peak_hold(self) -> None:
        with self._lock:
            self._peak_tracker.reset()

    def set_canvas_size(self, w: int, h: int) -> None:
        with self._lock:
            self._canvas_size = (max(320, int(w)), max(240, int(h)))

    def update_state(self, state: CompositeState) -> None:
        with self._lock:
            self._state = state

    def set_sleeping(self, sleeping: bool) -> None:
        with self._lock:
            self._sleeping = bool(sleeping)

    def set_frozen(self, frozen: bool) -> None:
        with self._lock:
            self._frozen = bool(frozen)
            if frozen:
                m, _, _ = self._micro.get_latest_frame()
                t, _ = self._thermal.get_latest_raw()
                self._frozen_micro_bgr = m.copy() if m is not None else None
                self._frozen_raw_thermal = t.copy() if t is not None else None

    def capture_split_freeze_reference(self) -> bool:
        m, _, _ = self._micro.get_latest_frame()
        if m is None:
            return False
        with self._lock:
            self._frozen_ref_board_bgr = m.copy()
        return True

    def capture_delta_baseline(self) -> bool:
        raw, _ = self._thermal.get_latest_raw()
        if raw is None:
            return False
        with self._lock:
            st = self._state
        parsed = ThermalParser.parse_frame(
            raw,
            emissivity=st.emissivity,
            ambient_c=st.ambient_c,
            offset_c=st.offset_c,
        )
        if parsed.temp_c is None:
            return False
        with self._lock:
            self._baseline_temp_c = parsed.temp_c.copy()
        return True

    def clear_delta_baseline(self) -> None:
        with self._lock:
            self._baseline_temp_c = None

    def get_latest_meta(self) -> Optional[CompositeMeta]:
        with self._lock:
            return self._latest_meta

    def render_full_res_snapshot(self) -> Optional[CompositeMeta]:
        """Render a high-resolution snapshot using current microscope source resolution."""
        m, _, _ = self._micro.get_latest_frame()
        t, _ = self._thermal.get_latest_raw()
        with self._lock:
            if self._frozen and self._frozen_micro_bgr is not None:
                m = self._frozen_micro_bgr
                t = self._frozen_raw_thermal
            st = self._state
            ref = self._frozen_ref_board_bgr
            base = self._baseline_temp_c
            canvas_sz = self._canvas_size
        if m is None and t is None:
            return None
        if m is not None:
            sh, sw = m.shape[:2]
            # Cap snapshot render width at 1920 for split modes or full source up to 4K
            target = (sw, sh)
        else:
            target = canvas_sz
        return CompositorEngine.compose(
            m,
            t,
            st,
            target,
            ref,
            base,
            peak_hold_temp_c=self._peak_tracker.current(),
        )

    def stop(self) -> None:
        self._running = False
        self.wait(2500)

    def run(self) -> None:
        while self._running:
            t0 = time.perf_counter()
            with self._lock:
                sleeping = self._sleeping
                frozen = self._frozen
                canvas_size = self._canvas_size
                state = self._state
                ref_board = self._frozen_ref_board_bgr
                baseline = self._baseline_temp_c
                f_micro = self._frozen_micro_bgr
                f_therm = self._frozen_raw_thermal

            if sleeping:
                self.msleep(120)
                continue

            if frozen and f_micro is not None:
                micro_bgr = f_micro
                raw_thermal = f_therm
                micro_disc = ""
                therm_disc = ""
            else:
                micro_bgr, _, _ = self._micro.get_latest_frame()
                raw_thermal, _ = self._thermal.get_latest_raw()
                micro_disc = (
                    "" if self._micro.is_connected() else self._micro.get_connection_message()
                )
                therm_disc = (
                    "" if self._thermal.is_connected() else self._thermal.get_connection_message()
                )
                if micro_bgr is None and not micro_disc:
                    micro_disc = WAITING_MESSAGE
                if raw_thermal is None and not therm_disc:
                    therm_disc = WAITING_MESSAGE

            state.micro_disconnected_msg = micro_disc
            state.thermal_disconnected_msg = therm_disc

            if not state.peak_hold_enabled and self._prev_peak_enabled:
                self._peak_tracker.reset()
            self._prev_peak_enabled = bool(state.peak_hold_enabled)

            if frozen:
                meta = CompositorEngine.compose(
                    micro_bgr,
                    raw_thermal,
                    state,
                    canvas_size,
                    frozen_ref_bgr=ref_board,
                    baseline_temp_c=baseline,
                    peak_hold_temp_c=self._peak_tracker.current(),
                )
            else:
                meta = CompositorEngine.compose(
                    micro_bgr,
                    raw_thermal,
                    state,
                    canvas_size,
                    frozen_ref_bgr=ref_board,
                    baseline_temp_c=baseline,
                    peak_hold_tracker=self._peak_tracker,
                )
            with self._lock:
                self._latest_meta = meta

            rgb = cv2.cvtColor(meta.composed_bgr, cv2.COLOR_BGR2RGB)
            h, w, ch = rgb.shape
            qimg = QImage(rgb.data, w, h, ch * w, QImage.Format.Format_RGB888).copy()
            self.frame_composed.emit(qimg, meta)

            dt = time.perf_counter() - t0
            sleep_ms = max(4, int(((1.0 / 35.0) - dt) * 1000))
            self.msleep(sleep_ms)
