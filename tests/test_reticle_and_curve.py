"""Tests for TBK R-2201 precision reticle, real-time thermal curve, and compact PDF integration."""

from __future__ import annotations

import json
import re

import numpy as np
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QMouseEvent, QPointingDevice
from PySide6.QtWidgets import QApplication

from core.compositor import CompositeState, CompositorEngine, DisplayMode
from core.config_manager import ConfigManager
from core.demo_simulator import DemoMicroscopeGenerator, DemoP2ProGenerator
from ui.thermal_curve_widget import ThermalCurvePanel
from utils.pdf_report import ReportData, generate_repair_report_pdf


def test_precision_reticle_all_modes_and_pin_zoom():
    micro = DemoMicroscopeGenerator().read_frame(1920, 1080)
    raw_th = DemoP2ProGenerator().read_raw_frame()

    # Every mode (including PIP where center is outside the PiP box) must produce target_temp_c
    for mode in (
        DisplayMode.OVERLAY,
        DisplayMode.SPLIT_SCREEN,
        DisplayMode.PIP,
        DisplayMode.THERMAL_ONLY,
        DisplayMode.MICROSCOPE_ONLY,
    ):
        state = CompositeState(
            display_mode=mode,
            pip_rect_norm=[0.02, 0.02, 0.25, 0.25],  # outside canvas center (0.5, 0.5)
            reticle_enabled=True,
            reticle_pinned=False,
            reticle_sample_size=3,
        )
        meta = CompositorEngine.compose(micro, raw_th, state, (1280, 720))
        assert meta.composed_bgr.shape == (720, 1280, 3)
        assert meta.target_temp_c is not None
        assert 20.0 <= meta.target_temp_c <= 110.0
        assert meta.reticle_canvas_px is not None

    # Pinned target tracks across 2.0x zoom & pan and visibly draws on canvas
    pinned_on = CompositeState(
        display_mode=DisplayMode.OVERLAY,
        digital_zoom=2.0,
        pan_norm_x=0.60,
        pan_norm_y=0.70,
        reticle_enabled=True,
        reticle_pinned=True,
        reticle_pos_norm=(0.60, 0.70),
    )
    pinned_off = CompositeState(
        display_mode=DisplayMode.OVERLAY,
        digital_zoom=2.0,
        pan_norm_x=0.60,
        pan_norm_y=0.70,
        reticle_enabled=False,
        reticle_pinned=True,
        reticle_pos_norm=(0.60, 0.70),
    )
    meta_on = CompositorEngine.compose(micro, raw_th, pinned_on, (1280, 720))
    meta_off = CompositorEngine.compose(micro, raw_th, pinned_off, (1280, 720))
    assert meta_on.reticle_canvas_px is not None
    assert abs(meta_on.reticle_canvas_px[0] - 640) <= 4
    assert abs(meta_on.reticle_canvas_px[1] - 360) <= 4
    assert not np.array_equal(meta_on.composed_bgr, meta_off.composed_bgr)


def test_thermal_curve_stats_rate_trigger_csv_and_pdf_render(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _app = QApplication.instance() or QApplication([])

    panel = ThermalCurvePanel()
    panel.set_auto_trigger(True)

    # 2 baseline points at 25°C then +3.0 °C/s ramp
    temps = [25.0, 25.0] + [25.0 + 3.0 * (i - 1) for i in range(2, 11)]
    for t_s, temp_v in enumerate(temps):
        panel.push_sample(
            target_c=temp_v,
            max_c=temp_v + 2.0,
            roi_max_c=temp_v + 1.0,
            is_delta=False,
            target_pinned=True,
            now_mono=100.0 + float(t_s),
        )

    metrics = panel.get_summary_metrics()
    assert metrics["sample_count"] == len(temps)
    assert metrics["t0_c"] == 25.0
    assert metrics["peak_c"] >= 50.0
    assert metrics["current_rate_c_per_s"] is not None
    assert 2.4 <= metrics["current_rate_c_per_s"] <= 3.6
    assert metrics["peak_rate_c_per_s"] >= 2.4
    assert any(m.label == "Tetik" for m in panel._markers)

    csv_path = panel.export_csv(tmp_path / "curve.csv")
    assert csv_path is not None and csv_path.exists()
    raw_bytes = csv_path.read_bytes()
    assert raw_bytes.startswith(b"\xef\xbb\xbf")
    csv_txt = raw_bytes.decode("utf-8-sig")
    assert "timestamp_iso,elapsed_s,target_c,max_c,roi_max_c,rate_c_per_s,is_delta,target_mode" in csv_txt
    assert ",pinned" in csv_txt

    pdf_img = panel.render_for_pdf(width=1200, height=340)
    assert pdf_img is not None
    assert pdf_img.shape == (340, 1200, 3)
    assert pdf_img.dtype == np.uint8
    assert tuple(int(c) for c in pdf_img[2, 2]) == (255, 255, 255)


def test_pdf_report_with_thermal_curve_stays_single_page(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    _app = QApplication.instance() or QApplication([])

    panel = ThermalCurvePanel()
    for i in range(8):
        panel.push_sample(
            target_c=30.0 + i * 4.0,
            max_c=32.0 + i * 4.5,
            now_mono=50.0 + float(i),
        )
    curve_img = panel.render_for_pdf()
    metrics = panel.get_summary_metrics()

    before = np.full((360, 640, 3), 80, dtype=np.uint8)
    after = np.full((360, 640, 3), 140, dtype=np.uint8)

    data = ReportData(
        company_name="ThermalScope Test Lab",
        technician="Ali Veli",
        customer_name="Örnek Servis A.Ş.",
        work_order_no="IE-2026-901",
        device_model="MacBook Pro A2338",
        fault_description="PPBUS kısa devre",
        repair_action="C104 kondansatör değişimi",
        technician_notes="Isınma eğrisi normalleşti.",
        before_image_bgr=before,
        before_max_c=84.2,
        before_timestamp="10:00:00",
        after_image_bgr=after,
        after_max_c=32.5,
        after_timestamp="10:15:00",
        include_thermal_curve=True,
        thermal_curve_image_bgr=curve_img,
        curve_t0_c=metrics["t0_c"],
        curve_peak_c=metrics["peak_c"],
        curve_peak_rate_c_per_s=metrics["peak_rate_c_per_s"],
        curve_csv_text=panel.format_csv_text(),
    )

    pdf_path, archive_dir = generate_repair_report_pdf(data, output_dir=tmp_path)
    assert pdf_path.exists()
    assert (archive_dir / "thermal_curve.png").exists()
    assert (archive_dir / "thermal_curve.csv").exists()

    meta = json.loads((archive_dir / "report_meta.json").read_text(encoding="utf-8"))
    assert "thermal_curve_image_bgr" not in meta
    assert meta["include_thermal_curve"] is True
    assert meta["curve_peak_c"] == metrics["peak_c"]

    pdf_bytes = pdf_path.read_bytes()
    page_objs = re.findall(rb"/Type\s*/Page(?!s)\b", pdf_bytes)
    assert len(page_objs) == 1


def test_main_window_reticle_and_curve_shortcuts_and_layout(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    for kiosk, size in [(False, (1460, 880)), (True, (1366, 768))]:
        cfg_mgr = ConfigManager(tmp_path / f"cfg_{kiosk}.json")
        win = MainWindow(
            config_manager=cfg_mgr,
            demo_mode=True,
            enable_tray=False,
            kiosk_mode=kiosk,
        )
        try:
            win.resize(*size)
            win.show()
            app.processEvents()

            assert win._state.reticle_enabled is True
            assert win.reticle_btn.isChecked() is True
            assert win.thermal_curve_panel.isVisible() is (not kiosk)

            # Toggle reticle via handler ('C')
            win._toggle_reticle()
            assert win._state.reticle_enabled is False
            assert win.reticle_btn.isChecked() is False
            win._toggle_reticle()
            assert win._state.reticle_enabled is True

            # Toggle curve panel via handler ('G')
            win._toggle_curve_panel()
            assert win.thermal_curve_panel.isVisible() is kiosk
            if not win.thermal_curve_panel.isVisible():
                win._toggle_curve_panel()
            app.processEvents()
            assert win.thermal_curve_panel.isVisible() is True

            # Ctrl+LeftClick pins target; Ctrl+RightClick resets without starting pan
            pos = QPointF(win.viewport.width() * 0.65, win.viewport.height() * 0.35)
            dev = QPointingDevice.primaryPointingDevice()
            ev_pin = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                pos,
                pos,
                Qt.MouseButton.LeftButton,
                Qt.MouseButton.LeftButton,
                Qt.KeyboardModifier.ControlModifier,
                dev,
            )
            win.viewport.mousePressEvent(ev_pin)
            assert win._state.reticle_pinned is True

            ev_reset = QMouseEvent(
                QMouseEvent.Type.MouseButtonPress,
                pos,
                pos,
                Qt.MouseButton.RightButton,
                Qt.MouseButton.RightButton,
                Qt.KeyboardModifier.ControlModifier,
                dev,
            )
            win.viewport.mousePressEvent(ev_reset)
            assert win._state.reticle_pinned is False
            assert win.viewport._panning is False

            # Freeze pauses curve sampling
            before_cnt = len(win.thermal_curve_panel._samples)
            win.set_frozen(True)
            win.thermal_curve_panel.push_sample(40.0, 45.0, now_mono=999.0)
            assert len(win.thermal_curve_panel._samples) == before_cnt
            win.set_frozen(False)

            # Layout bounds check: no overlap between viewport, curve panel, and side panel
            assert win.viewport.geometry().bottom() < win.thermal_curve_panel.geometry().top()
            if win.control_panel.isVisible():
                assert win.viewport.geometry().right() < win.control_panel.geometry().left()
            top_bar = win.centralWidget().layout().itemAt(0).widget()
            assert top_bar.width() <= win.width()
            if app.platformName() != "offscreen":
                assert top_bar.minimumSizeHint().width() <= size[0]
        finally:
            win._force_quit = True
            win.close()
            app.processEvents()


def test_thermal_wheel_zoom_in_thermal_only_split_and_pip(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPoint, QRect, QSize
    from PySide6.QtGui import QImage, QWheelEvent
    from ui.viewport_widget import ViewportWidget

    app = QApplication.instance() or QApplication([])

    # Synthetic 256x192 Y16 thermal frame with a single bright hotspot at bottom-right (x=192, y=144)
    raw = np.zeros((384, 256), dtype=np.uint16)
    temp_u16 = np.full((192, 256), int((25.0 + 273.15) * 64), dtype=np.uint16)
    temp_u16[138:150, 186:198] = int((95.0 + 273.15) * 64)
    raw[192:, :] = temp_u16
    micro = np.full((720, 1280, 3), 40, dtype=np.uint8)

    # At 1x vs 3x thermal_zoom on bottom-right (0.75, 0.75), zoomed thermal frame must differ and keep hotspot
    for mode in (DisplayMode.THERMAL_ONLY, DisplayMode.SPLIT_SCREEN, DisplayMode.PIP):
        m1 = CompositorEngine.compose(
            micro, raw, CompositeState(display_mode=mode, grid_enabled=True), (1280, 720)
        )
        m3 = CompositorEngine.compose(
            micro,
            raw,
            CompositeState(
                display_mode=mode,
                grid_enabled=True,
                thermal_zoom=3.0,
                thermal_pan_nx=0.75,
                thermal_pan_ny=0.75,
            ),
            (1280, 720),
        )
        assert not np.array_equal(m1.composed_bgr, m3.composed_bgr)
        assert m3.max_c is not None and m3.max_c > 85.0
        if mode == DisplayMode.THERMAL_ONLY:
            assert m3.thermal_dst_rect is not None

    # In SPLIT_SCREEN with grid_enabled, zooming 4K must NOT zoom/alter the right (thermal) side or grid, and vice versa
    base_split = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.SPLIT_SCREEN, grid_enabled=True),
        (1280, 720),
    )
    micro_only_zoom = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(
            display_mode=DisplayMode.SPLIT_SCREEN,
            grid_enabled=True,
            digital_zoom=3.0,
            pan_norm_x=0.7,
            pan_norm_y=0.7,
            thermal_zoom=1.0,
        ),
        (1280, 720),
    )
    assert np.array_equal(base_split.composed_bgr[:, 642:], micro_only_zoom.composed_bgr[:, 642:])

    therm_only_zoom = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(
            display_mode=DisplayMode.SPLIT_SCREEN,
            grid_enabled=True,
            digital_zoom=1.0,
            thermal_zoom=3.0,
            thermal_pan_nx=0.75,
            thermal_pan_ny=0.75,
        ),
        (1280, 720),
    )
    # Exclude 10px MIN crosshair overhang at the x=640 thermal seam
    assert np.array_equal(base_split.composed_bgr[:, :628], therm_only_zoom.composed_bgr[:, :628])
    assert not np.array_equal(base_split.composed_bgr[:, 642:], therm_only_zoom.composed_bgr[:, 642:])

    # In PIP with grid_enabled, 4K zoom must NOT bleed into PiP thermal interior
    base_pip = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.PIP, grid_enabled=True),
        (1280, 720),
    )
    micro_zoom_pip = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(
            display_mode=DisplayMode.PIP,
            grid_enabled=True,
            digital_zoom=3.0,
            thermal_zoom=1.0,
        ),
        (1280, 720),
    )
    px, py, pw, ph = base_pip.pip_rect_px
    assert np.array_equal(
        base_pip.composed_bgr[py + 2 : py + ph - 14, px + 2 : px + pw - 14],
        micro_zoom_pip.composed_bgr[py + 2 : py + ph - 14, px + 2 : px + pw - 14],
    )

    # ViewportWidget routes mouse-wheel zoom independently per hovered camera
    vp = ViewportWidget()
    vp.resize(QSize(1280, 720))
    vp._draw_rect = QRect(0, 0, 1280, 720)
    micro_emitted: list[tuple[float, float, float]] = []
    therm_emitted: list[tuple[float, float, float]] = []
    vp.zoom_pan_changed.connect(lambda z, x, y: micro_emitted.append((z, x, y)))
    vp.thermal_zoom_pan_changed.connect(lambda z, x, y: therm_emitted.append((z, x, y)))

    vp.update_frame(QImage(1280, 720, QImage.Format.Format_RGB888), base_split)

    # Wheel over right (thermal) half -> ONLY thermal zooms
    wheel_th = QWheelEvent(
        QPointF(960, 360),
        QPointF(960, 360),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    vp.wheelEvent(wheel_th)
    app.processEvents()
    assert len(micro_emitted) == 0
    assert len(therm_emitted) == 1
    assert therm_emitted[0][0] > 1.15
    assert abs(therm_emitted[0][1] - 0.5) < 0.02

    # Wheel over left (4K) half -> ONLY micro zooms
    wheel_m = QWheelEvent(
        QPointF(320, 360),
        QPointF(320, 360),
        QPoint(0, 0),
        QPoint(0, 120),
        Qt.MouseButton.NoButton,
        Qt.KeyboardModifier.NoModifier,
        Qt.ScrollPhase.NoScrollPhase,
        False,
    )
    vp.wheelEvent(wheel_m)
    app.processEvents()
    assert len(micro_emitted) == 1
    assert micro_emitted[0][0] > 1.15
    assert len(therm_emitted) == 1

    # Sync zoom mode zooms both simultaneously
    vp.set_sync_zoom(True)
    vp.wheelEvent(wheel_th)
    app.processEvents()
    assert len(micro_emitted) == 2
    assert len(therm_emitted) == 2
    vp.close()

    # End-to-end MainWindow verification: wheel on THERMAL_ONLY updates CompositorThread._state.thermal_zoom
    from ui.main_window import MainWindow
    import tempfile

    with tempfile.TemporaryDirectory() as tmpdir:
        from pathlib import Path
        import time

        cfg_mgr = ConfigManager(Path(tmpdir) / "cfg_thzoom.json")
        win = MainWindow(
            config_manager=cfg_mgr,
            demo_mode=True,
            enable_tray=False,
            kiosk_mode=False,
        )
        try:
            win.resize(1280, 720)
            win.show()
            win.set_display_mode(DisplayMode.THERMAL_ONLY)
            for _ in range(30):
                app.processEvents()
                meta = win.compositor_thread.get_latest_meta()
                if meta is not None and meta.display_mode == DisplayMode.THERMAL_ONLY:
                    break
                time.sleep(0.02)

            cx = win.viewport.width() * 0.5
            cy = win.viewport.height() * 0.5
            win.viewport.wheelEvent(
                QWheelEvent(
                    QPointF(cx, cy),
                    QPointF(cx, cy),
                    QPoint(0, 0),
                    QPoint(0, 120),
                    Qt.MouseButton.NoButton,
                    Qt.KeyboardModifier.NoModifier,
                    Qt.ScrollPhase.NoScrollPhase,
                    False,
                )
            )
            app.processEvents()
            assert win._state.thermal_zoom > 1.15
            assert win.compositor_thread._state.thermal_zoom > 1.15
            assert "Termal: 1.2x" in win.zoom_lbl.text()

            for _ in range(25):
                app.processEvents()
                meta = win.compositor_thread.get_latest_meta()
                if meta is not None and meta.thermal_zoom > 1.15:
                    break
                time.sleep(0.02)
            meta = win.compositor_thread.get_latest_meta()
            assert meta is not None and meta.thermal_zoom > 1.15
        finally:
            win._force_quit = True
            win.close()
            app.processEvents()


def test_thermal_aspect_ratio_modes_and_ui_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    micro = np.full((720, 1280, 3), 40, dtype=np.uint8)
    raw = DemoP2ProGenerator().read_raw_frame()

    # 1. THERMAL_ONLY: fit keeps 4:3 pillarbox (960x720), fill & stretch cover full 1280x720
    m_fit = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.THERMAL_ONLY, thermal_aspect_mode="fit", grid_enabled=True),
        (1280, 720),
    )
    m_fill = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.THERMAL_ONLY, thermal_aspect_mode="fill", grid_enabled=True),
        (1280, 720),
    )
    m_stretch = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.THERMAL_ONLY, thermal_aspect_mode="stretch", grid_enabled=True),
        (1280, 720),
    )
    assert m_fit.thermal_dst_rect == (160, 0, 960, 720)
    assert m_fill.thermal_dst_rect == (0, 0, 1280, 720)
    assert m_stretch.thermal_dst_rect == (0, 0, 1280, 720)
    assert not np.array_equal(m_fill.composed_bgr, m_stretch.composed_bgr)

    # 2. SPLIT_SCREEN: fill fills entire right half (640..1280, 0..720) without black bars
    s_fit = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.SPLIT_SCREEN, thermal_aspect_mode="fit"),
        (1280, 720),
    )
    s_fill = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.SPLIT_SCREEN, thermal_aspect_mode="fill"),
        (1280, 720),
    )
    assert s_fit.thermal_dst_rect == (640, 120, 640, 480)
    assert s_fill.thermal_dst_rect == (640, 0, 640, 720)

    # 3. OVERLAY must NOT be affected by thermal_aspect_mode
    ov_fit = CompositorEngine.compose(
        micro, raw, CompositeState(display_mode=DisplayMode.OVERLAY, thermal_aspect_mode="fit"), (1280, 720)
    )
    ov_fill = CompositorEngine.compose(
        micro, raw, CompositeState(display_mode=DisplayMode.OVERLAY, thermal_aspect_mode="fill"), (1280, 720)
    )
    assert np.array_equal(ov_fit.composed_bgr, ov_fill.composed_bgr)

    # 4. ControlPanel + ConfigManager persistence round-trip
    cfg_mgr = ConfigManager(tmp_path / "cfg_th_ar.json")
    win = MainWindow(config_manager=cfg_mgr, demo_mode=True, enable_tray=False, kiosk_mode=False)
    try:
        idx_fill = win.control_panel.thermal_aspect_combo.findData("fill")
        assert idx_fill >= 0
        win.control_panel.thermal_aspect_combo.setCurrentIndex(idx_fill)
        app.processEvents()
        assert win.cfg.camera.thermal_aspect_mode == "fill"
        assert win._state.thermal_aspect_mode == "fill"
        reloaded = ConfigManager(tmp_path / "cfg_th_ar.json").load()
        assert reloaded.camera.thermal_aspect_mode == "fill"
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()


def test_drag_drop_panel_swap_split_divider_and_persistence(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QPoint, QRect, QSize
    from PySide6.QtGui import QImage, QWheelEvent
    from ui.main_window import MainWindow
    from ui.viewport_widget import ViewportWidget

    app = QApplication.instance() or QApplication([])
    micro = np.full((720, 1280, 3), 40, dtype=np.uint8)
    raw = DemoP2ProGenerator().read_raw_frame()

    # 1. Compositor SPLIT_SCREEN swapped + custom split_ratio=0.65
    m_split_swapped = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(
            display_mode=DisplayMode.SPLIT_SCREEN,
            swap_panels=True,
            split_ratio=0.65,
            grid_enabled=True,
            msx_enabled=True,
        ),
        (1280, 720),
    )
    assert m_split_swapped.split_divider_x == int(round(1280 * 0.65))
    assert m_split_swapped.thermal_dst_rect is not None
    assert m_split_swapped.micro_dst_rect is not None
    assert m_split_swapped.thermal_dst_rect[0] < m_split_swapped.split_divider_x
    assert m_split_swapped.micro_dst_rect[0] >= m_split_swapped.split_divider_x
    handles = dict(m_split_swapped.panel_drag_handles)
    assert handles["thermal"][0] < m_split_swapped.split_divider_x
    assert handles["micro"][0] >= m_split_swapped.split_divider_x

    # 2. Compositor PIP swapped: thermal background + 4K inside pip_rect_px
    m_pip_swapped = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.PIP, swap_panels=True, grid_enabled=True),
        (1280, 720),
    )
    px, py, pw, ph = m_pip_swapped.pip_rect_px
    assert m_pip_swapped.thermal_dst_rect[2] >= 960
    assert px <= m_pip_swapped.micro_dst_rect[0] <= px + pw
    assert py <= m_pip_swapped.micro_dst_rect[1] <= py + ph

    # 3. ViewportWidget Drag & Drop handle swap, divider drag & double-click, and swapped wheel routing
    vp = ViewportWidget()
    vp.resize(QSize(1280, 720))
    vp._draw_rect = QRect(0, 0, 1280, 720)
    swaps: list[bool] = []
    ratios_live: list[float] = []
    ratios_commit: list[float] = []
    micro_z: list[float] = []
    therm_z: list[float] = []
    vp.swap_panels_requested.connect(lambda: swaps.append(True))
    vp.split_ratio_changed.connect(ratios_live.append)
    vp.split_ratio_committed.connect(ratios_commit.append)
    vp.zoom_pan_changed.connect(lambda z, _x, _y: micro_z.append(z))
    vp.thermal_zoom_pan_changed.connect(lambda z, _x, _y: therm_z.append(z))

    m_split_norm = CompositorEngine.compose(
        micro,
        raw,
        CompositeState(display_mode=DisplayMode.SPLIT_SCREEN, swap_panels=False, split_ratio=0.5),
        (1280, 720),
    )
    vp.update_frame(QImage(1280, 720, QImage.Format.Format_RGB888), m_split_norm)
    h_norm = dict(m_split_norm.panel_drag_handles)
    hx, hy, hw, hh = h_norm["micro"]
    start_pt = QPointF(hx + hw * 0.5, hy + hh * 0.5)
    dev = QPointingDevice.primaryPointingDevice()

    # Dragging micro handle and dropping on SAME left side does NOT swap
    vp.mousePressEvent(
        QMouseEvent(QMouseEvent.Type.MouseButtonPress, start_pt, start_pt, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    assert vp._panel_drag_source == "micro"
    vp.mouseMoveEvent(
        QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(250, 120), QPointF(250, 120), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    vp.mouseReleaseEvent(
        QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(250, 120), QPointF(250, 120), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    assert len(swaps) == 0

    # Dragging micro handle onto RIGHT side swaps panels
    vp.mousePressEvent(
        QMouseEvent(QMouseEvent.Type.MouseButtonPress, start_pt, start_pt, Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    vp.mouseMoveEvent(
        QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(950, 200), QPointF(950, 200), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    # Render Ghost overlay during active drag
    drag_img = QImage(1280, 720, QImage.Format.Format_ARGB32)
    vp.render(drag_img)
    vp.mouseReleaseEvent(
        QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(950, 200), QPointF(950, 200), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    assert len(swaps) == 1

    # Dragging divider at x=640 moves split ratio (clamped <= 0.70); double-clicking divider resets to 0.5
    vp.mousePressEvent(
        QMouseEvent(QMouseEvent.Type.MouseButtonPress, QPointF(640, 360), QPointF(640, 360), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    assert vp._split_dragging is True
    vp.mouseMoveEvent(
        QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(1100, 360), QPointF(1100, 360), Qt.MouseButton.NoButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    vp.mouseReleaseEvent(
        QMouseEvent(QMouseEvent.Type.MouseButtonRelease, QPointF(1100, 360), QPointF(1100, 360), Qt.MouseButton.LeftButton, Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    assert abs(ratios_live[-1] - 0.70) < 1e-4
    assert abs(ratios_commit[-1] - 0.70) < 1e-4

    # Update frame with swapped SPLIT_SCREEN and verify wheel routes to swapped cameras
    vp.set_swap_panels(True)
    vp.set_split_ratio(0.65)
    vp.update_frame(QImage(1280, 720, QImage.Format.Format_RGB888), m_split_swapped)
    vp.mouseDoubleClickEvent(
        QMouseEvent(QMouseEvent.Type.MouseButtonDblClick, QPointF(m_split_swapped.split_divider_x, 360), QPointF(m_split_swapped.split_divider_x, 360), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    assert ratios_commit[-1] == 0.5

    # Wheel over left side (thermal when swapped) -> ONLY thermal zooms
    vp.update_frame(QImage(1280, 720, QImage.Format.Format_RGB888), m_split_swapped)
    vp.wheelEvent(
        QWheelEvent(QPointF(300, 360), QPointF(300, 360), QPoint(0, 0), QPoint(0, 120), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False)
    )
    assert len(therm_z) == 1 and len(micro_z) == 0

    # Double-clicking inside PiP box swaps panels
    vp.update_frame(QImage(1280, 720, QImage.Format.Format_RGB888), m_pip_swapped)
    vp.mouseDoubleClickEvent(
        QMouseEvent(QMouseEvent.Type.MouseButtonDblClick, QPointF(px + pw * 0.5, py + ph * 0.5), QPointF(px + pw * 0.5, py + ph * 0.5), Qt.MouseButton.LeftButton, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, dev)
    )
    assert len(swaps) == 2
    vp.close()

    # 4. MainWindow swap + split_ratio persistence
    cfg_mgr = ConfigManager(tmp_path / "cfg_swap.json")
    win = MainWindow(config_manager=cfg_mgr, demo_mode=True, enable_tray=False, kiosk_mode=False)
    try:
        win.set_display_mode(DisplayMode.SPLIT_SCREEN)
        win.toggle_swap_panels()
        win._on_split_ratio_committed(0.62)
        app.processEvents()
        assert win._state.swap_panels is True
        assert win.swap_panels_btn.isChecked() is True
        assert win.zoom_lbl.text().startswith("T:")
        reloaded = ConfigManager(tmp_path / "cfg_swap.json").load()
        assert reloaded.swap_camera_panels is True
        assert abs(reloaded.split_ratio - 0.62) < 1e-4
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()
