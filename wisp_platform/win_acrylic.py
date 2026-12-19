# wisp_platform/win_acrylic.py — enables Windows acrylic / blur-behind on a window.
# Used by: wisp_platform/windows.py.
# Rule: Windows-only (ctypes.windll); call it through `plat`, not directly.

# Uses the undocumented SetWindowCompositionAttribute API (present since
# Windows 10) to give a frosted-glass backdrop behind a frameless window.
# Fails silently on unsupported systems — the panel just shows its own
# semi-transparent fill instead.

import ctypes
from ctypes import wintypes


class ACCENT_POLICY(ctypes.Structure):
    _fields_ = [
        ("AccentState",   ctypes.c_int),
        ("AccentFlags",   ctypes.c_int),
        ("GradientColor", ctypes.c_uint),   # AABBGGRR
        ("AnimationId",   ctypes.c_int),
    ]


class WINDOWCOMPOSITIONATTRIBDATA(ctypes.Structure):
    _fields_ = [
        ("Attribute", ctypes.c_int),
        ("Data",      ctypes.c_void_p),
        ("SizeOfData", ctypes.c_size_t),
    ]


_ACCENT_ENABLE_ACRYLICBLURBEHIND = 4
_ACCENT_ENABLE_BLURBEHIND        = 3
_WCA_ACCENT_POLICY               = 19


def enable_acrylic(hwnd: int, tint_abgr: int = 0xCC0A0A0C) -> bool:
    """
    Enable acrylic blur behind `hwnd`.  `tint_abgr` is 0xAABBGGRR — default
    is near-black at ~80% opacity. Returns True on success.
    """
    try:
        user32 = ctypes.windll.user32
        set_attr = user32.SetWindowCompositionAttribute

        accent = ACCENT_POLICY()
        accent.AccentState   = _ACCENT_ENABLE_ACRYLICBLURBEHIND
        accent.AccentFlags   = 2          # draw all borders
        accent.GradientColor = tint_abgr
        accent.AnimationId   = 0

        data = WINDOWCOMPOSITIONATTRIBDATA()
        data.Attribute  = _WCA_ACCENT_POLICY
        data.Data       = ctypes.cast(ctypes.byref(accent), ctypes.c_void_p)
        data.SizeOfData = ctypes.sizeof(accent)

        set_attr(wintypes.HWND(hwnd), ctypes.byref(data))
        return True
    except Exception:
        return False
