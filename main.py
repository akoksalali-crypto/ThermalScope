"""Entry point for ThermalScope (Desktop & Kiosk dual-mode)."""

from __future__ import annotations

import argparse
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from core.config_manager import ConfigManager
from ui.main_window import MainWindow
from ui.theme import INDUSTRIAL_DARK_QSS
from utils.paths import resource_path
from utils.single_instance import SingleInstanceGuard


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


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)

    guard = SingleInstanceGuard()
    if guard.already_running:
        guard.notify_existing_instance()
        guard.release()
        return 0

    app = QApplication(sys.argv if argv is None else [sys.argv[0], *argv])
    app.setApplicationName("ThermalScope")
    app.setOrganizationName("ThermalScope")
    app.setStyleSheet(INDUSTRIAL_DARK_QSS)

    icon_path = resource_path("assets/icons/app_icon.png")
    if icon_path.exists():
        app.setWindowIcon(QIcon(str(icon_path)))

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
    if is_kiosk:
        window.showFullScreen()
    elif not start_hidden:
        window.show()

    try:
        return app.exec()
    finally:
        guard.release()


if __name__ == "__main__":
    sys.exit(main())
