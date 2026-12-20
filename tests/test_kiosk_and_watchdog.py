"""Tests for 3-layer camera resolution, USB Watchdog auto-reconnect, waiting panels, and Kiosk mode."""

import time
import numpy as np
import pytest
from PySide6.QtCore import Qt

import core.capture_threads as ct_mod
from core.camera_discovery import (
    DEMO_MICROSCOPE_INDEX,
    DEMO_THERMAL_INDEX,
    CameraDevice,
    resolve_camera_device,
)
from core.capture_threads import MicroscopeThread, ThermalThread
from core.compositor import CompositeState, CompositorEngine, DisplayMode
from core.config_manager import ConfigManager
from main import (
    build_app_icon,
    parse_args,
    resolve_kiosk_mode,
    resolve_startup_show_mode,
    set_windows_app_user_model_id,
)


def test_resolve_camera_device_three_layer_matching():
    cam_micro = CameraDevice(
        index=0,
        name="[0] USB Camera (1BCF:2C99)",
        backend="dshow",
        is_demo=False,
        is_likely_p2pro=False,
        raw_name="USB Camera",
        device_path=r"\\?\usb#vid_1bcf&pid_2c99#port1",
        vid_pid="1BCF:2C99",
    )
    cam_p2 = CameraDevice(
        index=1,
        name="[1] USB Camera (0BDA:5830)",
        backend="dshow",
        is_demo=False,
        is_likely_p2pro=True,
        raw_name="USB Camera",
        device_path=r"\\?\usb#vid_0bda&pid_5830#port2",
        vid_pid="0BDA:5830",
    )
    demo_m = CameraDevice(index=DEMO_MICROSCOPE_INDEX, name="Demo M", backend="demo", is_demo=True)

    devices = [cam_micro, cam_p2, demo_m]

    # Even if indices swapped and both are named "USB Camera", device_path + vid_pid isolate them
    resolved_p2 = resolve_camera_device(
        devices,
        saved_index=0,
        saved_name="USB Camera",
        saved_path=r"\\?\usb#vid_0bda&pid_5830#port2",
        saved_vid_pid="0BDA:5830",
        prefer_p2pro=True,
        allow_demo_fallback=False,
    )
    assert resolved_p2 is cam_p2

    # When device_path changed (moved USB port), VID:PID still resolves accurately
    resolved_micro = resolve_camera_device(
        devices,
        saved_index=9,
        saved_name="USB Camera",
        saved_path=r"\\?\usb#moved_port",
        saved_vid_pid="1BCF:2C99",
        exclude_indices={cam_p2.index},
        prefer_p2pro=False,
        allow_demo_fallback=False,
    )
    assert resolved_micro is cam_micro

    # Kiosk mode strict: no physical device -> None (never silently falls back to Demo)
    assert (
        resolve_camera_device(
            [demo_m],
            saved_index=0,
            prefer_p2pro=False,
            allow_demo_fallback=False,
        )
        is None
    )


def test_microscope_watchdog_disconnect_and_rebind(monkeypatch):
    state = {"phase": "ok_idx0", "released": 0}
    good_frame = np.full((120, 160, 3), 90, dtype=np.uint8)

    class FakeCap:
        def __init__(self, idx, backend):
            self.idx = idx
            self.opened = (
                (state["phase"] == "ok_idx0" and idx == 0)
                or (state["phase"] == "rebound_idx2" and idx == 2)
            )
            self.reads = 0

        def isOpened(self):
            return self.opened

        def set(self, prop, val):
            return True

        def get(self, prop):
            return 160

        def read(self):
            if not self.opened:
                return False, None
            if state["phase"] == "ok_idx0":
                self.reads += 1
                if self.reads > 2:
                    state["phase"] = "broken"
                    return False, None
                return True, good_frame.copy()
            if state["phase"] == "broken":
                return False, None
            if state["phase"] == "rebound_idx2" and self.idx == 2:
                return True, good_frame.copy()
            return False, None

        def release(self):
            if self.opened:
                state["released"] += 1
            self.opened = False

    def fake_enum(include_demo=False):
        if state["phase"] == "rebound_idx2":
            return [
                CameraDevice(
                    index=2,
                    name="[2] 4K Micro (1BCF:2C99)",
                    backend="dshow",
                    raw_name="4K Micro",
                    device_path=r"\\?\usb#micro",
                    vid_pid="1BCF:2C99",
                )
            ]
        return []

    monkeypatch.setattr(ct_mod.cv2, "VideoCapture", FakeCap)
    monkeypatch.setattr(ct_mod, "enumerate_cameras", fake_enum)
    monkeypatch.setattr(MicroscopeThread, "RECONNECT_INTERVAL_SEC", 0.05)

    rebound_list = []
    thread = MicroscopeThread()
    thread.device_rebound.connect(lambda dev: rebound_list.append(dev.index))
    thread.configure(
        0,
        160,
        120,
        30,
        device_name="4K Micro",
        device_path=r"\\?\usb#micro",
        vid_pid="1BCF:2C99",
    )
    thread.start()
    try:
        # Wait for disconnect after 15 failed reads
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not thread.is_connected() and state["released"] >= 1:
                break
            time.sleep(0.02)
        assert thread.is_connected() is False
        assert thread.get_latest_frame()[0] is None
        assert "Bekleniyor" in thread.get_connection_message()

        # Re-plug camera on new index 2
        state["phase"] = "rebound_idx2"
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if thread.is_connected() and thread.get_latest_frame()[0] is not None:
                break
            time.sleep(0.02)
        assert thread.is_connected() is True
        assert thread.get_latest_frame()[0] is not None
    finally:
        thread.stop()


def test_thermal_watchdog_disconnect_and_reconnect(monkeypatch):
    state = {"phase": "ok"}
    good_raw = np.zeros((384, 256, 2), dtype=np.uint8)

    class FakeThermalCap:
        def __init__(self, idx, backend):
            self.opened = backend == ct_mod.cv2.CAP_DSHOW and state["phase"] != "unplugged"
            self.reads = 0

        def isOpened(self):
            return self.opened

        def set(self, prop, val):
            return True

        def read(self):
            if not self.opened:
                return False, None
            if state["phase"] == "ok":
                self.reads += 1
                if self.reads > 2:
                    state["phase"] = "unplugged"
                    return False, None
                return True, good_raw.copy()
            if state["phase"] == "replugged":
                return True, good_raw.copy()
            return False, None

        def release(self):
            self.opened = False

    monkeypatch.setattr(ct_mod.cv2, "VideoCapture", FakeThermalCap)
    monkeypatch.setattr(ct_mod, "enumerate_cameras", lambda include_demo=False: [])
    monkeypatch.setattr(ThermalThread, "RECONNECT_INTERVAL_SEC", 0.05)

    thread = ThermalThread()
    thread.configure(1, device_name="P2 Pro", vid_pid="0BDA:5830")
    thread.start()
    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if not thread.is_connected():
                break
            time.sleep(0.02)
        assert thread.is_connected() is False
        assert thread.get_latest_raw()[0] is None

        state["phase"] = "replugged"
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if thread.is_connected() and thread.get_latest_raw()[0] is not None:
                break
            time.sleep(0.02)
        assert thread.is_connected() is True
    finally:
        thread.stop()


def test_compositor_waiting_placeholders():
    msg = "Kamera Bağlantısı Bekleniyor / Yeniden Bağlanıyor..."
    for mode in (DisplayMode.SPLIT_SCREEN, DisplayMode.OVERLAY, DisplayMode.PIP):
        state = CompositeState(
            display_mode=mode,
            micro_disconnected_msg=msg,
            thermal_disconnected_msg=msg,
        )
        meta = CompositorEngine.compose(None, None, state, (1280, 720))
        assert meta.composed_bgr.shape == (720, 1280, 3)
        # Placeholder draws amber/light pixels onto dark canvas
        assert int(np.max(meta.composed_bgr)) > 100


def test_cli_kiosk_desktop_precedence():
    assert resolve_kiosk_mode(parse_args(["--kiosk"]), cfg_kiosk=False) is True
    assert resolve_kiosk_mode(parse_args(["--desktop"]), cfg_kiosk=True) is False
    assert resolve_kiosk_mode(parse_args([]), cfg_kiosk=True) is True
    assert resolve_kiosk_mode(parse_args([]), cfg_kiosk=False) is False


def test_headless_kiosk_main_window_smoke(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    cfg_mgr = ConfigManager(tmp_path / "config.json")
    win = MainWindow(
        config_manager=cfg_mgr,
        demo_mode=True,
        enable_tray=True,
        kiosk_mode=True,
    )
    try:
        win.show()
        app.processEvents()
        assert bool(win.windowFlags() & Qt.WindowType.FramelessWindowHint) is True
        assert win._enable_tray is False
        assert win.control_panel.isVisible() is False
        assert win.kiosk_edge_toggle_btn is not None
        assert win.kiosk_shutdown_btn is not None
        assert win.kiosk_reboot_btn is not None

        # Toggle side panel via edge button
        win.kiosk_edge_toggle_btn.click()
        app.processEvents()
        assert win.control_panel.isVisible() is True

        win.kiosk_edge_toggle_btn.click()
        app.processEvents()
        assert win.control_panel.isVisible() is False
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()


def test_thermal_watchdog_excludes_microscope_and_respects_demo_switch(monkeypatch):
    class FakeClosedCap:
        def __init__(self, idx, backend):
            self.idx = idx

        def isOpened(self):
            return False

        def set(self, prop, val):
            return True

        def read(self):
            return False, None

        def release(self):
            pass

    cam0 = CameraDevice(
        index=0,
        name="[0] Integrated Camera (174F:1801)",
        backend="dshow",
        raw_name="Integrated Camera",
        device_path=r"\\?\usb#vid_174f&pid_1801",
        vid_pid="174F:1801",
    )
    monkeypatch.setattr(ct_mod.cv2, "VideoCapture", FakeClosedCap)
    monkeypatch.setattr(ct_mod, "enumerate_cameras", lambda include_demo=False: [cam0])
    monkeypatch.setattr(ThermalThread, "RECONNECT_INTERVAL_SEC", 0.05)

    rebound = []
    thread = ThermalThread()
    thread.device_rebound.connect(lambda dev: rebound.append(dev.index))
    thread.configure(
        1,
        device_name="P2 Pro",
        vid_pid="0BDA:5830",
        exclude_indices={0},
    )
    thread.start()
    try:
        time.sleep(0.18)
        assert thread.is_connected() is False
        assert rebound == []

        thread.configure(DEMO_THERMAL_INDEX)
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            raw, _fps = thread.get_latest_raw()
            if thread.is_connected() and raw is not None:
                break
            time.sleep(0.02)

        raw, _fps = thread.get_latest_raw()
        assert thread.is_connected() is True
        assert raw is not None
        assert raw.shape == (384, 256, 2)
        assert rebound == []
    finally:
        thread.stop()


def test_control_panel_demo_filtering_and_no_panel_overlap(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    for kiosk, size in [(False, (1280, 720)), (True, (1366, 768))]:
        cfg_mgr = ConfigManager(tmp_path / f"cfg_{kiosk}.json")
        win = MainWindow(
            config_manager=cfg_mgr,
            demo_mode=True,
            enable_tray=False,
            kiosk_mode=kiosk,
        )
        try:
            win.resize(*size)
            if kiosk:
                win.control_panel.setVisible(True)
            win.show()
            app.processEvents()

            cp = win.control_panel
            micro_ids = [
                cp.micro_combo.itemData(i).index for i in range(cp.micro_combo.count())
            ]
            therm_ids = [
                cp.thermal_combo.itemData(i).index for i in range(cp.thermal_combo.count())
            ]
            assert DEMO_MICROSCOPE_INDEX in micro_ids
            assert DEMO_THERMAL_INDEX not in micro_ids
            assert DEMO_THERMAL_INDEX in therm_ids
            assert DEMO_MICROSCOPE_INDEX not in therm_ids

            assert win.viewport.geometry().right() < cp.geometry().left()
            if kiosk and win.kiosk_edge_toggle_btn is not None:
                assert win.viewport.geometry().right() < win.kiosk_edge_toggle_btn.geometry().left()
                assert win.kiosk_edge_toggle_btn.geometry().right() < cp.geometry().left()

            assert cp.width() == 372
            assert cp.tabs.geometry().right() < cp.width()
            for ti in range(cp.tabs.count()):
                cp.tabs.setCurrentIndex(ti)
                app.processEvents()
                sa = cp.tabs.widget(ti)
                inner = sa.widget()
                assert sa.geometry().width() <= cp.tabs.width()
                if app.platformName() != "offscreen":
                    assert inner.minimumSizeHint().width() <= sa.viewport().width()
        finally:
            win._force_quit = True
            win.close()
            app.processEvents()


def test_confirm_and_exit_quits_qapplication_with_tray_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QMessageBox
    from ui.main_window import MainWindow

    app = QApplication.instance() or QApplication([])
    cfg_mgr = ConfigManager(tmp_path / "cfg_tray_exit.json")
    win = MainWindow(
        config_manager=cfg_mgr,
        demo_mode=True,
        enable_tray=False,
        kiosk_mode=False,
    )
    quit_called = []
    monkeypatch.setattr(QApplication, "quit", lambda: quit_called.append(True))
    monkeypatch.setattr(
        QMessageBox, "question", lambda *a, **kw: QMessageBox.StandardButton.Yes
    )
    try:
        win._enable_tray = True
        win._confirm_and_exit()
        app.processEvents()
        assert win._force_quit is True
        assert bool(quit_called) is True
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()


def test_microscope_blank_frames_go_idle_and_recover(monkeypatch):
    state = {"phase": "blank"}
    blank_frame = np.zeros((120, 160, 3), dtype=np.uint8)
    valid_frame = np.full((120, 160, 3), 90, dtype=np.uint8)

    class FakeBlankCap:
        def __init__(self, idx, backend):
            self.opened = True

        def isOpened(self):
            return self.opened

        def set(self, prop, val):
            return True

        def get(self, prop):
            return 160

        def read(self):
            if not self.opened:
                return False, None
            if state["phase"] == "blank":
                return True, blank_frame.copy()
            return True, valid_frame.copy()

        def release(self):
            self.opened = False

    cam0 = CameraDevice(
        index=0,
        name="[0] 4K Micro (1BCF:2C99)",
        backend="dshow",
        raw_name="4K Micro",
        device_path=r"\\?\usb#micro",
        vid_pid="1BCF:2C99",
    )
    monkeypatch.setattr(ct_mod.cv2, "VideoCapture", FakeBlankCap)
    monkeypatch.setattr(ct_mod, "enumerate_cameras", lambda include_demo=False: [cam0])
    monkeypatch.setattr(MicroscopeThread, "RECONNECT_INTERVAL_SEC", 0.05)
    monkeypatch.setattr(MicroscopeThread, "STARTUP_WARMUP_SEC", 0.05)

    statuses = []
    thread = MicroscopeThread()
    thread.status_changed.connect(
        lambda txt, _fps: statuses.append(txt), Qt.ConnectionType.DirectConnection
    )
    thread.configure(0, 160, 120, 30, device_name="4K Micro", vid_pid="1BCF:2C99")
    thread.start()
    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if thread.is_idle() and not thread.is_connected() and any("Boşta" in s for s in statuses):
                break
            time.sleep(0.02)
        assert thread.is_idle() is True
        assert thread.is_connected() is False
        assert "Bekleniyor" in thread.get_connection_message()
        assert any("Boşta" in s for s in statuses)

        state["phase"] = "valid"
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if thread.is_connected() and not thread.is_idle() and thread.get_latest_frame()[0] is not None:
                break
            time.sleep(0.02)
        assert thread.is_connected() is True
        assert thread.is_idle() is False
        assert thread.get_latest_frame()[0] is not None
    finally:
        thread.stop()


def test_microscope_startup_warmup_prevents_premature_reset(monkeypatch):
    state = {"reads": 0, "released": 0, "powerline_calls": [], "cap_sets": []}
    blank_frame = np.zeros((120, 160, 3), dtype=np.uint8)
    valid_frame = np.full((120, 160, 3), 90, dtype=np.uint8)

    class FakeWarmupCap:
        def __init__(self, idx, backend):
            self.opened = True

        def isOpened(self):
            return self.opened

        def set(self, prop, val):
            state["cap_sets"].append((prop, val))
            return True

        def get(self, prop):
            return 160

        def read(self):
            if not self.opened:
                return False, None
            state["reads"] += 1
            if state["reads"] <= 20:
                return True, blank_frame.copy()
            return True, valid_frame.copy()

        def release(self):
            if self.opened:
                state["released"] += 1
            self.opened = False

    monkeypatch.setattr(ct_mod.cv2, "VideoCapture", FakeWarmupCap)
    monkeypatch.setattr(
        ct_mod,
        "set_dshow_powerline_frequency",
        lambda idx, hz=50: state["powerline_calls"].append((idx, hz)) or True,
    )
    monkeypatch.setattr(MicroscopeThread, "STARTUP_WARMUP_SEC", 2.0)

    thread = MicroscopeThread()
    thread.set_uvc_controls(0, 0, 50)
    thread.configure(0, 1920, 1080, 60, device_name="4K Micro", vid_pid="1BCF:2C99")
    thread.start()
    try:
        deadline = time.monotonic() + 3.0
        while time.monotonic() < deadline:
            if thread.is_connected() and thread.get_latest_frame()[0] is not None:
                break
            time.sleep(0.02)
        assert thread.is_connected() is True
        assert thread.is_idle() is False
        assert state["released"] == 0
        assert (0, 50) in state["powerline_calls"]

        # Verify brightness=0 is explicitly applied and open_driver_settings invokes CAP_PROP_SETTINGS
        thread.set_uvc_controls(0, 0, 50, contrast=45, wb_temp=4800, apply_brightness=True)
        thread.open_driver_settings()
        deadline = time.monotonic() + 2.0
        while time.monotonic() < deadline:
            if (ct_mod.cv2.CAP_PROP_SETTINGS, 1) in state["cap_sets"]:
                break
            time.sleep(0.02)
        assert (ct_mod.cv2.CAP_PROP_BRIGHTNESS, 0.0) in state["cap_sets"]
        assert (ct_mod.cv2.CAP_PROP_CONTRAST, 45.0) in state["cap_sets"]
        assert (ct_mod.cv2.CAP_PROP_WB_TEMPERATURE, 4800.0) in state["cap_sets"]
        assert (ct_mod.cv2.CAP_PROP_SETTINGS, 1) in state["cap_sets"]
    finally:
        thread.stop()


def test_thermal_prefers_msmf_radiometric_over_dshow_bgr(monkeypatch):
    from core.thermal_parser import ThermalParser

    # Simulate DirectShow returning BGR (384,256,3) and MSMF returning raw (1, 196608) uint8
    dshow_bgr = np.zeros((384, 256, 3), dtype=np.uint8)
    msmf_raw = np.zeros((384, 256, 2), dtype=np.uint8)
    raw_u16 = np.full((192, 256), int((25.0 + 273.15) * 64), dtype="<u2")
    raw_u16[40, 80] = int((78.0 + 273.15) * 64)
    msmf_raw[192:] = raw_u16.view(np.uint8).reshape(192, 256, 2)
    msmf_flat = msmf_raw.reshape(1, 196608)

    class FakeBackendCap:
        def __init__(self, idx, backend):
            self.backend = backend
            self.opened = True

        def isOpened(self):
            return self.opened

        def set(self, prop, val):
            return True

        def read(self):
            if self.backend == ct_mod.cv2.CAP_MSMF:
                return True, msmf_flat.copy()
            return True, dshow_bgr.copy()

        def release(self):
            self.opened = False

    monkeypatch.setattr(ct_mod.cv2, "VideoCapture", FakeBackendCap)
    monkeypatch.setattr(ThermalThread, "_resolve_msmf_index", staticmethod(lambda idx, p, vp: idx))

    thread = ThermalThread()
    thread.configure(1, device_name="USB Camera", vid_pid="0BDA:5830")
    thread.start()
    try:
        deadline = time.monotonic() + 3.0
        raw = None
        while time.monotonic() < deadline:
            raw, _ = thread.get_latest_raw()
            if thread.is_connected() and raw is not None:
                break
            time.sleep(0.02)
        assert thread.is_connected() is True
        assert raw is not None
        assert ThermalParser.is_radiometric_raw(raw) is True
        tf = ThermalParser.parse_frame(raw)
        assert tf.raw_radiometric is True
        assert tf.max_c > 75.0
        assert tf.max_pos == (80, 40)
    finally:
        thread.stop()


def test_app_icon_prefers_ico_and_app_user_model_id(monkeypatch):
    import sys

    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from utils.paths import app_icon_paths

    QApplication.instance() or QApplication([])
    paths = app_icon_paths()
    assert len(paths) >= 1
    assert paths[0].name == "app_icon.ico"

    icon = build_app_icon()
    assert icon.isNull() is False

    if sys.platform == "win32":
        assert set_windows_app_user_model_id() is True


def test_startup_maximized_and_tray_restore_preserves_maximized(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication
    from ui.main_window import MainWindow

    assert resolve_startup_show_mode(is_kiosk=False, start_hidden=False) == "maximized"
    assert resolve_startup_show_mode(is_kiosk=True, start_hidden=False) == "fullscreen"
    assert resolve_startup_show_mode(is_kiosk=False, start_hidden=True) == "hidden"

    app = QApplication.instance() or QApplication([])
    cfg_mgr = ConfigManager(tmp_path / "cfg_max.json")
    win = MainWindow(
        config_manager=cfg_mgr,
        demo_mode=True,
        enable_tray=False,
        kiosk_mode=False,
    )
    calls: list[str] = []
    monkeypatch.setattr(win, "showMaximized", lambda: calls.append("maximized"))
    monkeypatch.setattr(win, "showNormal", lambda: calls.append("normal"))
    try:
        win.enter_sleep_mode()
        win._restore_maximized = True
        win._restore_fullscreen = False
        win.wake_from_tray()
        assert calls == ["maximized"]
    finally:
        win._force_quit = True
        win.close()
        app.processEvents()
