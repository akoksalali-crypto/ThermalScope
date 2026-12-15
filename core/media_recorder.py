"""PNG screenshot and asynchronous bounded-queue MP4 video recording."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import queue
import time
from typing import Optional

import cv2
import numpy as np
from PySide6.QtCore import QThread, Signal

from utils.paths import captures_dir


def save_screenshot_png(
    bgr_frame: np.ndarray, directory: Path | None = None
) -> Path:
    """Save a BGR frame as a timestamped PNG inside captures/."""
    target_dir = directory if directory is not None else captures_dir()
    target_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S_%f")[:-3]
    out_path = target_dir / f"ThermalScope_{ts}.png"
    ok, encoded = cv2.imencode(".png", bgr_frame)
    if not ok:
        raise RuntimeError("PNG kodlama hatası.")
    out_path.write_bytes(encoded.tobytes())
    return out_path


class VideoWriterThread(QThread):
    """Non-blocking MP4 recorder consuming composed frames from a bounded queue."""

    recording_stopped = Signal(str)
    error_occurred = Signal(str)

    def __init__(self, fps: float = 25.0, directory: Path | None = None, parent=None) -> None:
        super().__init__(parent)
        self._fps = max(5.0, float(fps))
        self._dir = directory if directory is not None else captures_dir()
        self._queue: queue.Queue[Optional[np.ndarray]] = queue.Queue(maxsize=16)
        self._running = False
        self.output_path: Optional[Path] = None
        self.start_time: float = 0.0

    def start_recording(self) -> Path:
        self._dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now().strftime("%Y%m%d_%H%M%S")
        self.output_path = self._dir / f"ThermalScope_{ts}.mp4"
        self._running = True
        self.start_time = time.monotonic()
        self.start()
        return self.output_path

    def enqueue_frame(self, bgr_frame: np.ndarray) -> None:
        if not self._running:
            return
        frame_copy = bgr_frame.copy()
        try:
            self._queue.put_nowait(frame_copy)
        except queue.Full:
            # Drop oldest queued frame so UI/live stream never stalls
            try:
                self._queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._queue.put_nowait(frame_copy)
            except queue.Full:
                pass

    def stop_recording(self) -> None:
        self._running = False
        try:
            self._queue.put_nowait(None)
        except queue.Full:
            pass
        self.wait(3000)

    def run(self) -> None:
        writer: Optional[cv2.VideoWriter] = None
        target_size: Optional[tuple[int, int]] = None

        try:
            while self._running or not self._queue.empty():
                try:
                    frame = self._queue.get(timeout=0.1)
                except queue.Empty:
                    continue
                if frame is None:
                    break

                h, w = frame.shape[:2]
                if writer is None:
                    target_size = (w - (w % 2), h - (h % 2))
                    fourcc = cv2.VideoWriter_fourcc(*"mp4v")
                    writer = cv2.VideoWriter(
                        str(self.output_path), fourcc, self._fps, target_size
                    )
                    if not writer.isOpened():
                        self.error_occurred.emit("MP4 VideoWriter başlatılamadı.")
                        break

                if target_size is not None and (w, h) != target_size:
                    frame = cv2.resize(frame, target_size, interpolation=cv2.INTER_AREA)
                writer.write(frame)
        finally:
            if writer is not None:
                writer.release()
            self._running = False
            if self.output_path is not None:
                self.recording_stopped.emit(str(self.output_path))
