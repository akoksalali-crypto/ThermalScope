"""Path resolution helpers for source execution and PyInstaller bundles."""

from __future__ import annotations

import sys
from pathlib import Path


def project_root() -> Path:
    """Return the workspace root directory when running from source."""
    return Path(__file__).resolve().parent.parent


def is_frozen() -> bool:
    """Return True when packaged with PyInstaller."""
    return bool(getattr(sys, "frozen", False))


def resource_path(rel_path: str | Path) -> Path:
    """Resolve bundled read-only asset paths via sys._MEIPASS or source root."""
    base = Path(getattr(sys, "_MEIPASS", project_root()))
    return base / rel_path


def app_icon_paths() -> list[Path]:
    """Return existing application icon paths in preference order (.ico first, then .png)."""
    candidates = [
        resource_path("assets/icons/app_icon.ico"),
        resource_path("assets/icons/app_icon.png"),
    ]
    return [p for p in candidates if p.exists()]


def app_root_dir() -> Path:
    """Return the writable runtime directory for config, captures, and reports."""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return project_root()


def config_path() -> Path:
    """Return path to the persistent config.json file."""
    return app_root_dir() / "config.json"


def captures_dir() -> Path:
    """Return (and ensure) the captures directory for PNG/MP4 media."""
    path = app_root_dir() / "captures"
    path.mkdir(parents=True, exist_ok=True)
    return path


def reports_dir() -> Path:
    """Return (and ensure) the reports directory for archived PDF reports."""
    path = app_root_dir() / "reports"
    path.mkdir(parents=True, exist_ok=True)
    return path


def data_dir() -> Path:
    """Return (and ensure) the writable runtime data directory."""
    path = app_root_dir() / "data"
    path.mkdir(parents=True, exist_ok=True)
    return path


def components_db_path() -> Path:
    """Return path to the local-first SQLite components database."""
    return data_dir() / "components.db"


def component_scans_dir() -> Path:
    """Return (and ensure) the ComponentLens scan archive directory."""
    path = captures_dir() / "component_scans"
    path.mkdir(parents=True, exist_ok=True)
    return path
