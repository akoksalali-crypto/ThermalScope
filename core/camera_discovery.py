"""Windows DirectShow / MSMF USB camera discovery with 3-layer VID/PID resolution."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional
import cv2

DEMO_MICROSCOPE_INDEX = -101
DEMO_THERMAL_INDEX = -102
WAITING_DEVICE_INDEX = -1

_P2PRO_KEYWORDS = (
    "p2",
    "infiray",
    "xtherm",
    "thermal",
    "t2",
    "256",
    "usb camera",
    "0bda",
)
_P2PRO_VID_PIDS = ("0BDA:5830", "0BDA:5840", "3474:")


@dataclass
class CameraDevice:
    index: int
    name: str
    backend: str  # "dshow", "msmf", or "demo"
    is_demo: bool = False
    is_likely_p2pro: bool = False
    raw_name: str = ""
    device_path: str = ""
    vid_pid: str = ""


def _is_likely_p2pro(name: str, vid_pid: str = "") -> bool:
    vp_up = vid_pid.upper()
    if vp_up and any(vp_up.startswith(prefix) or vp_up == prefix for prefix in _P2PRO_VID_PIDS):
        return True
    low = name.lower()
    return any(k in low for k in _P2PRO_KEYWORDS)


def enumerate_cameras(include_demo: bool = True, probe_limit: int = 6) -> list[CameraDevice]:
    """Enumerate Windows cameras with DirectShow names, hardware paths, and VID:PID."""
    devices: list[CameraDevice] = []
    seen_indices: set[int] = set()

    try:
        from cv2_enumerate_cameras import enumerate_cameras as enum_dshow

        for cam in enum_dshow(cv2.CAP_DSHOW):
            if cam.index in seen_indices:
                continue
            seen_indices.add(cam.index)
            raw_name = (cam.name or f"USB Kamera #{cam.index}").strip()
            dev_path = str(getattr(cam, "path", "") or "").strip()
            vid = getattr(cam, "vid", None)
            pid = getattr(cam, "pid", None)
            vid_pid = f"{vid:04X}:{pid:04X}" if (vid is not None and pid is not None) else ""
            suffix = f" ({vid_pid})" if vid_pid else ""
            devices.append(
                CameraDevice(
                    index=int(cam.index),
                    name=f"[{cam.index}] {raw_name}{suffix}",
                    backend="dshow",
                    is_demo=False,
                    is_likely_p2pro=_is_likely_p2pro(raw_name, vid_pid),
                    raw_name=raw_name,
                    device_path=dev_path,
                    vid_pid=vid_pid,
                )
            )
    except Exception:
        devices.clear()
        seen_indices.clear()

    if not devices:
        for idx in range(probe_limit):
            cap = cv2.VideoCapture(idx, cv2.CAP_DSHOW)
            try:
                if cap.isOpened():
                    raw_name = f"DirectShow Kamera #{idx}"
                    devices.append(
                        CameraDevice(
                            index=idx,
                            name=f"[{idx}] {raw_name}",
                            backend="dshow",
                            is_demo=False,
                            is_likely_p2pro=False,
                            raw_name=raw_name,
                            device_path="",
                            vid_pid="",
                        )
                    )
            finally:
                cap.release()

    if include_demo:
        devices.append(
            CameraDevice(
                index=DEMO_MICROSCOPE_INDEX,
                name="Demo: 4K PCB Mikroskop (Sanal)",
                backend="demo",
                is_demo=True,
                is_likely_p2pro=False,
                raw_name="Demo: 4K PCB Mikroskop (Sanal)",
            )
        )
        devices.append(
            CameraDevice(
                index=DEMO_THERMAL_INDEX,
                name="Demo: InfiRay P2 Pro Y16 (Sanal)",
                backend="demo",
                is_demo=True,
                is_likely_p2pro=True,
                raw_name="Demo: InfiRay P2 Pro Y16 (Sanal)",
            )
        )

    return devices


def resolve_camera_device(
    devices: list[CameraDevice],
    saved_index: int,
    saved_name: str = "",
    saved_path: str = "",
    saved_vid_pid: str = "",
    exclude_indices: Optional[set[int]] = None,
    prefer_p2pro: bool = False,
    allow_demo_fallback: bool = True,
) -> Optional[CameraDevice]:
    """Resolve a camera device across USB re-enumeration using 3-layer hardware matching."""
    excluded = exclude_indices or set()
    demo_target_idx = DEMO_THERMAL_INDEX if prefer_p2pro else DEMO_MICROSCOPE_INDEX

    if saved_index in (DEMO_MICROSCOPE_INDEX, DEMO_THERMAL_INDEX) and allow_demo_fallback:
        for d in devices:
            if d.index == saved_index:
                return d

    physical = [d for d in devices if not d.is_demo and d.index not in excluded]
    if not physical:
        if allow_demo_fallback:
            for d in devices:
                if d.index == demo_target_idx:
                    return d
        return None

    # Priority 1: Exact hardware device_path
    if saved_path:
        path_norm = saved_path.strip().lower()
        for d in physical:
            if d.device_path and d.device_path.strip().lower() == path_norm:
                return d

    # Priority 2: Exact VID:PID (tie-break by raw_name if multiple share VID:PID)
    if saved_vid_pid:
        vp_norm = saved_vid_pid.strip().upper()
        vp_matches = [d for d in physical if d.vid_pid.upper() == vp_norm]
        if vp_matches:
            if saved_name:
                name_low = saved_name.strip().lower()
                for d in vp_matches:
                    if d.raw_name.strip().lower() == name_low:
                        return d
            return vp_matches[0]

    # Priority 3: Case-insensitive raw_name or display name match
    if saved_name:
        target_low = saved_name.strip().lower()
        for d in physical:
            if d.raw_name.strip().lower() == target_low or d.name.strip().lower() == target_low:
                return d

    # Priority 4: Saved DirectShow index
    if saved_index >= 0:
        for d in physical:
            if d.index == saved_index:
                return d

    # Priority 5: Role heuristic (P2 Pro vs Microscope)
    for d in physical:
        if d.is_likely_p2pro == prefer_p2pro:
            return d

    # Priority 6: Remaining physical camera
    return physical[0]
