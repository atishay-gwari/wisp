"""Selects the OS module once; call sites use `from wisp_platform import plat`."""
import sys


def _select(platform: str):
    if platform == "win32":
        from wisp_platform import windows
        return windows
    if platform == "darwin":
        from wisp_platform import mac
        return mac
    raise ImportError(f"Unsupported platform {platform!r}: Wisp supports Windows "
                      f"and macOS (wisp_platform/windows.py, mac.py)")


plat = _select(sys.platform)
