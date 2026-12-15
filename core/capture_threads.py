"""Threaded camera capture workers with 15-frame USB Watchdog & auto-reconnect."""

from __future__ import annotations

import threading
import time
from typing import Optional

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from core.camera_discovery import (
    DEMO_MICROSCOPE_INDEX,
    DEMO_THERMAL_INDEX,
    WAITING_DEVICE_INDEX,
    enumerate_cameras,
    resolve_camera_device,
)
from core.demo_simulator import DemoMicroscopeGenerator, DemoP2ProGenerator

WAITING_MESSAGE = "Kamera Bağlantısı Bekleniyor / Yeniden Bağlanıyor..."


class MicroscopeThread(QThread):
    """Captures 4K/FHD/HD MJPG frames with USB disconnect Watchdog & auto-reconnect."""

    status_changed = Signal(str, float)  # status text, measured fps
    error_occurred = Signal(str)
    connection_state_changed = Signal(bool, str)  # connected, message
    device_rebound = Signal(object)  # CameraDevice when index changes on reconnect

    MAX_CONSECUTIVE_FAILURES = 15
    RECONNECT_INTERVAL_SEC = 2.0

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cfg_event = threading.Event()
        self._running = True
        self._sleeping = False
        self._reconfigure = True

        self._device_index: int = DEMO_MICROSCOPE_INDEX
        self._device_name: str = ""
        self._device_path: str = ""
        self._vid_pid: str = ""
        self._kiosk_strict: bool = False
        self._exclude_indices: set[int] = set()
        self._width: int = 1920
        self._height: int = 1080
        self._target_fps: int = 60

        self._latest_frame: Optional[np.ndarray] = None
        self._measured_fps: float = 0.0
        self._connected: bool = True
        self._conn_msg: str = ""
        self._demo = DemoMicroscopeGenerator()

    def configure(
        self,
        device_index: int,
        width: int,
        height: int,
        fps: int,
        device_name: str = "",
        device_path: str = "",
        vid_pid: str = "",
        kiosk_strict: bool = False,
        exclude_indices: Optional[set[int]] = None,
    ) -> None:
        with self._lock:
            self._device_index = int(device_index)
            self._width = int(width)
            self._height = int(height)
            self._target_fps = max(1, int(fps))
            self._device_name = device_name
            self._device_path = device_path
            self._vid_pid = vid_pid
            self._kiosk_strict = bool(kiosk_strict)
            if exclude_indices is not None:
                self._exclude_indices = set(exclude_indices)
            self._reconfigure = True
        self._cfg_event.set()

    def set_exclude_indices(self, indices: set[int]) -> None:
        with self._lock:
            self._exclude_indices = set(indices)

    def set_sleeping(self, sleeping: bool) -> None:
        with self._lock:
            if self._sleeping != sleeping:
                self._sleeping = bool(sleeping)
                self._reconfigure = True
        self._cfg_event.set()

    def set_demo_fault(self, active: bool) -> None:
        self._demo.set_fault_active(active)

    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    def get_connection_message(self) -> str:
        with self._lock:
            return self._conn_msg

    def get_latest_frame(self) -> tuple[Optional[np.ndarray], float, tuple[int, int]]:
        with self._lock:
            frame = self._latest_frame
            fps = self._measured_fps
            dims = (self._width, self._height)
        return frame, fps, dims

    def stop(self) -> None:
        self._running = False
        self._cfg_event.set()
        self.wait(3000)

    def _set_conn_state(self, connected: bool, msg: str) -> None:
        changed = False
        with self._lock:
            if self._connected != connected or self._conn_msg != msg:
                self._connected = connected
                self._conn_msg = msg
                changed = True
            if not connected:
                self._latest_frame = None
                self._measured_fps = 0.0
        if changed:
            self.connection_state_changed.emit(connected, msg)

    def _open_live_capture(
        self, index: int, width: int, height: int, fps: int
    ) -> Optional[cv2.VideoCapture]:
        if index < 0:
            return None
        cap = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        if not cap.isOpened():
            cap.release()
            return None
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, float(width))
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, float(height))
        cap.set(cv2.CAP_PROP_FPS, float(fps))
        cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
        return cap

    def _resolve_reconnected_index(
        self,
        dev_idx: int,
        dev_name: str,
        dev_path: str,
        vid_pid: str,
        exclude_indices: set[int],
    ) -> int:
        devices = enumerate_cameras(include_demo=False)
        if not devices:
            return -1 if (dev_idx < 0 or dev_idx in exclude_indices) else dev_idx
        matched = resolve_camera_device(
            devices,
            saved_index=dev_idx,
            saved_name=dev_name,
            saved_path=dev_path,
            saved_vid_pid=vid_pid,
            exclude_indices=exclude_indices,
            prefer_p2pro=False,
            allow_demo_fallback=False,
        )
        if matched is None:
            return -1
        rebound_dev: Optional[CameraDevice] = None
        with self._lock:
            if (
                self._reconfigure
                or self._sleeping
                or self._device_index != dev_idx
                or self._device_index in (DEMO_MICROSCOPE_INDEX, DEMO_THERMAL_INDEX)
            ):
                return -1
            if matched.index != dev_idx:
                self._device_index = matched.index
                self._device_name = matched.raw_name or matched.name
                self._device_path = matched.device_path
                self._vid_pid = matched.vid_pid
                rebound_dev = matched
        if rebound_dev is not None:
            self.device_rebound.emit(rebound_dev)
        return matched.index

    def run(self) -> None:
        cap: Optional[cv2.VideoCapture] = None
        fps_count = 0
        fps_t0 = time.perf_counter()
        consecutive_failures = 0
        tried_direct_open = False

        while self._running:
            with self._lock:
                sleeping = self._sleeping
                reconf = self._reconfigure
                dev_idx = self._device_index
                dev_name = self._device_name
                dev_path = self._device_path
                vid_pid = self._vid_pid
                width = self._width
                height = self._height
                target_fps = self._target_fps
                if reconf:
                    self._reconfigure = False

            if sleeping:
                if cap is not None:
                    cap.release()
                    cap = None
                consecutive_failures = 0
                tried_direct_open = False
                self.status_changed.emit("Mikroskop: Uykuda", 0.0)
                self._cfg_event.wait(0.25)
                self._cfg_event.clear()
                continue

            if reconf:
                if cap is not None:
                    cap.release()
                    cap = None
                consecutive_failures = 0
                tried_direct_open = False
                fps_count = 0
                fps_t0 = 0.0

            if dev_idx == DEMO_MICROSCOPE_INDEX:
                self._set_conn_state(True, "")
                t_start = time.perf_counter()
                frame = self._demo.read_frame(width, height)
                with self._lock:
                    self._latest_frame = frame
                fps_count += 1
                now = time.perf_counter()
                if now - fps_t0 >= 0.75:
                    meas = fps_count / (now - fps_t0)
                    with self._lock:
                        self._measured_fps = meas
                    self.status_changed.emit(f"Demo Mikroskop ({width}x{height})", meas)
                    fps_count = 0
                    fps_t0 = now
                eff_cap = min(target_fps, 30 if width >= 3840 else 45)
                dt = time.perf_counter() - t_start
                sleep_s = max(0.002, (1.0 / eff_cap) - dt)
                self.msleep(int(sleep_s * 1000))
                continue

            # Waiting or disconnected live camera -> Watchdog reconnect loop
            if cap is None:
                if not tried_direct_open and dev_idx >= 0 and dev_idx != WAITING_DEVICE_INDEX:
                    tried_direct_open = True
                    cap = self._open_live_capture(dev_idx, width, height, target_fps)

                if cap is None:
                    self._set_conn_state(False, WAITING_MESSAGE)
                    self.status_changed.emit("Mikroskop: Bağlantı Bekleniyor...", 0.0)
                    self._cfg_event.wait(self.RECONNECT_INTERVAL_SEC)
                    self._cfg_event.clear()
                    if not self._running:
                        break
                    with self._lock:
                        if (
                            self._sleeping
                            or self._reconfigure
                            or self._device_index == DEMO_MICROSCOPE_INDEX
                        ):
                            continue
                        cur_idx = self._device_index
                        cur_name = self._device_name
                        cur_path = self._device_path
                        cur_vp = self._vid_pid
                        cur_excl = set(self._exclude_indices)
                    target_idx = self._resolve_reconnected_index(
                        cur_idx, cur_name, cur_path, cur_vp, cur_excl
                    )
                    if target_idx >= 0:
                        with self._lock:
                            still_valid = not (
                                self._reconfigure
                                or self._sleeping
                                or self._device_index == DEMO_MICROSCOPE_INDEX
                            )
                        if still_valid:
                            cap = self._open_live_capture(target_idx, width, height, target_fps)
                            if cap is not None:
                                consecutive_failures = 0
                                self._set_conn_state(True, "")
                    continue

                consecutive_failures = 0
                self._set_conn_state(True, "")
                actual_w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH)) or width
                actual_h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT)) or height
                self.status_changed.emit(f"Mikroskop ({actual_w}x{actual_h} MJPG)", 0.0)

            ok, frame = cap.read()
            if not ok or frame is None or frame.size == 0:
                consecutive_failures += 1
                if consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES:
                    cap.release()
                    cap = None
                    consecutive_failures = 0
                    tried_direct_open = True
                    self._set_conn_state(False, WAITING_MESSAGE)
                    self.status_changed.emit(
                        "Mikroskop: Bağlantı Koptu — Yeniden Bağlanıyor...", 0.0
                    )
                    self.error_occurred.emit(
                        f"Mikroskop bağlantısı koptu (#{dev_idx}). Yeniden bağlanılıyor..."
                    )
                else:
                    self.msleep(15)
                continue

            consecutive_failures = 0
            self._set_conn_state(True, "")
            with self._lock:
                self._latest_frame = frame

            fps_count += 1
            now = time.perf_counter()
            if now - fps_t0 >= 0.75:
                meas = fps_count / (now - fps_t0)
                with self._lock:
                    self._measured_fps = meas
                actual_h, actual_w = frame.shape[:2]
                self.status_changed.emit(f"Mikroskop ({actual_w}x{actual_h} MJPG)", meas)
                fps_count = 0
                fps_t0 = now

        if cap is not None:
            cap.release()


class ThermalThread(QThread):
    """Captures raw 256x384 InfiRay P2 Pro frames with USB Watchdog & auto-reconnect."""

    status_changed = Signal(str, float, bool)  # text, fps, is_radiometric
    error_occurred = Signal(str)
    connection_state_changed = Signal(bool, str)
    device_rebound = Signal(object)

    MAX_CONSECUTIVE_FAILURES = 15
    RECONNECT_INTERVAL_SEC = 2.0

    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        self._lock = threading.Lock()
        self._cfg_event = threading.Event()
        self._running = True
        self._sleeping = False
        self._reconfigure = True

        self._device_index: int = DEMO_THERMAL_INDEX
        self._device_name: str = ""
        self._device_path: str = ""
        self._vid_pid: str = ""
        self._kiosk_strict: bool = False
        self._exclude_indices: set[int] = set()

        self._latest_raw: Optional[np.ndarray] = None
        self._measured_fps: float = 0.0
        self._connected: bool = True
        self._conn_msg: str = ""
        self._demo = DemoP2ProGenerator()

    def configure(
        self,
        device_index: int,
        device_name: str = "",
        device_path: str = "",
        vid_pid: str = "",
        kiosk_strict: bool = False,
        exclude_indices: Optional[set[int]] = None,
    ) -> None:
        with self._lock:
            self._device_index = int(device_index)
            self._device_name = device_name
            self._device_path = device_path
            self._vid_pid = vid_pid
            self._kiosk_strict = bool(kiosk_strict)
            if exclude_indices is not None:
                self._exclude_indices = set(exclude_indices)
            self._reconfigure = True
        self._cfg_event.set()

    def set_exclude_indices(self, indices: set[int]) -> None:
        with self._lock:
            self._exclude_indices = set(indices)

    def set_sleeping(self, sleeping: bool) -> None:
        with self._lock:
            if self._sleeping != sleeping:
                self._sleeping = bool(sleeping)
                self._reconfigure = True
        self._cfg_event.set()

    def set_demo_fault(self, active: bool) -> None:
        self._demo.set_fault_active(active)

    def is_connected(self) -> bool:
        with self._lock:
            return self._connected

    def get_connection_message(self) -> str:
        with self._lock:
            return self._conn_msg

    def get_latest_raw(self) -> tuple[Optional[np.ndarray], float]:
        with self._lock:
            return self._latest_raw, self._measured_fps

    def stop(self) -> None:
        self._running = False
        self._cfg_event.set()
        self.wait(3000)

    def _set_conn_state(self, connected: bool, msg: str) -> None:
        changed = False
        with self._lock:
            if self._connected != connected or self._conn_msg != msg:
                self._connected = connected
                self._conn_msg = msg
                changed = True
            if not connected:
                self._latest_raw = None
                self._measured_fps = 0.0
        if changed:
            self.connection_state_changed.emit(connected, msg)

    def _open_p2pro_capture(
        self, index: int
    ) -> tuple[Optional[cv2.VideoCapture], str, Optional[np.ndarray]]:
        """Try DirectShow with CONVERT_RGB=0 first, then fall back to MSMF."""
        if index < 0:
            return None, "", None
        for backend, label in ((cv2.CAP_DSHOW, "DSHOW"), (cv2.CAP_MSMF, "MSMF")):
            cap = cv2.VideoCapture(index, backend)
            if not cap.isOpened():
                cap.release()
                continue
            cap.set(cv2.CAP_PROP_CONVERT_RGB, 0)
            cap.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            ok, probe = cap.read()
            if ok and probe is not None and probe.size > 0:
                return cap, label, probe
            cap.release()
        return None, "", None

    def _resolve_reconnected_index(
        self,
        dev_idx: int,
        dev_name: str,
        dev_path: str,
        vid_pid: str,
        exclude_indices: set[int],
    ) -> int:
        devices = enumerate_cameras(include_demo=False)
        if not devices:
            return -1 if (dev_idx < 0 or dev_idx in exclude_indices) else dev_idx
        matched = resolve_camera_device(
            devices,
            saved_index=dev_idx,
            saved_name=dev_name,
            saved_path=dev_path,
            saved_vid_pid=vid_pid,
            exclude_indices=exclude_indices,
            prefer_p2pro=True,
            allow_demo_fallback=False,
        )
        if matched is None:
            return -1
        rebound_dev: Optional[CameraDevice] = None
        with self._lock:
            if (
                self._reconfigure
                or self._sleeping
                or self._device_index != dev_idx
                or self._device_index in (DEMO_MICROSCOPE_INDEX, DEMO_THERMAL_INDEX)
            ):
                return -1
            if matched.index != dev_idx:
                self._device_index = matched.index
                self._device_name = matched.raw_name or matched.name
                self._device_path = matched.device_path
                self._vid_pid = matched.vid_pid
                rebound_dev = matched
        if rebound_dev is not None:
            self.device_rebound.emit(rebound_dev)
        return matched.index

    def run(self) -> None:
        cap: Optional[cv2.VideoCapture] = None
        backend_label = ""
        fps_count = 0
        fps_t0 = time.perf_counter()
        consecutive_failures = 0
        tried_direct_open = False

        while self._running:
            with self._lock:
                sleeping = self._sleeping
                reconf = self._reconfigure
                dev_idx = self._device_index
                dev_name = self._device_name
                dev_path = self._device_path
                vid_pid = self._vid_pid
                if reconf:
                    self._reconfigure = False

            if sleeping:
                if cap is not None:
                    cap.release()
                    cap = None
                consecutive_failures = 0
                tried_direct_open = False
                self.status_changed.emit("Termal: Uykuda", 0.0, False)
                self._cfg_event.wait(0.25)
                self._cfg_event.clear()
                continue

            if reconf:
                if cap is not None:
                    cap.release()
                    cap = None
                consecutive_failures = 0
                tried_direct_open = False
                fps_count = 0
                fps_t0 = 0.0

            if dev_idx == DEMO_THERMAL_INDEX:
                self._set_conn_state(True, "")
                t0 = time.perf_counter()
                raw = self._demo.read_raw_frame()
                with self._lock:
                    self._latest_raw = raw
                fps_count += 1
                now = time.perf_counter()
                if now - fps_t0 >= 0.75:
                    meas = fps_count / (now - fps_t0)
                    with self._lock:
                        self._measured_fps = meas
                    self.status_changed.emit("Demo P2 Pro (256x384 Y16)", meas, True)
                    fps_count = 0
                    fps_t0 = now
                dt = time.perf_counter() - t0
                sleep_s = max(0.005, (1.0 / 25.0) - dt)
                self.msleep(int(sleep_s * 1000))
                continue

            if cap is None:
                probe_frame: Optional[np.ndarray] = None
                if not tried_direct_open and dev_idx >= 0 and dev_idx != WAITING_DEVICE_INDEX:
                    tried_direct_open = True
                    cap, backend_label, probe_frame = self._open_p2pro_capture(dev_idx)

                if cap is None:
                    self._set_conn_state(False, WAITING_MESSAGE)
                    self.status_changed.emit("Termal: Bağlantı Bekleniyor...", 0.0, False)
                    self._cfg_event.wait(self.RECONNECT_INTERVAL_SEC)
                    self._cfg_event.clear()
                    if not self._running:
                        break
                    with self._lock:
                        if (
                            self._sleeping
                            or self._reconfigure
                            or self._device_index == DEMO_THERMAL_INDEX
                        ):
                            continue
                        cur_idx = self._device_index
                        cur_name = self._device_name
                        cur_path = self._device_path
                        cur_vp = self._vid_pid
                        cur_excl = set(self._exclude_indices)
                    target_idx = self._resolve_reconnected_index(
                        cur_idx, cur_name, cur_path, cur_vp, cur_excl
                    )
                    if target_idx >= 0:
                        with self._lock:
                            still_valid = not (
                                self._reconfigure
                                or self._sleeping
                                or self._device_index == DEMO_THERMAL_INDEX
                            )
                        if still_valid:
                            cap, backend_label, probe_frame = self._open_p2pro_capture(target_idx)
                            if cap is not None:
                                consecutive_failures = 0
                                self._set_conn_state(True, "")
                                if probe_frame is not None:
                                    with self._lock:
                                        self._latest_raw = probe_frame
                    continue

                consecutive_failures = 0
                self._set_conn_state(True, "")
                if probe_frame is not None:
                    with self._lock:
                        self._latest_raw = probe_frame

            ok, raw = cap.read()
            if not ok or raw is None or raw.size == 0:
                consecutive_failures += 1
                if consecutive_failures >= self.MAX_CONSECUTIVE_FAILURES:
                    cap.release()
                    cap = None
                    consecutive_failures = 0
                    tried_direct_open = True
                    self._set_conn_state(False, WAITING_MESSAGE)
                    self.status_changed.emit(
                        "Termal: Bağlantı Koptu — Yeniden Bağlanıyor...", 0.0, False
                    )
                    self.error_occurred.emit(
                        f"Termal kamera bağlantısı koptu (#{dev_idx}). Yeniden bağlanılıyor..."
                    )
                else:
                    self.msleep(15)
                continue

            consecutive_failures = 0
            self._set_conn_state(True, "")
            with self._lock:
                self._latest_raw = raw

            fps_count += 1
            now = time.perf_counter()
            if now - fps_t0 >= 0.75:
                meas = fps_count / (now - fps_t0)
                with self._lock:
                    self._measured_fps = meas
                is_p2 = (
                    (raw.ndim == 3 and raw.shape[:2] == (384, 256) and raw.shape[2] == 2)
                    or (raw.ndim == 2 and raw.shape == (1, 196608))
                    or (raw.ndim == 2 and raw.shape == (384, 256))
                )
                mode_str = "P2 Pro Y16" if is_p2 else "Standart UVC"
                self.status_changed.emit(f"{mode_str} ({backend_label})", meas, is_p2)
                fps_count = 0
                fps_t0 = now

        if cap is not None:
            cap.release()
