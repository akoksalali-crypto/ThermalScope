"""Industrial Dark Theme QSS for ThermalScope."""

from utils.paths import resource_path

_SPIN_UP_ICON = resource_path("assets/icons/spin_up.png").as_posix()
_SPIN_DOWN_ICON = resource_path("assets/icons/spin_down.png").as_posix()

INDUSTRIAL_DARK_QSS = (
    """
QWidget {
    background-color: #121417;
    color: #E2E8F0;
    font-family: "Segoe UI", "DejaVu Sans", sans-serif;
    font-size: 12px;
}

QMainWindow, QDialog {
    background-color: #121417;
}

QFrame#TopToolbar, QFrame#ControlPanelFrame {
    background-color: #1B1F24;
    border: 1px solid #2A313B;
}

QGroupBox {
    background-color: #181C21;
    border: 1px solid #2C3440;
    border-radius: 6px;
    margin-top: 12px;
    padding: 10px 8px 8px 8px;
    font-weight: 600;
    color: #F59E0B;
}

QGroupBox::title {
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    background-color: #181C21;
}

QTabWidget::pane {
    border: 1px solid #2A313B;
    background-color: #181C21;
    border-radius: 4px;
}

QTabBar::tab {
    background-color: #1B1F24;
    color: #94A3B8;
    border: 1px solid #2A313B;
    border-bottom: none;
    padding: 6px 9px;
    border-top-left-radius: 4px;
    border-top-right-radius: 4px;
    font-weight: 600;
}

QTabBar::tab:selected {
    background-color: #262C34;
    color: #F59E0B;
    border-top: 2px solid #F59E0B;
}

QTabBar::tab:hover:!selected {
    color: #E2E8F0;
    background-color: #20252C;
}

QPushButton {
    background-color: #262C34;
    color: #E2E8F0;
    border: 1px solid #36404E;
    border-radius: 4px;
    padding: 5px 10px;
    font-weight: 600;
}

QPushButton:hover {
    background-color: #2F3742;
    border-color: #06B6D4;
}

QPushButton:pressed {
    background-color: #1E242B;
}

QPushButton:checked {
    background-color: #92400E;
    border-color: #F59E0B;
    color: #FEF3C7;
}

QPushButton#AccentBtn {
    background-color: #D97706;
    border-color: #F59E0B;
    color: #111827;
}

QPushButton#AccentBtn:hover {
    background-color: #F59E0B;
}

QPushButton#CyanBtn {
    background-color: #0E7490;
    border-color: #06B6D4;
    color: #ECFEFF;
}

QPushButton#CyanBtn:hover {
    background-color: #0891B2;
}

QPushButton#DangerBtn {
    background-color: #991B1B;
    border-color: #EF4444;
    color: #FEE2E2;
}

QPushButton#DangerBtn:checked {
    background-color: #DC2626;
    border-color: #FCA5A5;
}

QComboBox, QLineEdit, QPlainTextEdit, QSpinBox, QDoubleSpinBox {
    background-color: #101316;
    color: #F1F5F9;
    border: 1px solid #333D4B;
    border-radius: 4px;
    padding: 4px 6px;
}

QComboBox:focus, QLineEdit:focus, QPlainTextEdit:focus, QSpinBox:focus, QDoubleSpinBox:focus {
    border-color: #06B6D4;
}

QComboBox::drop-down {
    border: none;
    width: 20px;
}

QSpinBox, QDoubleSpinBox {
    padding: 3px 4px;
}

QSpinBox::up-button, QDoubleSpinBox::up-button,
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border;
    width: 16px;
    background-color: #262C34;
    border-left: 1px solid #36404E;
}

QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-position: top right;
    border-top-right-radius: 3px;
    border-bottom: 1px solid #36404E;
}

QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-position: bottom right;
    border-bottom-right-radius: 3px;
}

QSpinBox::up-button:hover, QDoubleSpinBox::up-button:hover,
QSpinBox::down-button:hover, QDoubleSpinBox::down-button:hover {
    background-color: #334155;
    border-color: #06B6D4;
}

QSpinBox::up-arrow, QDoubleSpinBox::up-arrow {
    image: url(__SPIN_UP__);
    width: 8px;
    height: 8px;
}

QSpinBox::down-arrow, QDoubleSpinBox::down-arrow {
    image: url(__SPIN_DOWN__);
    width: 8px;
    height: 8px;
}

QSlider::groove:horizontal {
    height: 6px;
    background: #262C34;
    border-radius: 3px;
}

QSlider::handle:horizontal {
    background: #F59E0B;
    border: 1px solid #FEF3C7;
    width: 14px;
    margin: -4px 0;
    border-radius: 7px;
}

QSlider::sub-page:horizontal {
    background: #06B6D4;
    border-radius: 3px;
}

QCheckBox {
    spacing: 6px;
}

QCheckBox::indicator {
    width: 15px;
    height: 15px;
    border: 1px solid #475569;
    border-radius: 3px;
    background-color: #101316;
}

QCheckBox::indicator:checked {
    background-color: #F59E0B;
    border-color: #F59E0B;
}

QStatusBar {
    background-color: #171A1F;
    border-top: 1px solid #2A313B;
    color: #CBD5E1;
}

QScrollArea {
    border: none;
    background-color: transparent;
}

QScrollBar:vertical {
    background: #14171B;
    width: 8px;
    margin: 0;
}

QScrollBar::handle:vertical {
    background: #333D4B;
    min-height: 24px;
    border-radius: 4px;
}

QScrollBar::handle:vertical:hover {
    background: #475569;
}

QScrollBar::add-line:vertical, QScrollBar::sub-line:vertical {
    height: 0px;
}
"""
    .replace("__SPIN_UP__", _SPIN_UP_ICON)
    .replace("__SPIN_DOWN__", _SPIN_DOWN_ICON)
)
