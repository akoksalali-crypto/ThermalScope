"""Entry point for ThermalScope (Desktop & Kiosk dual-mode)."""

from __future__ import annotations

import argparse
import ctypes
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager
from ui.main_window import MainWindow
from ui.theme import INDUSTRIAL_DARK_QSS
from utils.paths import app_icon_paths
from utils.single_instance import SingleInstanceGuard

APP_USER_MODEL_ID = "MarmaraProjects.ThermalScope.Desktop"


def set_windows_app_user_model_id(app_id: str = APP_USER_MODEL_ID) -> bool:
    """Set explicit Win32 AppUserModelID so Python launches use ThermalScope's taskbar icon."""
    if sys.platform != "win32":
        return False
    try:
        shell32 = ctypes.windll.shell32
        rc = int(shell32.SetCurrentProcessExplicitAppUserModelID(str(app_id)))
        return rc == 0
    except Exception:
        return False


def build_app_icon() -> QIcon:
    """Build a multi-resolution QIcon preferring native Windows .ico frames."""
    icon = QIcon()
    for p in app_icon_paths():
        icon.addFile(str(p))
    return icon


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        prog="ThermalScope",
        description="ThermalScope — Elektronik Tamir & Termal-Optik Analiz İstasyonu",
    )
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument(
        "--kiosk",
        action="store_true",
        help="Çerçevesiz tam ekran Kiosk cihaz modunda başlat (tepsi kapalı).",
    )
    mode_group.add_argument(
        "--desktop",
        action="store_true",
        help="config.json kiosk_mode ayarına bakmadan normal Windows masaüstü modunda başlat.",
    )
    parser.add_argument(
        "--demo",
        action="store_true",
        help="Fiziksel kamera yerine sanal Demo PCB & P2 Pro Y16 akışını zorla.",
    )
    parser.add_argument(
        "--no-tray",
        action="store_true",
        help="Sistem tepsisi ikonunu devre dışı bırak (pencere kapatılınca tamamen çıkar).",
    )
    parser.add_argument(
        "--tray-only",
        action="store_true",
        help="Pencereyi gizli tutarak doğrudan sistem tepsisinde uykuda başlat.",
    )
    return parser.parse_args(argv)


def resolve_kiosk_mode(args: argparse.Namespace, cfg_kiosk: bool) -> bool:
    if args.kiosk:
        return True
    if args.desktop:
        return False
    return bool(cfg_kiosk)


def resolve_startup_show_mode(is_kiosk: bool, start_hidden: bool) -> str:
    """Return initial window show mode: 'fullscreen', 'hidden', or 'maximized'."""
    if is_kiosk:
        return "fullscreen"
    if start_hidden:
        return "hidden"
    return "maximized"


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    set_windows_app_user_model_id()

    guard = SingleInstanceGuard()
    if guard.already_running:
        guard.notify_existing_instance()
        guard.release()
        return 0

    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    app.setApplicationName("ThermalScope")
    app.setOrganizationName("ThermalScope")
    app.setStyleSheet(INDUSTRIAL_DARK_QSS)

    app_icon = build_app_icon()
    if not app_icon.isNull():
        app.setWindowIcon(app_icon)

    cfg_mgr = ConfigManager()
    cfg = cfg_mgr.load()
    is_kiosk = resolve_kiosk_mode(args, cfg.kiosk_mode)

    enable_tray = (not is_kiosk) and (not args.no_tray)
    start_hidden = bool((not is_kiosk) and args.tray_only and enable_tray)
    if enable_tray:
        app.setQuitOnLastWindowClosed(False)

    window = MainWindow(
        config_manager=cfg_mgr,
        demo_mode=args.demo,
        enable_tray=enable_tray,
        start_hidden=start_hidden,
        kiosk_mode=is_kiosk,
    )
    show_mode = resolve_startup_show_mode(is_kiosk, start_hidden)
    if show_mode == "fullscreen":
        window.showFullScreen()
    elif show_mode == "maximized":
        window.showMaximized()

    try:
        return app.exec()
    finally:
        guard.release()


if __name__ == "__main__":
    sys.exit(main())
