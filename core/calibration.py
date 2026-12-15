"""Thermal-Optical alignment (5-DOF affine & 4-point homography) and metric mm ruler."""

from __future__ import annotations

import math
from typing import Sequence

import cv2
import numpy as np

from core.config_manager import AlignmentProfile, RulerProfile


class ThermalAligner:
    """Warps 4:3 thermal frames into 16:9 microscope space preserving aspect ratio."""

    @staticmethod
    def _aspect_fit_matrix(src_w: int, src_h: int, dst_w: int, dst_h: int) -> np.ndarray:
        """Return 3x3 matrix mapping src (src_w x src_h) aspect-preserved into dst center."""
        scale = min(dst_w / float(src_w), dst_h / float(src_h))
        fit_w = src_w * scale
        fit_h = src_h * scale
        tx = (dst_w - fit_w) * 0.5
        ty = (dst_h - fit_h) * 0.5
        return np.array(
            [
                [scale, 0.0, tx],
                [0.0, scale, ty],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )

    @classmethod
    def compute_transform_matrix(
        cls,
        src_w: int,
        src_h: int,
        dst_w: int,
        dst_h: int,
        profile: AlignmentProfile,
    ) -> np.ndarray:
        """Compute 3x3 homography matrix from thermal coords to microscope canvas coords."""
        if profile.mode == "homography" and len(profile.homography_dst_norm) == 4:
            src_pts = np.array(
                [[0.0, 0.0], [src_w, 0.0], [src_w, src_h], [0.0, src_h]],
                dtype=np.float32,
            )
            dst_pts = np.array(
                [[p[0] * dst_w, p[1] * dst_h] for p in profile.homography_dst_norm],
                dtype=np.float32,
            )
            return cv2.getPerspectiveTransform(src_pts, dst_pts).astype(np.float64)

        # 5-DOF Affine (flip -> aspect-fit -> center-scale-rotate -> translate)
        flip_m = np.eye(3, dtype=np.float64)
        if profile.flip_h:
            flip_m[0, 0] = -1.0
            flip_m[0, 2] = float(src_w)
        if profile.flip_v:
            flip_m[1, 1] = -1.0
            flip_m[1, 2] = float(src_h)

        fit_m = cls._aspect_fit_matrix(src_w, src_h, dst_w, dst_h)

        cx = dst_w * 0.5
        cy = dst_h * 0.5
        rot_2x3 = cv2.getRotationMatrix2D(
            (cx, cy), -float(profile.rotation_deg), float(profile.scale)
        )
        rot_m = np.vstack([rot_2x3, [0.0, 0.0, 1.0]])

        trans_m = np.array(
            [
                [1.0, 0.0, float(profile.offset_x)],
                [0.0, 1.0, float(profile.offset_y)],
                [0.0, 0.0, 1.0],
            ],
            dtype=np.float64,
        )

        return trans_m @ rot_m @ fit_m @ flip_m

    @classmethod
    def warp_to_microscope(
        cls,
        thermal_img: np.ndarray,
        dst_w: int,
        dst_h: int,
        profile: AlignmentProfile,
        border_value: float | tuple[int, int, int] = (0, 0, 0),
    ) -> np.ndarray:
        """Warp BGR, float32 temperature, or float32 alpha array into microscope space."""
        src_h, src_w = thermal_img.shape[:2]
        mat = cls.compute_transform_matrix(src_w, src_h, dst_w, dst_h, profile)
        is_float = thermal_img.dtype == np.float32 or thermal_img.dtype == np.float64
        if is_float and math.isnan(float(border_value) if not isinstance(border_value, tuple) else 0.0):
            # warpPerspective with NaN borderValue ensures out-of-bounds areas never read as 0°C
            return cv2.warpPerspective(
                thermal_img.astype(np.float32),
                mat,
                (dst_w, dst_h),
                flags=cv2.INTER_NEAREST,
                borderMode=cv2.BORDER_CONSTANT,
                borderValue=float("nan"),
            )
        return cv2.warpPerspective(
            thermal_img,
            mat,
            (dst_w, dst_h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=border_value,
        )


class MetricRuler:
    """Resolution- and digital-zoom-independent mm / mil calibration and measurement."""

    MM_TO_MIL = 39.37007874

    @staticmethod
    def effective_px_per_mm(
        profile: RulerProfile, current_frame_w: int, digital_zoom: float = 1.0
    ) -> float:
        """Scale calibrated px/mm by resolution ratio and current digital zoom."""
        base_w = max(1, int(profile.calibrated_width))
        res_ratio = float(current_frame_w) / float(base_w)
        return max(0.01, float(profile.px_per_mm) * res_ratio * float(digital_zoom))

    @staticmethod
    def calibrate_from_two_points(
        p1: Sequence[float],
        p2: Sequence[float],
        real_mm: float,
        profile: RulerProfile,
        current_frame_w: int,
        current_frame_h: int,
        digital_zoom: float = 1.0,
    ) -> float:
        """Compute and update profile.px_per_mm normalized to current_frame_w @ 1.0x zoom."""
        if real_mm <= 0:
            raise ValueError("Gerçek uzunluk 0'dan büyük olmalıdır.")
        dist_px = math.hypot(float(p2[0]) - float(p1[0]), float(p2[1]) - float(p1[1]))
        if dist_px <= 1.0:
            raise ValueError("Kalibrasyon çizgisi çok kısa.")
        zoom = max(0.1, float(digital_zoom))
        base_px_per_mm = dist_px / (float(real_mm) * zoom)
        profile.px_per_mm = base_px_per_mm
        profile.calibrated_width = int(current_frame_w)
        profile.calibrated_height = int(current_frame_h)
        return base_px_per_mm

    @classmethod
    def measure_line(
        cls,
        p1: Sequence[float],
        p2: Sequence[float],
        profile: RulerProfile,
        current_frame_w: int,
        digital_zoom: float = 1.0,
    ) -> dict[str, float]:
        px_dist = math.hypot(float(p2[0]) - float(p1[0]), float(p2[1]) - float(p1[1]))
        px_mm = cls.effective_px_per_mm(profile, current_frame_w, digital_zoom)
        mm_val = px_dist / px_mm
        return {
            "px": px_dist,
            "mm": mm_val,
            "mil": mm_val * cls.MM_TO_MIL,
        }

    @classmethod
    def measure_rect(
        cls,
        p1: Sequence[float],
        p2: Sequence[float],
        profile: RulerProfile,
        current_frame_w: int,
        digital_zoom: float = 1.0,
    ) -> dict[str, float]:
        px_w = abs(float(p2[0]) - float(p1[0]))
        px_h = abs(float(p2[1]) - float(p1[1]))
        px_mm = cls.effective_px_per_mm(profile, current_frame_w, digital_zoom)
        w_mm = px_w / px_mm
        h_mm = px_h / px_mm
        return {
            "w_mm": w_mm,
            "h_mm": h_mm,
            "area_mm2": w_mm * h_mm,
            "w_mil": w_mm * cls.MM_TO_MIL,
            "h_mil": h_mm * cls.MM_TO_MIL,
        }

    @classmethod
    def grid_spacing_px(
        cls,
        spacing_mm: float,
        profile: RulerProfile,
        current_frame_w: int,
        digital_zoom: float = 1.0,
    ) -> float:
        return float(spacing_mm) * cls.effective_px_per_mm(
            profile, current_frame_w, digital_zoom
        )
