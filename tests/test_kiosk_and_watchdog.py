"""Tests for 3-layer camera resolution, USB Watchdog auto-reconnect, waiting panels, and Kiosk mode."""

import time
import numpy as np
import pytest
from PySide6.QtCore import Qt

import core.capture_threads as ct_mod
from core.camera_discovery import (
    DEMO_MICROSCOPE_INDEX,
    CameraDevice,
    resolve_camera_device,
)
from core.capture_threads import MicroscopeThread, ThermalThread
from core.compositor import CompositeState, CompositorEngine, DisplayMode
from core.config_manager import ConfigManager
from main import parse_args, resolve_kiosk_mode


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
