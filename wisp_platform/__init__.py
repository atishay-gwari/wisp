"""Selects the OS module once; call sites use `from wisp_platform import plat`."""
import sys


def _select(platform: str):
    if platform == "win32":
        from wisp_platform import windows
        return windows
    if platform == "darwin":
        raise ImportError("macOS support arrives in Phase 5 (wisp_platform/mac.py)")
    raise ImportError(f"Unsupported platform {platform!r}: Wisp supports Windows "
                      f"now and macOS in Phase 5 (wisp_platform/mac.py)")


plat = _select(sys.platform)
