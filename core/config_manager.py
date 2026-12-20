"""Persistent JSON configuration manager for ThermalScope."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
from typing import Any

from utils.paths import config_path

RESOLUTION_PRESETS: list[tuple[str, int, int, int]] = [
    ("3840x2160 @ 30fps (4K 16:9)", 3840, 2160, 30),
    ("1920x1080 @ 60fps (FHD 16:9)", 1920, 1080, 60),
    ("1280x720 @ 60fps (HD 16:9)", 1280, 720, 60),
    ("2592x1944 @ 15fps (5MP 4:3)", 2592, 1944, 15),
    ("1600x1200 @ 30fps (4:3)", 1600, 1200, 30),
    ("1280x960 @ 30fps (4:3)", 1280, 960, 30),
]


@dataclass
class CameraConfig:
    microscope_index: int = -101
    microscope_name: str = "Demo: 4K PCB Mikroskop (Sanal)"
    microscope_device_name: str = ""
    microscope_device_path: str = ""
    microscope_vid_pid: str = ""
    microscope_width: int = 1920
    microscope_height: int = 1080
    microscope_fps: int = 60
    microscope_aspect_mode: str = "fit"  # "fit", "fill", "stretch"
    microscope_flip_h: bool = False
    microscope_flip_v: bool = False
    microscope_rotation: int = 0
    microscope_brightness: int = 0
    microscope_exposure: int = 0
    microscope_contrast: int = -1
    microscope_saturation: int = -1
    microscope_sharpness: int = -1
    microscope_wb_temp: int = 0
    microscope_powerline_hz: int = 50
    microscope_safe_startup_1080p: bool = True
    auto_power_by_mode: bool = True
    thermal_index: int = -102
    thermal_name: str = "Demo: InfiRay P2 Pro Y16 (Sanal)"
    thermal_device_name: str = ""
    thermal_device_path: str = ""
    thermal_vid_pid: str = ""
    thermal_flip_h: bool = False
    thermal_flip_v: bool = False
    thermal_rotation: int = 0
    thermal_aspect_mode: str = "fit"  # "fit" (preserve ratio), "fill" (crop), "stretch"


@dataclass
class ThermalConfig:
    palette: str = "Ironbow"
    opacity: float = 0.55
    emissivity: float = 0.95
    ambient_c: float = 24.0
    offset_c: float = 0.0
    alarm_enabled: bool = True
    alarm_threshold_c: float = 65.0
    hotspot_enabled: bool = True
    isotherm_enabled: bool = False
    isotherm_threshold_c: float = 45.0
    msx_enabled: bool = False
    msx_strength: float = 0.35
    colorbar_enabled: bool = True
    span_lock_enabled: bool = False
    span_min_c: float = 20.0
    span_max_c: float = 90.0
    alarm_sound_enabled: bool = False
    alarm_auto_snapshot: bool = False
    reticle_enabled: bool = True
    reticle_sample_size: int = 3
    curve_panel_visible: bool = True
    curve_window_sec: int = 60
    curve_auto_trigger: bool = False
    peak_hold_enabled: bool = False
    peak_hold_decay_sec: float = 10.0


@dataclass
class AlignmentProfile:
    name: str = "Varsayılan"
    mode: str = "affine"  # "affine" or "homography"
    offset_x: float = 0.0
    offset_y: float = 0.0
    scale: float = 1.0
    rotation_deg: float = 0.0
    flip_h: bool = False
    flip_v: bool = False
    # Normalized 0..1 destination quad corners [TL, TR, BR, BL] on microscope canvas
    homography_dst_norm: list[list[float]] = field(
        default_factory=lambda: [
            [0.125, 0.0],
            [0.875, 0.0],
            [0.875, 1.0],
            [0.125, 1.0],
        ]
    )


@dataclass
class RulerProfile:
    name: str = "Genel PCB (1x)"
    px_per_mm: float = 80.0
    calibrated_width: int = 1920
    calibrated_height: int = 1080
    grid_enabled: bool = False
    grid_spacing_mm: float = 1.0


@dataclass
class ReportDefaults:
    company_name: str = "ThermalScope Elektronik Lab"
    technician: str = "Baş Teknisyen"
    logo_path: str = ""
    recent_devices: list[str] = field(default_factory=list)
    recent_faults: list[str] = field(default_factory=list)
    recent_repairs: list[str] = field(default_factory=list)

    @staticmethod
    def push_mru(items: list[str], value: str, max_items: int = 12) -> list[str]:
        clean = str(value).strip()
        base = [str(x).strip() for x in items if str(x).strip()]
        if not clean:
            return base[:max_items]
        key = clean.lower()
        deduped = [clean] + [x for x in base if x.lower() != key]
        return deduped[:max_items]


@dataclass
class ComponentLensConfig:
    api_enabled: bool = True
    api_host: str = "127.0.0.1"
    api_port: int = 8766
    vision_backend: str = "openai_compat"
    vision_base_url: str = "https://generativelanguage.googleapis.com/v1beta/openai"
    vision_provider_id: str = ""
    vision_model: str = "gemini-2.5-flash-lite"
    vision_username: str = ""
    vision_api_key: str = ""
    vision_timeout_sec: float = 90.0
    vision_proxy_url: str = ""  # Deprecated alias kept for old config.json compatibility
    roi_width_ratio: float = 0.34
    roi_height_ratio: float = 0.28
    auto_rotate_ocr: bool = True
    burst_frame_count: int = 4
    auto_uvc_ocr_preset: bool = False
    keep_thermal_active: bool = True
    keep_panel_open_after_exit: bool = True
    inventory_endpoint_url: str = "http://127.0.0.1:8765"
    inventory_api_token: str = ""


@dataclass
class AppConfig:
    kiosk_mode: bool = False
    display_mode: str = "OVERLAY"
    swap_camera_panels: bool = False
    split_ratio: float = 0.5
    pip_rect_norm: list[float] = field(default_factory=lambda: [0.66, 0.62, 0.31, 0.34])
    active_alignment_profile: str = "Varsayılan"
    active_ruler_profile: str = "Genel PCB (1x)"
    camera: CameraConfig = field(default_factory=CameraConfig)
    thermal: ThermalConfig = field(default_factory=ThermalConfig)
    alignment_profiles: dict[str, AlignmentProfile] = field(
        default_factory=lambda: {"Varsayılan": AlignmentProfile(name="Varsayılan")}
    )
    ruler_profiles: dict[str, RulerProfile] = field(
        default_factory=lambda: {
            "Genel PCB (1x)": RulerProfile(name="Genel PCB (1x)", px_per_mm=80.0),
            "SMD Yakın (2x)": RulerProfile(name="SMD Yakın (2x)", px_per_mm=160.0),
        }
    )
    report_defaults: ReportDefaults = field(default_factory=ReportDefaults)
    component_lens: ComponentLensConfig = field(default_factory=ComponentLensConfig)

    def current_alignment(self) -> AlignmentProfile:
        if self.active_alignment_profile in self.alignment_profiles:
            return self.alignment_profiles[self.active_alignment_profile]
        first = next(iter(self.alignment_profiles.values()))
        self.active_alignment_profile = first.name
        return first

    def current_ruler(self) -> RulerProfile:
        if self.active_ruler_profile in self.ruler_profiles:
            return self.ruler_profiles[self.active_ruler_profile]
        first = next(iter(self.ruler_profiles.values()))
        self.active_ruler_profile = first.name
        return first


def _filter_dataclass(cls: type, data: dict[str, Any]) -> Any:
    valid = {f for f in cls.__dataclass_fields__}
    return cls(**{k: v for k, v in data.items() if k in valid})


class ConfigManager:
    """Loads and atomically persists AppConfig to config.json."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else config_path()
        self.config = AppConfig()

    def load(self) -> AppConfig:
        if not self.path.exists():
            self.config = AppConfig()
            return self.config

        try:
            raw = json.loads(self.path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            self.config = AppConfig()
            return self.config

        if not isinstance(raw, dict):
            self.config = AppConfig()
            return self.config

        cfg = AppConfig()
        cfg.kiosk_mode = bool(raw.get("kiosk_mode", cfg.kiosk_mode))
        cfg.display_mode = str(raw.get("display_mode", cfg.display_mode))
        cfg.swap_camera_panels = bool(raw.get("swap_camera_panels", cfg.swap_camera_panels))
        try:
            cfg.split_ratio = max(0.30, min(0.70, float(raw.get("split_ratio", cfg.split_ratio) or 0.5)))
        except (TypeError, ValueError):
            cfg.split_ratio = 0.5
        pip = raw.get("pip_rect_norm")
        if isinstance(pip, list) and len(pip) == 4:
            cfg.pip_rect_norm = [float(x) for x in pip]
        cfg.active_alignment_profile = str(
            raw.get("active_alignment_profile", cfg.active_alignment_profile)
        )
        cfg.active_ruler_profile = str(
            raw.get("active_ruler_profile", cfg.active_ruler_profile)
        )

        if isinstance(raw.get("camera"), dict):
            cfg.camera = _filter_dataclass(CameraConfig, raw["camera"])
        if isinstance(raw.get("thermal"), dict):
            cfg.thermal = _filter_dataclass(ThermalConfig, raw["thermal"])
        if isinstance(raw.get("component_lens"), dict):
            cfg.component_lens = _filter_dataclass(ComponentLensConfig, raw["component_lens"])
            cl = cfg.component_lens
            old_url = str(cl.vision_base_url or "").strip()
            if cl.vision_backend == "opencode" or old_url in (
                "",
                "http://127.0.0.1:4096",
                "http://127.0.0.1:28894",
            ):
                cl.vision_backend = "openai_compat"
                cl.vision_base_url = "https://generativelanguage.googleapis.com/v1beta/openai"
                cl.vision_provider_id = ""
                cl.vision_username = ""
                if not cl.vision_model or "gemini" not in cl.vision_model.lower():
                    cl.vision_model = "gemini-2.5-flash-lite"
        if isinstance(raw.get("report_defaults"), dict):
            cfg.report_defaults = _filter_dataclass(ReportDefaults, raw["report_defaults"])
            rd = cfg.report_defaults
            for attr in ("recent_devices", "recent_faults", "recent_repairs"):
                val = getattr(rd, attr, [])
                if isinstance(val, list):
                    setattr(rd, attr, [str(x).strip() for x in val if str(x).strip()][:12])
                else:
                    setattr(rd, attr, [])

        align_raw = raw.get("alignment_profiles")
        if isinstance(align_raw, dict) and align_raw:
            parsed_align: dict[str, AlignmentProfile] = {}
            for name, pdata in align_raw.items():
                if isinstance(pdata, dict):
                    prof = _filter_dataclass(AlignmentProfile, pdata)
                    prof.name = name
                    parsed_align[name] = prof
            if parsed_align:
                cfg.alignment_profiles = parsed_align

        ruler_raw = raw.get("ruler_profiles")
        if isinstance(ruler_raw, dict) and ruler_raw:
            parsed_ruler: dict[str, RulerProfile] = {}
            for name, rdata in ruler_raw.items():
                if isinstance(rdata, dict):
                    prof = _filter_dataclass(RulerProfile, rdata)
                    prof.name = name
                    parsed_ruler[name] = prof
            if parsed_ruler:
                cfg.ruler_profiles = parsed_ruler

        self.config = cfg
        return self.config

    def save(self) -> Path:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = asdict(self.config)
        tmp_path = self.path.with_suffix(".tmp")
        tmp_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        os.replace(tmp_path, self.path)
        return self.path
