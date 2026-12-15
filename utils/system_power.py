"""Windows power management and display sleep prevention for Kiosk mode."""

from __future__ import annotations

import ctypes
import subprocess

ES_CONTINUOUS = 0x80000000
ES_SYSTEM_REQUIRED = 0x00000001
ES_DISPLAY_REQUIRED = 0x00000002

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.SetThreadExecutionState.argtypes = (ctypes.c_uint32,)
_kernel32.SetThreadExecutionState.restype = ctypes.c_uint32


def prevent_display_sleep(enable: bool) -> bool:
    """Keep Windows display and system awake while running in Kiosk mode."""
    flags = (
        ES_CONTINUOUS | ES_DISPLAY_REQUIRED | ES_SYSTEM_REQUIRED
        if enable
        else ES_CONTINUOUS
    )
    res = _kernel32.SetThreadExecutionState(flags)
    return res != 0


def run_system_power_command(action: str) -> None:
    """Trigger Windows shutdown or reboot cleanly with a 2-second grace window."""
    if action == "shutdown":
        cmd = ["shutdown", "/s", "/t", "2"]
    elif action == "restart":
        cmd = ["shutdown", "/r", "/t", "2"]
    else:
        raise ValueError(f"Desteklenmeyen güç komutu: {action}")

    creation_flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    subprocess.Popen(cmd, creationflags=creation_flags)
