"""Pure Win32 ctypes System Tray controller for ThermalScope."""

from __future__ import annotations

import atexit
import ctypes
from ctypes import wintypes
import sys
import threading
import uuid
import winreg
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from utils.paths import is_frozen, project_root, resource_path
from utils.single_instance import get_show_window_message_id

# Fixed deterministic GUID for NIF_GUID so Windows Shell never creates duplicate/ghost icons
_TRAY_UUID = uuid.UUID("7f94b2d8-3c51-4e6a-9c44-84b3e0f18a21")
_AUTOSTART_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_AUTOSTART_VALUE_NAME = "ThermalScope"

# Win32 Constants
WM_DESTROY = 0x0002
WM_CLOSE = 0x0010
WM_USER = 0x0400
WM_TRAYICON = WM_USER + 42
WM_LBUTTONDBLCLK = 0x0203
WM_RBUTTONUP = 0x0205
WM_COMMAND = 0x0111

WS_OVERLAPPED = 0x00000000
CW_USEDEFAULT = 0x80000000

NIM_ADD = 0x00000000
NIM_MODIFY = 0x00000001
NIM_DELETE = 0x00000002
NIM_SETVERSION = 0x00000004
NOTIFYICON_VERSION_4 = 4

NIF_MESSAGE = 0x00000001
NIF_ICON = 0x00000002
NIF_TIP = 0x00000004
NIF_GUID = 0x00000020

IMAGE_ICON = 1
LR_LOADFROMFILE = 0x00000010
LR_DEFAULTSIZE = 0x00000040
IDI_APPLICATION = 32512

MF_STRING = 0x00000000
MF_SEPARATOR = 0x00000800
MF_CHECKED = 0x00000008
MF_GRAYED = 0x00000001
MF_DISABLED = 0x00000002

MIIM_STATE = 0x00000001
MFS_DEFAULT = 0x00001000

TPM_LEFTALIGN = 0x0000
TPM_BOTTOMALIGN = 0x0020
TPM_RIGHTBUTTON = 0x0002
TPM_RETURNCMD = 0x0100
TPM_NONOTIFY = 0x0080

# Menu Command IDs
ID_STATUS = 1000
ID_SHOW = 1001
ID_CAPTURES = 1002
ID_REPORTS = 1003
ID_AUTOSTART = 1004
ID_RESTART = 1005
ID_EXIT = 1006

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)


class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.ULONG),
        ("Data2", wintypes.USHORT),
        ("Data3", wintypes.USHORT),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_uuid(cls, value: uuid.UUID) -> "GUID":
        raw = value.bytes_le
        d1 = int.from_bytes(raw[0:4], "little")
        d2 = int.from_bytes(raw[4:6], "little")
        d3 = int.from_bytes(raw[6:8], "little")
        d4 = (ctypes.c_ubyte * 8)(*raw[8:16])
        return cls(d1, d2, d3, d4)


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("hWnd", wintypes.HWND),
        ("uID", wintypes.UINT),
        ("uFlags", wintypes.UINT),
        ("uCallbackMessage", wintypes.UINT),
        ("hIcon", wintypes.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wintypes.DWORD),
        ("dwStateMask", wintypes.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uVersion", wintypes.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wintypes.DWORD),
        ("guidItem", GUID),
        ("hBalloonIcon", wintypes.HICON),
    ]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class MENUITEMINFOW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("fMask", wintypes.UINT),
        ("fType", wintypes.UINT),
        ("fState", wintypes.UINT),
        ("wID", wintypes.UINT),
        ("hSubMenu", wintypes.HMENU),
        ("hbmpChecked", wintypes.HBITMAP),
        ("hbmpUnchecked", wintypes.HBITMAP),
        ("dwItemData", ctypes.c_size_t),
        ("dwTypeData", wintypes.LPWSTR),
        ("cch", wintypes.UINT),
        ("hbmpItem", wintypes.HBITMAP),
    ]


_user32 = ctypes.WinDLL("user32", use_last_error=True)
_shell32 = ctypes.WinDLL("shell32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

_kernel32.GetModuleHandleW.argtypes = (wintypes.LPCWSTR,)
_kernel32.GetModuleHandleW.restype = wintypes.HMODULE

_user32.RegisterClassExW.argtypes = (ctypes.POINTER(WNDCLASSEXW),)
_user32.RegisterClassExW.restype = wintypes.ATOM

_user32.UnregisterClassW.argtypes = (wintypes.LPCWSTR, wintypes.HINSTANCE)
_user32.UnregisterClassW.restype = wintypes.BOOL

_user32.CreateWindowExW.argtypes = (
    wintypes.DWORD,
    wintypes.LPCWSTR,
    wintypes.LPCWSTR,
    wintypes.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    wintypes.HMENU,
    wintypes.HINSTANCE,
    wintypes.LPVOID,
)
_user32.CreateWindowExW.restype = wintypes.HWND

_user32.DestroyWindow.argtypes = (wintypes.HWND,)
_user32.DestroyWindow.restype = wintypes.BOOL

_user32.DefWindowProcW.argtypes = (
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)
_user32.DefWindowProcW.restype = LRESULT

_user32.GetMessageW.argtypes = (
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
)
_user32.GetMessageW.restype = wintypes.BOOL

_user32.TranslateMessage.argtypes = (ctypes.POINTER(wintypes.MSG),)
_user32.TranslateMessage.restype = wintypes.BOOL

_user32.DispatchMessageW.argtypes = (ctypes.POINTER(wintypes.MSG),)
_user32.DispatchMessageW.restype = LRESULT

_user32.PostMessageW.argtypes = (
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)
_user32.PostMessageW.restype = wintypes.BOOL

_user32.PostQuitMessage.argtypes = (ctypes.c_int,)
_user32.PostQuitMessage.restype = None

_user32.RegisterWindowMessageW.argtypes = (wintypes.LPCWSTR,)
_user32.RegisterWindowMessageW.restype = wintypes.UINT

_user32.LoadImageW.argtypes = (
    wintypes.HINSTANCE,
    wintypes.LPCWSTR,
    wintypes.UINT,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.UINT,
)
_user32.LoadImageW.restype = wintypes.HANDLE

_user32.LoadIconW.argtypes = (wintypes.HINSTANCE, wintypes.LPCWSTR)
_user32.LoadIconW.restype = wintypes.HICON

_user32.DestroyIcon.argtypes = (wintypes.HICON,)
_user32.DestroyIcon.restype = wintypes.BOOL

_user32.CreatePopupMenu.argtypes = ()
_user32.CreatePopupMenu.restype = wintypes.HMENU

_user32.DestroyMenu.argtypes = (wintypes.HMENU,)
_user32.DestroyMenu.restype = wintypes.BOOL

_user32.AppendMenuW.argtypes = (
    wintypes.HMENU,
    wintypes.UINT,
    ctypes.c_size_t,
    wintypes.LPCWSTR,
)
_user32.AppendMenuW.restype = wintypes.BOOL

_user32.SetMenuItemInfoW.argtypes = (
    wintypes.HMENU,
    wintypes.UINT,
    wintypes.BOOL,
    ctypes.POINTER(MENUITEMINFOW),
)
_user32.SetMenuItemInfoW.restype = wintypes.BOOL

_user32.GetCursorPos.argtypes = (ctypes.POINTER(wintypes.POINT),)
_user32.GetCursorPos.restype = wintypes.BOOL

_user32.SetForegroundWindow.argtypes = (wintypes.HWND,)
_user32.SetForegroundWindow.restype = wintypes.BOOL

_user32.TrackPopupMenuEx.argtypes = (
    wintypes.HMENU,
    wintypes.UINT,
    ctypes.c_int,
    ctypes.c_int,
    wintypes.HWND,
    ctypes.c_void_p,
)
_user32.TrackPopupMenuEx.restype = wintypes.BOOL

_shell32.Shell_NotifyIconW.argtypes = (wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW))
_shell32.Shell_NotifyIconW.restype = wintypes.BOOL


def is_autostart_enabled() -> bool:
    """Check whether HKCU\\...\\Run contains the ThermalScope entry."""
    try:
        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, _AUTOSTART_REG_KEY, 0, winreg.KEY_READ
        ) as key:
            val, _ = winreg.QueryValueEx(key, _AUTOSTART_VALUE_NAME)
            return bool(val)
    except FileNotFoundError:
        return False
    except OSError:
        return False


def build_autostart_command() -> str:
    """Build the Windows Run registry command line using pythonw.exe when unfrozen."""
    if is_frozen():
        return f'"{sys.executable}" --tray-only'
    py_exe = Path(sys.executable)
    pyw_exe = py_exe.with_name("pythonw.exe")
    runner = pyw_exe if pyw_exe.exists() else py_exe
    main_py = project_root() / "main.py"
    return f'"{runner}" "{main_py}" --tray-only'


def set_autostart(enabled: bool) -> bool:
    """Enable or disable automatic startup in HKCU\\...\\Run."""
    try:
        with winreg.CreateKeyEx(
            winreg.HKEY_CURRENT_USER, _AUTOSTART_REG_KEY, 0, winreg.KEY_SET_VALUE
        ) as key:
            if enabled:
                winreg.SetValueEx(
                    key, _AUTOSTART_VALUE_NAME, 0, winreg.REG_SZ, build_autostart_command()
                )
            else:
                try:
                    winreg.DeleteValue(key, _AUTOSTART_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False


class WinTrayController(QObject):
    """Pure Win32 ctypes System Tray icon with TaskbarCreated recovery and context menu."""

    action_triggered = Signal(str)

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._status_text = "Hazır"
        self._lock = threading.Lock()
        self._hwnd: wintypes.HWND | None = None
        self._hicon: wintypes.HICON | None = None
        self._owns_icon = False
        self._thread: threading.Thread | None = None
        self._ready_event = threading.Event()
        self._stopped = False
        self._class_name = f"ThermalScopeTrayWnd_{id(self)}"
        self._wndproc_ref = WNDPROC(self._wnd_proc)
        self._wm_taskbar_created = int(_user32.RegisterWindowMessageW("TaskbarCreated"))
        self._wm_show_me = get_show_window_message_id()
        self._guid = GUID.from_uuid(_TRAY_UUID)
        atexit.register(self.stop)

    def start(self) -> None:
        """Start the hidden top-level Win32 message loop thread and register tray icon."""
        if self._thread and self._thread.is_alive():
            return
        self._stopped = False
        self._ready_event.clear()
        self._thread = threading.Thread(
            target=self._run_loop, name="WinTrayThread", daemon=True
        )
        self._thread.start()
        self._ready_event.wait(timeout=2.0)

    def set_status(self, status_text: str) -> None:
        """Update tray tooltip and menu status text."""
        with self._lock:
            self._status_text = status_text
            hwnd = self._hwnd
        if hwnd:
            self._modify_tray_icon(hwnd)

    def _load_tray_icon(self) -> tuple[wintypes.HICON, bool]:
        ico_path = resource_path("assets/icons/app_icon.ico")
        if ico_path.exists():
            hicon = _user32.LoadImageW(
                None,
                str(ico_path),
                IMAGE_ICON,
                32,
                32,
                LR_LOADFROMFILE | LR_DEFAULTSIZE,
            )
            if hicon:
                return hicon, True
        return _user32.LoadIconW(None, ctypes.cast(IDI_APPLICATION, wintypes.LPCWSTR)), False

    def _make_nid(self, hwnd: wintypes.HWND, flags: int) -> NOTIFYICONDATAW:
        with self._lock:
            status = self._status_text
        tip = f"ThermalScope — {status}"[:127]
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAYICON
        nid.hIcon = self._hicon or 0
        nid.szTip = tip
        nid.guidItem = self._guid
        return nid

    def _add_tray_icon(self, hwnd: wintypes.HWND) -> None:
        # Remove any stale instance sharing the same GUID before adding
        del_nid = self._make_nid(hwnd, NIF_GUID)
        _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(del_nid))

        nid = self._make_nid(hwnd, NIF_MESSAGE | NIF_ICON | NIF_TIP | NIF_GUID)
        _shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(nid))

    def _modify_tray_icon(self, hwnd: wintypes.HWND) -> None:
        nid = self._make_nid(hwnd, NIF_TIP | NIF_GUID)
        _shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def _delete_tray_icon(self, hwnd: wintypes.HWND) -> None:
        nid = self._make_nid(hwnd, NIF_GUID)
        _shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(nid))

    def _show_context_menu(self, hwnd: wintypes.HWND) -> None:
        hmenu = _user32.CreatePopupMenu()
        if not hmenu:
            return
        try:
            with self._lock:
                status = self._status_text

            _user32.AppendMenuW(
                hmenu,
                MF_STRING | MF_DISABLED | MF_GRAYED,
                ID_STATUS,
                f"Durum: {status}",
            )
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(
                hmenu, MF_STRING, ID_SHOW, "Uygulamayı Aç / Öne Getir"
            )
            # Bold default item
            mii = MENUITEMINFOW()
            mii.cbSize = ctypes.sizeof(MENUITEMINFOW)
            mii.fMask = MIIM_STATE
            mii.fState = MFS_DEFAULT
            _user32.SetMenuItemInfoW(hmenu, ID_SHOW, False, ctypes.byref(mii))

            _user32.AppendMenuW(
                hmenu, MF_STRING, ID_CAPTURES, "Kayıt Klasörünü Aç (captures)"
            )
            _user32.AppendMenuW(
                hmenu, MF_STRING, ID_REPORTS, "Rapor Klasörünü Aç (reports)"
            )
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)

            auto_flags = MF_STRING | (MF_CHECKED if is_autostart_enabled() else 0)
            _user32.AppendMenuW(
                hmenu, auto_flags, ID_AUTOSTART, "Windows Açılışında Başlat"
            )
            _user32.AppendMenuW(hmenu, MF_STRING, ID_RESTART, "Yeniden Başlat")
            _user32.AppendMenuW(hmenu, MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(hmenu, MF_STRING, ID_EXIT, "Çıkış")

            pt = wintypes.POINT()
            _user32.GetCursorPos(ctypes.byref(pt))
            _user32.SetForegroundWindow(hwnd)
            cmd = _user32.TrackPopupMenuEx(
                hmenu,
                TPM_LEFTALIGN | TPM_BOTTOMALIGN | TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY,
                pt.x,
                pt.y,
                hwnd,
                None,
            )
            _user32.PostMessageW(hwnd, 0, 0, 0)
            self._handle_menu_command(int(cmd))
        finally:
            _user32.DestroyMenu(hmenu)

    def _handle_menu_command(self, cmd_id: int) -> None:
        mapping = {
            ID_SHOW: "show",
            ID_CAPTURES: "open_captures",
            ID_REPORTS: "open_reports",
            ID_AUTOSTART: "toggle_autostart",
            ID_RESTART: "restart",
            ID_EXIT: "exit",
        }
        action = mapping.get(cmd_id)
        if action:
            self.action_triggered.emit(action)

    def _wnd_proc(
        self, hwnd: wintypes.HWND, msg: int, wparam: int, lparam: int
    ) -> int:
        if msg == self._wm_taskbar_created and self._wm_taskbar_created != 0:
            self._add_tray_icon(hwnd)
            return 0

        if msg == self._wm_show_me and self._wm_show_me != 0:
            self.action_triggered.emit("show")
            return 0

        if msg == WM_TRAYICON:
            event = lparam & 0xFFFF
            if event == WM_RBUTTONUP:
                self._show_context_menu(hwnd)
                return 0
            if event == WM_LBUTTONDBLCLK:
                self.action_triggered.emit("show")
                return 0

        if msg == WM_CLOSE:
            self._delete_tray_icon(hwnd)
            _user32.DestroyWindow(hwnd)
            return 0

        if msg == WM_DESTROY:
            self._delete_tray_icon(hwnd)
            _user32.PostQuitMessage(0)
            return 0

        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def _run_loop(self) -> None:
        hinstance = _kernel32.GetModuleHandleW(None)
        self._hicon, self._owns_icon = self._load_tray_icon()

        wc = WNDCLASSEXW()
        wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
        wc.lpfnWndProc = self._wndproc_ref
        wc.hInstance = hinstance
        wc.lpszClassName = self._class_name
        atom = _user32.RegisterClassExW(ctypes.byref(wc))
        if not atom:
            self._ready_event.set()
            return

        # Top-level hidden window (NOT HWND_MESSAGE) so TaskbarCreated broadcasts arrive
        hwnd = _user32.CreateWindowExW(
            0,
            self._class_name,
            "ThermalScopeTrayHost",
            WS_OVERLAPPED,
            CW_USEDEFAULT,
            CW_USEDEFAULT,
            0,
            0,
            None,
            None,
            hinstance,
            None,
        )
        with self._lock:
            self._hwnd = hwnd

        if hwnd:
            self._add_tray_icon(hwnd)
        self._ready_event.set()

        msg = wintypes.MSG()
        while not self._stopped:
            res = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if res <= 0:
                break
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))

        if hwnd:
            self._delete_tray_icon(hwnd)
        _user32.UnregisterClassW(self._class_name, hinstance)
        if self._owns_icon and self._hicon:
            _user32.DestroyIcon(self._hicon)
        with self._lock:
            self._hwnd = None
            self._hicon = None

    def stop(self) -> None:
        """Stop the tray message loop and remove the tray icon cleanly."""
        if self._stopped:
            return
        self._stopped = True
        with self._lock:
            hwnd = self._hwnd
        if hwnd:
            _user32.PostMessageW(hwnd, WM_CLOSE, 0, 0)
        if self._thread and self._thread.is_alive() and threading.current_thread() != self._thread:
            self._thread.join(timeout=1.5)
