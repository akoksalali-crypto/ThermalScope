"""Unit tests for ThermalAligner (affine/homography) and MetricRuler."""

import math
import numpy as np
import pytest

from core.calibration import MetricRuler, ThermalAligner
from core.config_manager import AlignmentProfile, RulerProfile


def test_thermal_aligner_preserves_aspect_and_nan_borders():
    temp = np.full((192, 256), 42.0, dtype=np.float32)
    prof = AlignmentProfile(mode="affine", scale=1.0, offset_x=0.0, offset_y=0.0)
    warped = ThermalAligner.warp_to_microscope(
        temp, 1920, 1080, prof, border_value=float("nan")
    )
    assert warped.shape == (1080, 1920)
    # 4:3 inside 16:9 leaves sidebars at x=0..239 and x=1680..1919 as NaN
    assert math.isnan(float(warped[540, 20]))
    assert math.isnan(float(warped[540, 1900]))
    assert float(warped[540, 960]) == pytest.approx(42.0)


def test_thermal_aligner_homography_mode():
    temp = np.full((192, 256), 55.0, dtype=np.float32)
    prof = AlignmentProfile(
        mode="homography",
        homography_dst_norm=[[0.2, 0.1], [0.8, 0.1], [0.85, 0.9], [0.15, 0.9]],
    )
    warped = ThermalAligner.warp_to_microscope(
        temp, 1000, 500, prof, border_value=float("nan")
    )
    assert math.isnan(float(warped[10, 10]))
    assert float(warped[250, 500]) == pytest.approx(55.0)


def test_metric_ruler_calibration_resolution_and_zoom_scaling():
    prof = RulerProfile(name="Test", px_per_mm=50.0, calibrated_width=1920, calibrated_height=1080)

    # Calibrate 400 px = 5 mm at 1920 width, zoom 2.0 -> base px_per_mm = 400 / (5 * 2) = 40
    px_mm = MetricRuler.calibrate_from_two_points(
        (100, 100), (500, 100), real_mm=5.0, profile=prof, current_frame_w=1920, current_frame_h=1080, digital_zoom=2.0
    )
    assert px_mm == pytest.approx(40.0)

    # Switching to 3840 (4K) at 1.0x zoom -> effective 80 px/mm
    assert MetricRuler.effective_px_per_mm(prof, 3840, digital_zoom=1.0) == pytest.approx(80.0)

    line = MetricRuler.measure_line((0, 0), (160, 0), prof, current_frame_w=3840, digital_zoom=1.0)
    assert line["mm"] == pytest.approx(2.0)
    assert line["mil"] == pytest.approx(2.0 * MetricRuler.MM_TO_MIL)

    rect = MetricRuler.measure_rect((0, 0), (80, 160), prof, current_frame_w=3840, digital_zoom=1.0)
    assert rect["w_mm"] == pytest.approx(1.0)
    assert rect["h_mm"] == pytest.approx(2.0)
    assert rect["area_mm2"] == pytest.approx(2.0)

    assert MetricRuler.grid_spacing_px(0.5, prof, 3840, digital_zoom=1.0) == pytest.approx(40.0)
