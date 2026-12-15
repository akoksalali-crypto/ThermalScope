"""Single-instance lock and window-activation broadcast using pure Win32 ctypes."""

from __future__ import annotations

import ctypes
from ctypes import wintypes

MUTEX_NAME = r"Local\ThermalScope_SingleInstance"
SHOW_MESSAGE_NAME = "ThermalScope_ShowWindow"

ERROR_ALREADY_EXISTS = 183
HWND_BROADCAST = 0xFFFF

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_user32 = ctypes.WinDLL("user32", use_last_error=True)

_kernel32.CreateMutexW.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
_kernel32.CreateMutexW.restype = wintypes.HANDLE

_kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
_kernel32.CloseHandle.restype = wintypes.BOOL

_user32.RegisterWindowMessageW.argtypes = (wintypes.LPCWSTR,)
_user32.RegisterWindowMessageW.restype = wintypes.UINT

_user32.PostMessageW.argtypes = (
    wintypes.HWND,
    wintypes.UINT,
    wintypes.WPARAM,
    wintypes.LPARAM,
)
_user32.PostMessageW.restype = wintypes.BOOL


def get_show_window_message_id() -> int:
    """Return the system-wide registered window message ID to wake the existing instance."""
    return int(_user32.RegisterWindowMessageW(SHOW_MESSAGE_NAME))


class SingleInstanceGuard:
    """Win32 Named Mutex guard ensuring only one ThermalScope instance runs."""

    def __init__(self, mutex_name: str = MUTEX_NAME) -> None:
        self._mutex_name = mutex_name
        self._handle: wintypes.HANDLE | None = None
        self.already_running = False
        self.acquire()

    def acquire(self) -> bool:
        """Attempt to acquire the named mutex; sets already_running if held elsewhere."""
        if self._handle:
            return not self.already_running
        ctypes.set_last_error(0)
        handle = _kernel32.CreateMutexW(None, False, self._mutex_name)
        err = ctypes.get_last_error()
        self._handle = handle
        self.already_running = bool(handle) and err == ERROR_ALREADY_EXISTS
        return not self.already_running

    def notify_existing_instance(self) -> bool:
        """Broadcast WM_SHOWME so the running instance restores and raises its window."""
        msg_id = get_show_window_message_id()
        if not msg_id:
            return False
        return bool(_user32.PostMessageW(wintypes.HWND(HWND_BROADCAST), msg_id, 0, 0))

    def release(self) -> None:
        """Close the mutex handle cleanly on shutdown."""
        if self._handle:
            _kernel32.CloseHandle(self._handle)
            self._handle = None

    def __del__(self) -> None:
        self.release()
