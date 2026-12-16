"""Integration tests for Demo -> Compositor pipeline and headless PySide6 MainWindow."""

import os
import numpy as np
import pytest

from core.compositor import CompositeState, CompositorEngine, DisplayMode
from core.config_manager import ConfigManager
from core.demo_simulator import DemoMicroscopeGenerator, DemoP2ProGenerator
from core.thermal_parser import ThermalParser


def test_compositor_all_modes_with_demo_4k_and_p2pro():
    micro_gen = DemoMicroscopeGenerator()
    therm_gen = DemoP2ProGenerator()

    micro_4k = micro_gen.read_frame(3840, 2160)
    raw_p2 = therm_gen.read_raw_frame()
    assert micro_4k.shape == (2160, 3840, 3)
    assert raw_p2.shape == (384, 256, 2)

    for mode in DisplayMode:
        state = CompositeState(
            display_mode=mode,
            digital_zoom=2.5,
            pan_norm_x=0.6,
            pan_norm_y=0.6,
            isotherm_enabled=(mode == DisplayMode.OVERLAY),
            isotherm_threshold_c=45.0,
            msx_enabled=True,
            grid_enabled=True,
            roi_norm=(0.4, 0.4, 0.7, 0.7),
            lines_norm=[((0.2, 0.2), (0.4, 0.2))],
            rects_norm=[((0.3, 0.3), (0.45, 0.45))],
        )
        meta = CompositorEngine.compose(
            micro_4k,
            raw_p2,
            state,
            (1280, 720),
            frozen_ref_bgr=micro_4k,
        )
        assert meta.composed_bgr.shape == (720, 1280, 3)
        if mode != DisplayMode.MICROSCOPE_ONLY:
            assert meta.max_c is not None and meta.max_c > 60.0
            assert meta.alarm_active is True


def test_headless_main_window_smoke(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    win = MainWindow(
        config_manager=cfg_mgr,
        demo_mode=True,
        enable_tray=False,
        start_hidden=False,
    )
    try:
        # Process events briefly so demo threads produce at least one frame
        for _ in range(15):
            app.processEvents()

        win.set_display_mode(DisplayMode.SPLIT_SCREEN)
        win.set_display_mode(DisplayMode.PIP)
        win.set_display_mode(DisplayMode.THERMAL_ONLY)
        win.set_display_mode(DisplayMode.OVERLAY)
        win._step_opacity(10)
        win._cycle_palette()
        win.toggle_freeze()
        win.toggle_freeze()

        # Verify snapshot capture works
        win.micro_thread.msleep(80)
        win.thermal_thread.msleep(80)
        for _ in range(15):
            app.processEvents()

        assert win.capture_before_snapshot() is True
        win._on_demo_fault_toggled(False)
        win.thermal_thread.msleep(100)
        assert win.capture_after_snapshot() is True
        assert win._before_snapshot is not None
        assert win._after_snapshot is not None

        # Verify spot pins, transform/UVC controls, toast, and shortcuts help
        from PySide6.QtWidgets import QMessageBox

        help_calls = []
        monkeypatch.setattr(
            QMessageBox, "information", lambda *a, **kw: help_calls.append(a[1])
        )
        win._on_spot_pin_added(0.25, 0.25)
        win._on_spot_pin_added(0.65, 0.65)
        assert len(win._state.spot_pins_norm) == 2
        win._clear_spot_pins()
        assert len(win._state.spot_pins_norm) == 0

        win._on_camera_transform_changed(True, False, 90, False, True, 180)
        assert win.cfg.camera.microscope_rotation == 90
        assert win.cfg.camera.thermal_rotation == 180
        win._on_camera_uvc_changed(
            {
                "brightness": 12,
                "exposure": -5,
                "contrast": 55,
                "saturation": 60,
                "sharpness": 70,
                "wb_temp": 5200,
                "powerline_hz": 50,
                "safe_startup_1080p": True,
            }
        )
        assert win.cfg.camera.microscope_brightness == 12
        assert win.cfg.camera.microscope_exposure == -5
        assert win.cfg.camera.microscope_contrast == 55
        assert win.cfg.camera.microscope_saturation == 60
        assert win.cfg.camera.microscope_sharpness == 70
        assert win.cfg.camera.microscope_wb_temp == 5200
        assert win.cfg.camera.microscope_powerline_hz == 50
        assert win.cfg.camera.microscope_safe_startup_1080p is True

        win._reset_camera_uvc()
        assert win.cfg.camera.microscope_brightness == 0
        assert win.cfg.camera.microscope_contrast == -1
        assert win.cfg.camera.microscope_wb_temp == 0

        # Verify automatic mode-based camera power management (F1 sleeps thermal, F2 sleeps 4K)
        win.set_display_mode(DisplayMode.MICROSCOPE_ONLY)
        win.thermal_thread.msleep(120)
        app.processEvents()
        assert win.thermal_thread.is_connected() is False
        assert win.micro_thread.is_connected() is True

        win.set_display_mode(DisplayMode.THERMAL_ONLY)
        win.micro_thread.msleep(120)
        win.thermal_thread.msleep(120)
        app.processEvents()
        assert win.micro_thread.is_connected() is False
        assert win.thermal_thread.is_connected() is True

        win.set_display_mode(DisplayMode.OVERLAY)
        win.micro_thread.msleep(120)
        app.processEvents()
        assert win.micro_thread.is_connected() is True
        assert win.thermal_thread.is_connected() is True

        win._on_auto_power_mode_changed(False)
        win.set_display_mode(DisplayMode.MICROSCOPE_ONLY)
        win.thermal_thread.msleep(120)
        app.processEvents()
        assert win.cfg.camera.auto_power_by_mode is False
        assert win.thermal_thread.is_connected() is True
        win._on_auto_power_mode_changed(True)
        win.set_display_mode(DisplayMode.OVERLAY)

        win.viewport.show_toast("Test Toast", 500)
        assert win.viewport._toast_text == "Test Toast"
        win.open_shortcuts_help()
        assert len(help_calls) == 1
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()


def test_camera_flip_microscope_and_thermal(tmp_path):
    # 1. Config persistence for flip flags
    cfg_path = tmp_path / "config.json"
    mgr = ConfigManager(cfg_path)
    cfg = mgr.load()
    cfg.camera.microscope_flip_h = True
    cfg.camera.microscope_flip_v = True
    cfg.camera.thermal_flip_h = True
    cfg.camera.thermal_flip_v = False
    mgr.save()

    reloaded = ConfigManager(cfg_path).load()
    assert reloaded.camera.microscope_flip_h is True
    assert reloaded.camera.microscope_flip_v is True
    assert reloaded.camera.thermal_flip_h is True
    assert reloaded.camera.thermal_flip_v is False

    # 2. Microscope horizontal & vertical flip in MICROSCOPE_ONLY
    micro = np.zeros((240, 320, 3), dtype=np.uint8)
    micro[10:30, 10:30] = (255, 255, 255)  # top-left marker

    m_h = CompositorEngine.compose(
        micro,
        None,
        CompositeState(display_mode=DisplayMode.MICROSCOPE_ONLY, micro_flip_h=True),
        (320, 240),
    )
    assert m_h.composed_bgr[20, 300].mean() > 200
    assert m_h.composed_bgr[20, 20].mean() < 10

    m_v = CompositorEngine.compose(
        micro,
        None,
        CompositeState(display_mode=DisplayMode.MICROSCOPE_ONLY, micro_flip_v=True),
        (320, 240),
    )
    assert m_v.composed_bgr[220, 20].mean() > 200
    assert m_v.composed_bgr[20, 20].mean() < 10

    m_hv = CompositorEngine.compose(
        micro,
        None,
        CompositeState(
            display_mode=DisplayMode.MICROSCOPE_ONLY,
            micro_flip_h=True,
            micro_flip_v=True,
        ),
        (320, 240),
    )
    assert m_hv.composed_bgr[220, 300].mean() > 200

    # 3. Thermal horizontal & vertical flip in THERMAL_ONLY (hot spot moves cleanly)
    raw_u16 = np.full((384, 256), int((25.0 + 273.15) * 64), dtype=np.uint16)
    raw_u16[192 + 24 : 192 + 32, 30:38] = int((85.0 + 273.15) * 64)  # top-left hotspot

    def _hotspot_xy(fh: bool, fv: bool) -> tuple[int, int]:
        meta = CompositorEngine.compose(
            None,
            raw_u16,
            CompositeState(
                display_mode=DisplayMode.THERMAL_ONLY,
                thermal_flip_h=fh,
                thermal_flip_v=fv,
                hotspot_enabled=False,
            ),
            (640, 480),
        )
        assert meta.temp_map_canvas is not None
        idx = int(np.nanargmax(meta.temp_map_canvas))
        y, x = divmod(idx, 640)
        return x, y

    x0, y0 = _hotspot_xy(False, False)
    xh, yh = _hotspot_xy(True, False)
    xv, yv = _hotspot_xy(False, True)
    xhv, yhv = _hotspot_xy(True, True)

    assert x0 < 320 and y0 < 240
    assert xh > 320 and yh < 240
    assert xv < 320 and yv > 240
    assert xhv > 320 and yhv > 240


def test_span_lock_rotation_colorbar_spot_pins_and_config(tmp_path):
    # 1. Config persistence for new camera & thermal options
    cfg_path = tmp_path / "config_ux.json"
    mgr = ConfigManager(cfg_path)
    cfg = mgr.load()
    cfg.camera.microscope_rotation = 90
    cfg.camera.thermal_rotation = 270
    cfg.camera.microscope_brightness = 15
    cfg.camera.microscope_exposure = -6
    cfg.camera.microscope_contrast = 40
    cfg.camera.microscope_saturation = 55
    cfg.camera.microscope_sharpness = 65
    cfg.camera.microscope_wb_temp = 4600
    cfg.camera.microscope_powerline_hz = 60
    cfg.camera.microscope_safe_startup_1080p = False
    cfg.camera.auto_power_by_mode = False
    cfg.thermal.colorbar_enabled = False
    cfg.thermal.span_lock_enabled = True
    cfg.thermal.span_min_c = 25.0
    cfg.thermal.span_max_c = 85.0
    cfg.thermal.alarm_sound_enabled = True
    cfg.thermal.alarm_auto_snapshot = True
    mgr.save()

    reloaded = ConfigManager(cfg_path).load()
    assert reloaded.camera.microscope_rotation == 90
    assert reloaded.camera.thermal_rotation == 270
    assert reloaded.camera.microscope_brightness == 15
    assert reloaded.camera.microscope_exposure == -6
    assert reloaded.camera.microscope_contrast == 40
    assert reloaded.camera.microscope_saturation == 55
    assert reloaded.camera.microscope_sharpness == 65
    assert reloaded.camera.microscope_wb_temp == 4600
    assert reloaded.camera.microscope_powerline_hz == 60
    assert reloaded.camera.microscope_safe_startup_1080p is False
    assert reloaded.camera.auto_power_by_mode is False
    assert reloaded.thermal.colorbar_enabled is False
    assert reloaded.thermal.span_lock_enabled is True
    assert reloaded.thermal.span_min_c == 25.0
    assert reloaded.thermal.span_max_c == 85.0
    assert reloaded.thermal.alarm_sound_enabled is True
    assert reloaded.thermal.alarm_auto_snapshot is True

    # 2. Manual span lock keeps color consistent even when a hot outlier enters frame
    preview = np.zeros((10, 10, 3), dtype=np.uint8)
    t_base = np.full((10, 10), 50.0, dtype=np.float32)
    t_base[0, 0] = 25.0
    t_outlier = t_base.copy()
    t_outlier[9, 9] = 150.0

    c1, _ = ThermalParser.render_colormap(
        t_base, preview, palette_name="Ironbow", manual_range=(20.0, 90.0)
    )
    c2, _ = ThermalParser.render_colormap(
        t_outlier, preview, palette_name="Ironbow", manual_range=(20.0, 90.0)
    )
    assert np.array_equal(c1[5, 5], c2[5, 5])

    # 3. 90-degree rotation + colorbar + spot pins in compositor
    micro = np.zeros((240, 320, 3), dtype=np.uint8)
    micro[10:30, 10:30] = (255, 255, 255)  # top-left in 320x240 -> top-right after 90° CW (240x320)
    raw_u16 = np.full((384, 256), int((25.0 + 273.15) * 64), dtype=np.uint16)
    raw_u16[192 + 10 : 192 + 30, 10:30] = int((80.0 + 273.15) * 64)

    meta_rot = CompositorEngine.compose(
        micro,
        None,
        CompositeState(
            display_mode=DisplayMode.MICROSCOPE_ONLY,
            micro_rotation=90,
            colorbar_enabled=False,
        ),
        (480, 640),
    )
    assert meta_rot.micro_src_w == 240 and meta_rot.micro_src_h == 320
    assert meta_rot.composed_bgr[40, 440].mean() > 200

    meta_th = CompositorEngine.compose(
        micro,
        raw_u16,
        CompositeState(
            display_mode=DisplayMode.THERMAL_ONLY,
            thermal_rotation=90,
            colorbar_enabled=True,
            spot_pins_norm=[(0.2, 0.2), (0.6, 0.6)],
        ),
        (640, 480),
    )
    assert meta_th.composed_bgr.shape == (480, 640, 3)
    assert meta_th.temp_map_canvas is not None


def test_microscope_aspect_modes_fit_fill_stretch(tmp_path):
    # 1. Config persistence
    cfg_path = tmp_path / "config_ar.json"
    mgr = ConfigManager(cfg_path)
    cfg = mgr.load()
    cfg.camera.microscope_aspect_mode = "fill"
    mgr.save()
    assert ConfigManager(cfg_path).load().camera.microscope_aspect_mode == "fill"

    # 2. Bright 16:9 microscope source with colored left/right side margins
    micro = np.full((900, 1600, 3), 200, dtype=np.uint8)
    micro[:, :150] = (0, 255, 0)      # green left border (cropped out by "fill")
    micro[:, -150:] = (0, 0, 255)     # red right border (cropped out by "fill")

    # Tall canvas (640x720) to force letterbox in "fit" and side crop in "fill"
    fit_meta = CompositorEngine.compose(
        micro,
        None,
        CompositeState(display_mode=DisplayMode.MICROSCOPE_ONLY, micro_aspect_mode="fit"),
        (640, 720),
    )
    assert fit_meta.composed_bgr[10, 320].mean() < 5      # top letterbox bar is black
    assert fit_meta.composed_bgr[710, 320].mean() < 5     # bottom letterbox bar is black
    assert fit_meta.composed_bgr[360, 320].mean() > 180   # center image is bright

    fill_meta = CompositorEngine.compose(
        micro,
        None,
        CompositeState(display_mode=DisplayMode.MICROSCOPE_ONLY, micro_aspect_mode="fill"),
        (640, 720),
    )
    assert fill_meta.composed_bgr[10, 320].mean() > 180   # no top black bar
    assert fill_meta.composed_bgr[710, 320].mean() > 180  # no bottom black bar
    assert fill_meta.composed_bgr[360, 10].tolist() == [200, 200, 200]  # green side cropped

    stretch_meta = CompositorEngine.compose(
        micro,
        None,
        CompositeState(display_mode=DisplayMode.MICROSCOPE_ONLY, micro_aspect_mode="stretch"),
        (640, 720),
    )
    assert stretch_meta.composed_bgr[10, 320].mean() > 180
    assert stretch_meta.composed_bgr[360, 10][1] > 200    # green border preserved in stretch


def test_uvc_step_sliders_and_debounce(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    import time
    from PySide6.QtWidgets import QApplication
    from ui.control_panel import ControlPanel

    app = QApplication.instance() or QApplication([])
    cp = ControlPanel()
    emitted: list[dict] = []
    cp.camera_uvc_changed.connect(emitted.append)

    assert cp.brightness_slider.minimum() == -64
    assert cp.brightness_slider.maximum() == 64
    assert cp.exposure_slider.minimum() == -13
    assert cp.exposure_slider.maximum() == 0
    assert cp.contrast_slider.minimum() == -1
    assert cp.contrast_slider.maximum() == 100
    assert cp.saturation_slider.minimum() == -1
    assert cp.sharpness_slider.minimum() == -1
    assert cp.wb_temp_slider.minimum() == 2800
    assert cp.wb_temp_slider.maximum() == 6500

    # Contrast defaults to -1 ("Oto"); + steps to 0, - steps back to -1 ("Oto")
    cp.contrast_slider.setValue(-1)
    assert cp.contrast_lbl.text() == "Oto"
    cp.contrast_plus_btn.click()
    assert cp.contrast_slider.value() == 0
    assert cp.contrast_lbl.text() == "0"
    cp.contrast_minus_btn.click()
    assert cp.contrast_slider.value() == -1
    assert cp.contrast_lbl.text() == "Oto"

    # Exposure +/- buttons
    cp.exposure_slider.setValue(0)
    assert cp.exposure_lbl.text() == "Oto"
    cp.exposure_minus_btn.click()
    assert cp.exposure_slider.value() == -1
    assert cp.exposure_lbl.text() == "-1"

    # Wait for debounce timer (~70ms) and verify payload
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline and not emitted:
        app.processEvents()
        time.sleep(0.015)
    assert len(emitted) >= 1
    assert emitted[-1]["exposure"] == -1
    assert emitted[-1]["contrast"] == -1

    # White balance auto toggle immediately updates enabled state and wb_temp payload
    emitted.clear()
    cp.wb_auto_chk.setChecked(False)
    app.processEvents()
    assert cp.wb_temp_slider.isEnabled() is True
    assert cp.wb_temp_lbl.text() == "4500K"
    assert emitted[-1]["wb_temp"] == 4500

    cp.wb_temp_plus_btn.click()
    assert cp.wb_temp_slider.value() == 4600
    assert cp.wb_temp_lbl.text() == "4600K"

    cp.wb_auto_chk.setChecked(True)
    app.processEvents()
    assert cp.wb_temp_slider.isEnabled() is False
    assert cp.wb_temp_lbl.text() == "Oto"
    assert emitted[-1]["wb_temp"] == 0
