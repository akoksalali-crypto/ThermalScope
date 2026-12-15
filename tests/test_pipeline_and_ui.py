"""Integration tests for Demo -> Compositor pipeline and headless PySide6 MainWindow."""

import os
import numpy as np
import pytest

from core.compositor import CompositeState, CompositorEngine, DisplayMode
from core.config_manager import ConfigManager
from core.demo_simulator import DemoMicroscopeGenerator, DemoP2ProGenerator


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
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()
