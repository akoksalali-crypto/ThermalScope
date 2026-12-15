"""Windows DirectShow UVC helpers (50Hz/60Hz Anti-Flicker power-line frequency)."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import sys

POWERLINE_MODE_MAP: dict[int, int] = {
    0: 0,   # Off / Disabled
    50: 1,  # 50 Hz
    60: 2,  # 60 Hz
}


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_uint8 * 8),
    ]

    @classmethod
    def from_str(cls, s: str) -> "_GUID":
        s = s.strip("{}")
        parts = s.split("-")
        d1 = int(parts[0], 16)
        d2 = int(parts[1], 16)
        d3 = int(parts[2], 16)
        tail = bytes.fromhex(parts[3] + parts[4])
        d4 = (ctypes.c_uint8 * 8)(*tail)
        return cls(d1, d2, d3, d4)


class _KSPROPERTY(ctypes.Structure):
    _fields_ = [
        ("Set", _GUID),
        ("Id", ctypes.c_uint32),
        ("Flags", ctypes.c_uint32),
    ]


class _KSPROPERTY_VIDEOPROCAMP_S(ctypes.Structure):
    _fields_ = [
        ("Property", _KSPROPERTY),
        ("Value", ctypes.c_int32),
        ("Flags", ctypes.c_uint32),
        ("Capabilities", ctypes.c_uint32),
    ]


_CLSID_SYSTEM_DEVICE_ENUM = _GUID.from_str("62BE5D10-60EB-11d0-BD3B-00A0C911CE86")
_IID_ICREATE_DEV_ENUM = _GUID.from_str("29840822-5B84-11D0-BD3B-00A0C911CE86")
_CLSID_VIDEO_INPUT_CATEGORY = _GUID.from_str("860BB310-5D01-11d0-BD3B-00A0C9118956")
_IID_IBASE_FILTER = _GUID.from_str("56A86895-0AD4-11CE-B03A-0020AF0BA770")
_IID_IKS_PROPERTY_SET = _GUID.from_str("31EFAC30-515C-11D0-A9AA-00AA0061BE93")
_PROPSETID_VIDCAP_VIDEOPROCAMP = _GUID.from_str("C6E13360-30AC-11D0-A18C-00A0C9118956")

_KSPROPERTY_VIDEOPROCAMP_POWERLINE_FREQUENCY = 13
_KSPROPERTY_VIDEOPROCAMP_FLAGS_MANUAL = 2
_KSPROPERTY_TYPE_SET = 2
_CLSCTX_INPROC_SERVER = 1
_COINIT_MULTITHREADED = 0x0
_RPC_E_CHANGED_MODE = -2147417850  # 0x80010106


def _com_call(ptr: ctypes.c_void_p, vtable_idx: int, restype, *argtypes):
    vtbl_ptr = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    fn_type = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return fn_type(vtbl_ptr[vtable_idx])


def _com_release(ptr: ctypes.c_void_p | None) -> None:
    if ptr and ptr.value:
        try:
            _com_call(ptr, 2, ctypes.c_ulong)(ptr)
        except Exception:
            pass


def set_dshow_powerline_frequency(device_index: int, hz: int = 50) -> bool:
    """Set DirectShow UVC PowerLineFrequency (50Hz/60Hz/Off) for camera index.

    Returns True if applied successfully, False if unsupported or unavailable.
    """
    if sys.platform != "win32" or int(device_index) < 0:
        return False
    mode = POWERLINE_MODE_MAP.get(int(hz))
    if mode is None:
        return False

    ole32 = ctypes.windll.ole32
    hr_init = ole32.CoInitializeEx(None, _COINIT_MULTITHREADED)
    co_inited = hr_init in (0, 1)  # S_OK or S_FALSE
    if hr_init not in (0, 1, _RPC_E_CHANGED_MODE):
        return False

    dev_enum = ctypes.c_void_p()
    enum_mon = ctypes.c_void_p()
    moniker = ctypes.c_void_p()
    base_filter = ctypes.c_void_p()
    ks_prop = ctypes.c_void_p()

    try:
        hr = ole32.CoCreateInstance(
            ctypes.byref(_CLSID_SYSTEM_DEVICE_ENUM),
            None,
            _CLSCTX_INPROC_SERVER,
            ctypes.byref(_IID_ICREATE_DEV_ENUM),
            ctypes.byref(dev_enum),
        )
        if hr != 0 or not dev_enum.value:
            return False

        create_enum = _com_call(
            dev_enum,
            3,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
            wintypes.DWORD,
        )
        hr = create_enum(
            dev_enum,
            ctypes.byref(_CLSID_VIDEO_INPUT_CATEGORY),
            ctypes.byref(enum_mon),
            0,
        )
        if hr != 0 or not enum_mon.value:
            return False

        if device_index > 0:
            skip_fn = _com_call(enum_mon, 4, ctypes.c_long, ctypes.c_ulong)
            if skip_fn(enum_mon, int(device_index)) != 0:
                return False

        fetched = ctypes.c_ulong(0)
        next_fn = _com_call(
            enum_mon,
            3,
            ctypes.c_long,
            ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_void_p),
            ctypes.POINTER(ctypes.c_ulong),
        )
        if next_fn(enum_mon, 1, ctypes.byref(moniker), ctypes.byref(fetched)) != 0:
            return False
        if fetched.value == 0 or not moniker.value:
            return False

        bind_fn = _com_call(
            moniker,
            8,
            ctypes.c_long,
            ctypes.c_void_p,
            ctypes.c_void_p,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = bind_fn(
            moniker,
            None,
            None,
            ctypes.byref(_IID_IBASE_FILTER),
            ctypes.byref(base_filter),
        )
        if hr != 0 or not base_filter.value:
            return False

        qi_fn = _com_call(
            base_filter,
            0,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.POINTER(ctypes.c_void_p),
        )
        hr = qi_fn(
            base_filter,
            ctypes.byref(_IID_IKS_PROPERTY_SET),
            ctypes.byref(ks_prop),
        )
        if hr != 0 or not ks_prop.value:
            return False

        prop_data = _KSPROPERTY_VIDEOPROCAMP_S()
        prop_data.Property.Set = _PROPSETID_VIDCAP_VIDEOPROCAMP
        prop_data.Property.Id = _KSPROPERTY_VIDEOPROCAMP_POWERLINE_FREQUENCY
        prop_data.Property.Flags = _KSPROPERTY_TYPE_SET
        prop_data.Value = mode
        prop_data.Flags = _KSPROPERTY_VIDEOPROCAMP_FLAGS_MANUAL
        prop_data.Capabilities = 0

        set_fn = _com_call(
            ks_prop,
            3,
            ctypes.c_long,
            ctypes.POINTER(_GUID),
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_ulong,
            ctypes.c_void_p,
            ctypes.c_ulong,
        )
        hr = set_fn(
            ks_prop,
            ctypes.byref(_PROPSETID_VIDCAP_VIDEOPROCAMP),
            _KSPROPERTY_VIDEOPROCAMP_POWERLINE_FREQUENCY,
            None,
            0,
            ctypes.byref(prop_data),
            ctypes.sizeof(prop_data),
        )
        return hr == 0
    except Exception:
        return False
    finally:
        _com_release(ks_prop)
        _com_release(base_filter)
        _com_release(moniker)
        _com_release(enum_mon)
        _com_release(dev_enum)
        if co_inited:
            try:
                ole32.CoUninitialize()
            except Exception:
                pass
