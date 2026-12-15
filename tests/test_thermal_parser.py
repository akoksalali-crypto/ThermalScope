"""Unit tests for InfiRay P2 Pro Y16/YUY2 parsing, radiometry, ΔT, palettes, and ROI."""

import numpy as np
import pytest

from core.thermal_parser import PALETTE_NAMES, ThermalParser


def _make_p2pro_raw(temp_c_matrix: np.ndarray) -> np.ndarray:
    h, w = temp_c_matrix.shape
    assert (h, w) == (192, 256)
    raw_u16 = np.clip((temp_c_matrix + 273.15) * 64.0, 0, 65535).astype("<u2")
    bottom = raw_u16.view(np.uint8).reshape(192, 256, 2)
    top = np.full((192, 256, 2), 128, dtype=np.uint8)
    return np.vstack([top, bottom])


def test_exact_radiometric_conversion_and_formats():
    target = np.full((192, 256), 25.0, dtype=np.float32)
    target[40, 80] = 85.5
    raw_3d = _make_p2pro_raw(target)

    # 1) Standard (384, 256, 2) uint8
    res = ThermalParser.parse_frame(raw_3d, emissivity=1.0, offset_c=0.0)
    assert res.raw_radiometric is True
    assert res.temp_c is not None
    assert abs(float(res.temp_c[40, 80]) - 85.5) < 0.03
    assert abs(res.min_c - 25.0) < 0.03
    assert abs(res.max_c - 85.5) < 0.03
    assert res.max_pos == (80, 40)

    # 2) Flat (1, 196608) uint8
    raw_flat = raw_3d.reshape(1, 384 * 256 * 2)
    res_flat = ThermalParser.parse_frame(raw_flat, emissivity=1.0, offset_c=0.0)
    assert res_flat.raw_radiometric is True
    assert abs(res_flat.max_c - 85.5) < 0.03

    # 3) Direct (384, 256) uint16
    raw_u16 = np.vstack(
        [
            np.zeros((192, 256), dtype=np.uint16),
            np.clip((target + 273.15) * 64.0, 0, 65535).astype(np.uint16),
        ]
    )
    res_u16 = ThermalParser.parse_frame(raw_u16, emissivity=1.0, offset_c=0.0)
    assert res_u16.raw_radiometric is True
    assert abs(res_u16.max_c - 85.5) < 0.03


def test_emissivity_ambient_and_offset():
    target = np.full((192, 256), 60.0, dtype=np.float32)
    raw = _make_p2pro_raw(target)

    # Lower emissivity on an object hotter than ambient (24°C) increases compensated object temp
    res_low_eps = ThermalParser.parse_frame(
        raw, emissivity=0.80, ambient_c=24.0, offset_c=0.0
    )
    assert res_low_eps.max_c > 60.0

    # Offset shifts temperature linearly
    res_off = ThermalParser.parse_frame(
        raw, emissivity=1.0, ambient_c=24.0, offset_c=-2.5
    )
    assert abs(res_off.max_c - 57.5) < 0.05


def test_standard_uvc_fallback_does_not_crash():
    uvc_bgr = np.full((480, 640, 3), 120, dtype=np.uint8)
    res = ThermalParser.parse_frame(uvc_bgr)
    assert res.raw_radiometric is False
    assert res.temp_c is None
    assert res.preview_bgr.shape == (480, 640, 3)


def test_delta_t_isotherm_palettes_and_roi():
    base = np.full((192, 256), 30.0, dtype=np.float32)
    hot = np.full((192, 256), 30.0, dtype=np.float32)
    hot[50:60, 100:110] = 75.0
    raw_hot = _make_p2pro_raw(hot)

    res_delta = ThermalParser.parse_frame(
        raw_hot, emissivity=1.0, offset_c=0.0, baseline_temp_c=base
    )
    assert res_delta.is_delta is True
    assert abs(res_delta.max_c - 45.0) < 0.05
    assert abs(res_delta.min_c - 0.0) < 0.05

    for pal in PALETTE_NAMES:
        colored, iso = ThermalParser.render_colormap(
            hot,
            np.zeros((192, 256, 3), dtype=np.uint8),
            palette_name=pal,
            isotherm_enabled=True,
            isotherm_threshold_c=45.0,
        )
        assert colored.shape == (192, 256, 3)
        assert iso is not None
        assert float(iso[10, 10]) == 0.0
        assert float(iso[55, 105]) == pytest.approx(1.0)

    stats = ThermalParser.compute_roi_stats(hot, 100, 50, 110, 60)
    assert stats is not None
    assert stats["min_c"] == pytest.approx(75.0)
    assert stats["max_c"] == pytest.approx(75.0)
    assert stats["avg_c"] == pytest.approx(75.0)
