"""Tests for all 6 UX enhancements: UVC presets, step sliders, Peak Hold, Alt drag-to-align,
capture shutter flash, status-bar lens switcher, and PDF MRU history.
"""

from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPointingDevice, QWheelEvent
from PySide6.QtWidgets import QApplication

from core.compositor import (
    CompositeMeta,
    CompositeState,
    CompositorEngine,
    DisplayMode,
    PeakHoldTracker,
)
from core.config_manager import AlignmentProfile, ConfigManager, ReportDefaults, RulerProfile
from core.demo_simulator import DemoMicroscopeGenerator, DemoP2ProGenerator
from ui.control_panel import ControlPanel
from ui.report_dialog import RepairReportDialog
from ui.viewport_widget import ViewportWidget


def _app() -> QApplication:
    return QApplication.instance() or QApplication([])


def test_uvc_presets_and_step_sliders():
    _app()
    cp = ControlPanel()
    emitted_uvc: list[dict] = []
    emitted_presets: list[str] = []
    cp.camera_uvc_changed.connect(emitted_uvc.append)
    cp.uvc_preset_applied.connect(emitted_presets.append)

    cp.uvc_preset_solder_btn.click()
    assert emitted_presets == ["Parlak Lehim"]
    assert len(emitted_uvc) == 1
    assert emitted_uvc[0]["brightness"] == 42
    assert emitted_uvc[0]["exposure"] == -7
    assert emitted_uvc[0]["wb_temp"] == 4800
    assert cp.wb_auto_chk.isChecked() is False

    cp.uvc_preset_bga_btn.click()
    assert emitted_presets[-1] == "BGA Yakın"
    assert cp.sharpness_slider.value() == 78

    # Thermal step sliders (+/- buttons & float formatter)
    cp.opacity_slider.setValue(55)
    cp.opacity_plus_btn.click()
    assert cp.opacity_slider.value() == 60
    assert cp.opacity_lbl.text() == "60%"

    cp.emissivity_slider.setValue(95)
    cp.emissivity_minus_btn.click()
    assert cp.emissivity_slider.value() == 94
    assert cp.emissivity_lbl.text() == "0.94"

    # Alignment step sliders (+/- buttons & float formatters)
    cp.align_x_slider.setValue(0)
    cp.align_x_plus_btn.click()
    assert cp.align_x_slider.value() == 1
    assert cp.align_x_lbl.text() == "1 px"

    cp.align_scale_slider.setValue(100)
    cp.align_scale_plus_btn.click()
    assert cp.align_scale_slider.value() == 102
    assert cp.align_scale_lbl.text() == "1.02x"

    cp.align_rot_slider.setValue(0)
    cp.align_rot_plus_btn.click()
    assert cp.align_rot_slider.value() == 1
    assert cp.align_rot_lbl.text() == "0.5°"


def test_peak_hold_tracker_and_compositor_integration():
    tracker = PeakHoldTracker()
    base = np.full((12, 16), 28.0, dtype=np.float32)
    spike = base.copy()
    spike[5, 8] = 92.0

    # Baseline -> brief spike -> cool frame immediately retains 92°C
    tracker.update(base, decay_sec=10.0, now=0.0)
    held_spike = tracker.update(spike, decay_sec=10.0, now=0.2)
    assert float(held_spike[5, 8]) == 92.0

    held_after_1s = tracker.update(base, decay_sec=10.0, now=1.2)
    assert 65.0 < float(held_after_1s[5, 8]) < 92.0

    # After long decay period, peak decays back toward ambient baseline
    held_after_long = tracker.update(base, decay_sec=10.0, now=40.0)
    assert float(held_after_long[5, 8]) < 30.0

    # Infinite hold mode keeps spike unchanged forever
    tracker.reset()
    tracker.update(spike, decay_sec=0.0, now=0.0)
    held_inf = tracker.update(base, decay_sec=0.0, now=1000.0)
    assert abs(float(held_inf[5, 8]) - 92.0) < 1e-4

    # CompositorEngine renders held peak temperature even on cooler live raw frame
    micro = DemoMicroscopeGenerator().read_frame(640, 480)
    th_gen = DemoP2ProGenerator()
    th_gen.set_fault_active(False)
    cool_raw = th_gen.read_raw_frame()
    peak_override = np.full(
        (DemoP2ProGenerator.HALF_HEIGHT, DemoP2ProGenerator.WIDTH), 30.0, dtype=np.float32
    )
    peak_override[90, 120] = 88.5

    state = CompositeState(
        display_mode=DisplayMode.OVERLAY,
        peak_hold_enabled=True,
        peak_hold_decay_sec=10.0,
    )
    meta = CompositorEngine.compose(
        micro,
        cool_raw,
        state,
        (640, 480),
        peak_hold_temp_c=peak_override,
    )
    assert meta.max_c is not None
    assert abs(meta.max_c - 88.5) < 0.05


def test_viewport_alt_drag_wheel_and_flash():
    _app()
    vp = ViewportWidget()
    vp.resize(640, 480)
    vp._draw_rect = vp.rect()
    vp._meta = CompositeMeta(
        canvas_w=640,
        canvas_h=480,
        display_mode=DisplayMode.OVERLAY,
        micro_src_w=1920,
        micro_src_h=1080,
        digital_zoom=1.0,
        raw_radiometric=True,
        is_delta=False,
        min_c=25.0,
        max_c=80.0,
        roi_stats=None,
        alarm_active=False,
        pip_rect_px=None,
        homography_handles_px=[],
        temp_map_canvas=None,
        composed_bgr=np.zeros((480, 640, 3), dtype=np.uint8),
    )

    drags: list[tuple[float, float]] = []
    scales: list[float] = []
    zooms: list[tuple[float, float, float]] = []
    vp.alignment_drag_delta.connect(lambda dx, dy: drags.append((dx, dy)))
    vp.alignment_scale_delta.connect(scales.append)
    vp.zoom_pan_changed.connect(lambda z, px, py: zooms.append((z, px, py)))

    dev = QPointingDevice.primaryPointingDevice()
    press = QMouseEvent(
        QMouseEvent.Type.MouseButtonPress,
        QPointF(100, 100),
        QPointF(100, 100),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier,
        dev,
    )
    move = QMouseEvent(
        QMouseEvent.Type.MouseMove,
        QPointF(120, 110),
        QPointF(120, 110),
        Qt.MouseButton.NoButton,
        Qt.MouseButton.LeftButton,
        Qt.KeyboardModifier.AltModifier,
        dev,
    )
    release = QMouseEvent(
        QMouseEvent.Type.MouseButtonRelease,
        QPointF(120, 110),
        QPointF(120, 110),
        Qt.MouseButton.LeftButton,
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.AltModifier,
        dev,
    )
    vp.mousePressEvent(press)
    vp.mouseMoveEvent(move)
    vp.mouseReleaseEvent(release)

    assert len(drags) == 1
    assert abs(drags[0][0] - (20.0 * 1920.0 / 640.0)) < 0.01
    assert abs(drags[0][1] - (10.0 * 1080.0 / 480.0)) < 0.01

    from PySide6.QtCore import QPoint

    wheel = QWheelEvent(
        QPointF(200, 200),
        QPointF(200, 200),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.AltModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    vp.wheelEvent(wheel)
    assert scales == [0.02]
    assert zooms == []  # Alt+Wheel must not trigger optical zoom

    vp.trigger_flash()
    assert vp._flash_alpha > 0.4
    for _ in range(10):
        vp._tick_flash()
    assert vp._flash_alpha == 0.0


def test_report_mru_persistence_and_dialog(tmp_path):
    _app()
    cfg_file = tmp_path / "config.json"
    mgr = ConfigManager(cfg_file)
    rd = mgr.config.report_defaults
    for i in range(15):
        rd.recent_devices = ReportDefaults.push_mru(rd.recent_devices, f"Board-{i}")
    # Case-insensitive dedup promotes existing value to front
    rd.recent_devices = ReportDefaults.push_mru(rd.recent_devices, "board-5")
    rd.recent_faults = ReportDefaults.push_mru(rd.recent_faults, "PPBUS kısa devre")
    rd.recent_repairs = ReportDefaults.push_mru(rd.recent_repairs, "C104 değişimi")
    mgr.save()

    loaded = ConfigManager(cfg_file).load().report_defaults
    assert len(loaded.recent_devices) == 12
    assert loaded.recent_devices[0] == "board-5"
    assert sum(1 for d in loaded.recent_devices if d.lower() == "board-5") == 1

    dlg = RepairReportDialog(
        defaults=loaded,
        before_snap=None,
        after_snap=None,
        live_capture_fn=lambda: None,
        on_defaults_updated=lambda *_: None,
    )
    assert dlg.device_edit.isEditable() is True
    assert dlg.device_edit.count() == 12
    assert dlg.device_edit.currentText() == ""
    assert dlg.fault_edit.itemText(0) == "PPBUS kısa devre"
    assert dlg.repair_edit.itemText(0) == "C104 değişimi"
    dlg.close()


def test_main_window_lens_combo_peak_hold_and_alt_align(tmp_path):
    app = _app()
    from ui.main_window import MainWindow

    cfg_mgr = ConfigManager(tmp_path / "config.json")
    cfg_mgr.config.ruler_profiles["BGA 2x"] = RulerProfile(name="BGA 2x", px_per_mm=165.0)
    cfg_mgr.config.alignment_profiles["BGA 2x"] = AlignmentProfile(
        name="BGA 2x", offset_x=35.0, offset_y=-14.0, scale=1.22
    )
    cfg_mgr.save()

    win = MainWindow(
        config_manager=cfg_mgr,
        demo_mode=True,
        enable_tray=False,
        start_hidden=False,
    )
    try:
        for _ in range(10):
            app.processEvents()

        # Status bar lens combo switches both ruler and matching alignment profile
        idx = win.sb_lens_combo.findText("BGA 2x")
        assert idx >= 0
        win.sb_lens_combo.setCurrentIndex(idx)
        assert win.cfg.active_ruler_profile == "BGA 2x"
        assert win.cfg.active_alignment_profile == "BGA 2x"
        assert win._state.alignment.offset_x == 35.0

        # Peak Hold toggle syncs config, UI, and CompositeState
        assert win.cfg.thermal.peak_hold_enabled is False
        win._toggle_peak_hold()
        assert win.cfg.thermal.peak_hold_enabled is True
        assert win.control_panel.peak_hold_chk.isChecked() is True
        assert win._state.peak_hold_enabled is True

        # Alt+Drag & Alt+Wheel handlers adjust profile and panel sliders
        win._on_alignment_drag_delta(12.0, -6.0)
        win._on_alignment_scale_delta(0.04)
        assert win.cfg.current_alignment().offset_x == 47.0
        assert win.cfg.current_alignment().offset_y == -20.0
        assert abs(win.cfg.current_alignment().scale - 1.26) < 0.001
        assert win.control_panel.align_x_slider.value() == 47
        assert win.control_panel.align_scale_slider.value() == 126
    finally:
        win.close()
