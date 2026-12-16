"""InfiRay P2 Pro Y16/YUY2 parser, radiometric math, ΔT, isotherms, and thermal palettes."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import cv2
import numpy as np

PALETTE_NAMES: list[str] = [
    "Ironbow",
    "Rainbow",
    "White Hot",
    "Black Hot",
    "Lava",
]


def _build_gradient_lut(stops: list[tuple[int, tuple[int, int, int]]]) -> np.ndarray:
    """Build a smooth 256x1x3 uint8 BGR LUT from (pos, (R, G, B)) stops."""
    lut = np.zeros((256, 1, 3), dtype=np.uint8)
    for idx in range(len(stops) - 1):
        p0, rgb0 = stops[idx]
        p1, rgb1 = stops[idx + 1]
        if p1 <= p0:
            continue
        for pos in range(p0, p1 + 1):
            t = (pos - p0) / float(p1 - p0)
            r = int(round(rgb0[0] + t * (rgb1[0] - rgb0[0])))
            g = int(round(rgb0[1] + t * (rgb1[1] - rgb0[1])))
            b = int(round(rgb0[2] + t * (rgb1[2] - rgb0[2])))
            lut[pos, 0] = (b, g, r)  # BGR
    return lut


_PALETTE_LUTS: dict[str, np.ndarray] = {
    "Ironbow": _build_gradient_lut(
        [
            (0, (8, 4, 24)),
            (48, (58, 10, 112)),
            (105, (148, 22, 132)),
            (160, (226, 78, 38)),
            (215, (250, 188, 35)),
            (255, (255, 255, 245)),
        ]
    ),
    "Lava": _build_gradient_lut(
        [
            (0, (12, 12, 18)),
            (64, (84, 16, 20)),
            (128, (186, 38, 12)),
            (196, (245, 138, 18)),
            (236, (255, 232, 112)),
            (255, (255, 255, 255)),
        ]
    ),
    "White Hot": _build_gradient_lut([(0, (0, 0, 0)), (255, (255, 255, 255))]),
    "Black Hot": _build_gradient_lut([(0, (255, 255, 255)), (255, (0, 0, 0))]),
    "Rainbow": _build_gradient_lut(
        [
            (0, (18, 24, 128)),
            (64, (0, 175, 255)),
            (128, (32, 215, 84)),
            (192, (255, 205, 16)),
            (255, (245, 36, 24)),
        ]
    ),
}


@dataclass
class ThermalFrame:
    preview_bgr: np.ndarray
    temp_c: Optional[np.ndarray]
    raw_radiometric: bool
    min_c: float
    max_c: float
    min_pos: tuple[int, int]  # (x, y) in thermal frame coords
    max_pos: tuple[int, int]  # (x, y) in thermal frame coords
    is_delta: bool = False


class ThermalParser:
    """Parses InfiRay P2 Pro 256x384 dual-layer frames and standard UVC fallbacks."""

    P2_WIDTH = 256
    P2_HALF_HEIGHT = 192
    P2_TOTAL_HEIGHT = 384

    @classmethod
    def is_radiometric_raw(cls, raw_frame: Optional[np.ndarray]) -> bool:
        """Return True when raw_frame carries 16-bit P2 Pro radiometric data."""
        if raw_frame is None or raw_frame.size == 0:
            return False
        if (
            raw_frame.dtype == np.uint8
            and raw_frame.size == cls.P2_TOTAL_HEIGHT * cls.P2_WIDTH * 2
        ):
            return True
        if (
            raw_frame.dtype == np.uint16
            and raw_frame.ndim == 2
            and raw_frame.shape == (cls.P2_TOTAL_HEIGHT, cls.P2_WIDTH)
        ):
            return True
        return False

    @staticmethod
    def _decode_yuy2_preview(top_yuy2: np.ndarray) -> np.ndarray:
        try:
            if top_yuy2.ndim == 3 and top_yuy2.shape == (192, 256, 2):
                return cv2.cvtColor(top_yuy2, cv2.COLOR_YUV2BGR_YUY2)
        except cv2.error:
            pass
        if top_yuy2.ndim == 3 and top_yuy2.shape[2] >= 1:
            return cv2.cvtColor(top_yuy2[:, :, 0], cv2.COLOR_GRAY2BGR)
        return cv2.cvtColor(top_yuy2.astype(np.uint8), cv2.COLOR_GRAY2BGR)

    @staticmethod
    def _apply_radiometric_math(
        raw_u16: np.ndarray,
        emissivity: float,
        ambient_c: float,
        offset_c: float,
    ) -> np.ndarray:
        # Base InfiRay P2 Pro conversion: T_K = raw / 64.0
        t_app_k = raw_u16.astype(np.float32) / 64.0
        eps = float(np.clip(emissivity, 0.10, 1.00))

        if eps < 0.9999:
            t_amb_k = float(ambient_c) + 273.15
            # Stefan-Boltzmann reflected ambient correction:
            # T_obj^4 = (T_app^4 - (1 - eps) * T_amb^4) / eps
            t4 = (np.power(t_app_k, 4) - (1.0 - eps) * (t_amb_k**4)) / eps
            t4 = np.maximum(t4, 1.0)
            t_obj_k = np.power(t4, 0.25)
        else:
            t_obj_k = t_app_k

        return (t_obj_k - 273.15) + float(offset_c)

    @classmethod
    def parse_frame(
        cls,
        raw_frame: np.ndarray,
        emissivity: float = 0.95,
        ambient_c: float = 24.0,
        offset_c: float = 0.0,
        baseline_temp_c: Optional[np.ndarray] = None,
    ) -> ThermalFrame:
        """Extract preview and radiometric °C matrix from P2 Pro or fallback UVC frame."""
        if raw_frame is None or raw_frame.size == 0:
            blank = np.zeros((cls.P2_HALF_HEIGHT, cls.P2_WIDTH, 3), dtype=np.uint8)
            return ThermalFrame(blank, None, False, 0.0, 0.0, (0, 0), (0, 0), False)

        # Case 1: Flat or reshaped raw YUY2+Y16 buffer (196608 uint8 bytes) from CONVERT_RGB=0
        if (
            raw_frame.dtype == np.uint8
            and raw_frame.size == cls.P2_TOTAL_HEIGHT * cls.P2_WIDTH * 2
            and raw_frame.shape != (cls.P2_TOTAL_HEIGHT, cls.P2_WIDTH, 2)
        ):
            raw_frame = raw_frame.reshape(cls.P2_TOTAL_HEIGHT, cls.P2_WIDTH, 2)

        # Case 2: Standard P2 Pro dual-layer (384, 256, 2) uint8
        if (
            raw_frame.ndim == 3
            and raw_frame.shape == (cls.P2_TOTAL_HEIGHT, cls.P2_WIDTH, 2)
            and raw_frame.dtype == np.uint8
        ):
            top = raw_frame[: cls.P2_HALF_HEIGHT]
            bottom = raw_frame[cls.P2_HALF_HEIGHT :]
            # Little-endian uint16 view (safe even if non-contiguous via ascontiguousarray)
            bottom_c = np.ascontiguousarray(bottom)
            raw_u16 = bottom_c.view("<u2").reshape(cls.P2_HALF_HEIGHT, cls.P2_WIDTH)
            preview = cls._decode_yuy2_preview(top)
            return cls._finalize_radiometric(
                preview, raw_u16, emissivity, ambient_c, offset_c, baseline_temp_c
            )

        # Case 3: Direct uint16 (384, 256)
        if (
            raw_frame.ndim == 2
            and raw_frame.shape == (cls.P2_TOTAL_HEIGHT, cls.P2_WIDTH)
            and raw_frame.dtype == np.uint16
        ):
            top_u16 = raw_frame[: cls.P2_HALF_HEIGHT]
            raw_u16 = raw_frame[cls.P2_HALF_HEIGHT :]
            top_8 = np.clip(top_u16 >> 8, 0, 255).astype(np.uint8)
            preview = cv2.cvtColor(top_8, cv2.COLOR_GRAY2BGR)
            return cls._finalize_radiometric(
                preview, raw_u16, emissivity, ambient_c, offset_c, baseline_temp_c
            )

        # Case 4: BGR (384, 256, 3) fallback if driver ignored CONVERT_RGB=0
        if (
            raw_frame.ndim == 3
            and raw_frame.shape == (cls.P2_TOTAL_HEIGHT, cls.P2_WIDTH, 3)
            and raw_frame.dtype == np.uint8
        ):
            top_bgr = raw_frame[: cls.P2_HALF_HEIGHT]
            return ThermalFrame(
                preview_bgr=top_bgr.copy(),
                temp_c=None,
                raw_radiometric=False,
                min_c=0.0,
                max_c=0.0,
                min_pos=(0, 0),
                max_pos=(0, 0),
                is_delta=False,
            )

        # Case 5: Standard UVC camera (any resolution, grayscale or BGR)
        if raw_frame.ndim == 2:
            preview_bgr = cv2.cvtColor(
                np.clip(raw_frame, 0, 255).astype(np.uint8), cv2.COLOR_GRAY2BGR
            )
        elif raw_frame.ndim == 3 and raw_frame.shape[2] == 2:
            preview_bgr = cv2.cvtColor(raw_frame, cv2.COLOR_YUV2BGR_YUY2)
        elif raw_frame.ndim == 3 and raw_frame.shape[2] >= 3:
            preview_bgr = raw_frame[:, :, :3].copy()
        else:
            preview_bgr = np.zeros((cls.P2_HALF_HEIGHT, cls.P2_WIDTH, 3), dtype=np.uint8)

        return ThermalFrame(
            preview_bgr=preview_bgr,
            temp_c=None,
            raw_radiometric=False,
            min_c=0.0,
            max_c=0.0,
            min_pos=(0, 0),
            max_pos=(0, 0),
            is_delta=False,
        )

    @classmethod
    def _finalize_radiometric(
        cls,
        preview_bgr: np.ndarray,
        raw_u16: np.ndarray,
        emissivity: float,
        ambient_c: float,
        offset_c: float,
        baseline_temp_c: Optional[np.ndarray],
    ) -> ThermalFrame:
        temp_c = cls._apply_radiometric_math(raw_u16, emissivity, ambient_c, offset_c)
        is_delta = False
        if (
            baseline_temp_c is not None
            and baseline_temp_c.shape == temp_c.shape
        ):
            temp_c = temp_c - baseline_temp_c
            is_delta = True

        min_val, max_val, min_loc, max_loc = cv2.minMaxLoc(temp_c)
        return ThermalFrame(
            preview_bgr=preview_bgr,
            temp_c=temp_c,
            raw_radiometric=True,
            min_c=float(min_val),
            max_c=float(max_val),
            min_pos=(int(min_loc[0]), int(min_loc[1])),
            max_pos=(int(max_loc[0]), int(max_loc[1])),
            is_delta=is_delta,
        )

    @staticmethod
    def get_palette_lut(palette_name: str) -> np.ndarray:
        """Return 256x1x3 uint8 BGR LUT for the requested palette name."""
        return _PALETTE_LUTS.get(palette_name, _PALETTE_LUTS["Ironbow"])

    @staticmethod
    def render_colormap(
        temp_c: Optional[np.ndarray],
        preview_bgr: np.ndarray,
        palette_name: str = "Ironbow",
        isotherm_enabled: bool = False,
        isotherm_threshold_c: float = 45.0,
        manual_range: Optional[tuple[float, float]] = None,
    ) -> tuple[np.ndarray, Optional[np.ndarray]]:
        """Render colorized thermal BGR image and optional float32 isotherm alpha [0..1]."""
        lut = _PALETTE_LUTS.get(palette_name, _PALETTE_LUTS["Ironbow"])

        if temp_c is None:
            gray = cv2.cvtColor(preview_bgr, cv2.COLOR_BGR2GRAY)
            colored = cv2.LUT(cv2.cvtColor(gray, cv2.COLOR_GRAY2BGR), lut)
            return colored, None

        if manual_range is not None and manual_range[1] > manual_range[0]:
            t_min, t_max = float(manual_range[0]), float(manual_range[1])
        else:
            t_min = float(np.nanmin(temp_c))
            t_max = float(np.nanmax(temp_c))
        span = max(t_max - t_min, 0.5)
        norm = np.clip((temp_c - t_min) / span * 255.0, 0.0, 255.0).astype(np.uint8)
        colored = cv2.LUT(cv2.cvtColor(norm, cv2.COLOR_GRAY2BGR), lut)

        alpha_mask: Optional[np.ndarray] = None
        if isotherm_enabled:
            # Smooth 2°C ramp above threshold so edges look crisp without jagged aliasing
            ramp = np.clip((temp_c - float(isotherm_threshold_c)) / 2.0, 0.0, 1.0).astype(
                np.float32
            )
            alpha_mask = ramp

        return colored, alpha_mask

    @staticmethod
    def compute_roi_stats(
        temp_map: Optional[np.ndarray], x0: int, y0: int, x1: int, y1: int
    ) -> Optional[dict[str, float]]:
        """Compute min, max, and average temperature inside a rectangle, ignoring NaNs."""
        if temp_map is None or temp_map.size == 0:
            return None
        h, w = temp_map.shape[:2]
        xa, xb = max(0, min(x0, x1)), min(w, max(x0, x1))
        ya, yb = max(0, min(y0, y1)), min(h, max(y0, y1))
        if xb <= xa or yb <= ya:
            return None
        patch = temp_map[ya:yb, xa:xb]
        valid = patch[~np.isnan(patch)]
        if valid.size == 0:
            return None
        return {
            "min_c": float(np.min(valid)),
            "max_c": float(np.max(valid)),
            "avg_c": float(np.mean(valid)),
        }
