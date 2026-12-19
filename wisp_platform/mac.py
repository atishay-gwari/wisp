# wisp_platform/mac.py — macOS implementation of the platform API (pyobjc: AppKit, Quartz, ApplicationServices).
# Used by: wisp_platform/__init__.py (exposed as `plat` on darwin).
# Rule: AppKit/Quartz/objc/ApplicationServices are imported only here, lazily inside functions.

# Coordinates: Cocoa frames are points with a BOTTOM-left origin on the primary screen; mss and
# pyautogui use a TOP-left origin, so top_y = primary_height - (cocoa_y + height).
# Nothing here has been run on a real Mac yet: see docs/MAC_TESTING.md.

import ctypes
import logging
from typing import Any, Optional

from wisp_platform._pynput_keys import PynputKeyWatcher as KeyWatcher  # noqa: F401  (re-export)
from wisp_platform.base import AppInfo

log = logging.getLogger(__name__)

# NSWindowCollectionBehavior: canJoinAllSpaces (1<<0) | fullScreenAuxiliary (1<<8)
_COLLECTION_BEHAVIOR = (1 << 0) | (1 << 8)
_FLOATING_WINDOW_LEVEL = 3


# -- screens --------------------------------------------------------------

def _screen_rects() -> list:
    """[(x, y, w, h)] per screen in top-left global points; index 0 is the primary screen."""
    from AppKit import NSScreen
    frames = [s.frame() for s in NSScreen.screens()]
    if not frames:
        return []
    primary_h = frames[0].size.height
    return [(int(round(f.origin.x)),
             int(round(primary_h - (f.origin.y + f.size.height))),
             int(round(f.size.width)), int(round(f.size.height))) for f in frames]


def virtual_screen() -> tuple:
    rects = _screen_rects()
    if not rects:
        return (0, 0, 1920, 1080)
    left = min(r[0] for r in rects)
    top = min(r[1] for r in rects)
    right = max(r[0] + r[2] for r in rects)
    bottom = max(r[1] + r[3] for r in rects)
    return (left, top, right - left, bottom - top)


def primary_size() -> tuple:
    rects = _screen_rects()
    return (rects[0][2], rects[0][3]) if rects else (1920, 1080)


def cursor_pos() -> tuple:
    import Quartz
    loc = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))   # already top-left points
    return int(round(loc.x)), int(round(loc.y))


# -- windows / apps -------------------------------------------------------

def _on_screen_windows() -> list:
    """Normal (layer 0) on-screen windows, front to back, as CGWindowList dicts."""
    import Quartz
    opts = Quartz.kCGWindowListOptionOnScreenOnly | Quartz.kCGWindowListExcludeDesktopElements
    raw = Quartz.CGWindowListCopyWindowInfo(opts, Quartz.kCGNullWindowID) or []
    return [w for w in raw if w.get("kCGWindowLayer", 0) == 0]


def foreground_app() -> Optional[AppInfo]:
    """Frontmost app; process_name = its localized name (what agent-desktop's `app` accepts)."""
    try:
        from AppKit import NSWorkspace
        app = NSWorkspace.sharedWorkspace().frontmostApplication()
        if app is None:
            return None
        pid = app.processIdentifier()
        name = str(app.localizedName() or "")
        for w in _on_screen_windows():
            if w.get("kCGWindowOwnerPID") == pid:
                return AppInfo(name, str(w.get("kCGWindowName") or ""),
                               w.get("kCGWindowNumber"))
        return AppInfo(name, "", None)
    except Exception:
        log.debug("foreground_app failed", exc_info=True)
        return None


def window_info(handle: Any) -> AppInfo:
    try:
        for w in _on_screen_windows():
            if w.get("kCGWindowNumber") == handle:
                return AppInfo(str(w.get("kCGWindowOwnerName") or ""),
                               str(w.get("kCGWindowName") or ""), handle)
    except Exception:
        log.debug("window_info failed", exc_info=True)
    return AppInfo("", "", handle)


def list_windows() -> list:
    """Window numbers of on-screen normal windows, front to back. Titles need the Screen
    Recording permission; without it we fall back to every owned window."""
    try:
        wins = _on_screen_windows()
    except Exception:
        return []
    titled = [w for w in wins if w.get("kCGWindowName")]
    chosen = titled or [w for w in wins if w.get("kCGWindowOwnerName")]
    return [w.get("kCGWindowNumber") for w in chosen]


def browser_url(handle: Any) -> Optional[str]:
    return None     # Phase 8+


# -- Qt / Cocoa glue ------------------------------------------------------

def _ns_window(widget: Any):
    """The NSWindow behind a Qt widget (winId() is its NSView*), or None."""
    try:
        import objc
        view = objc.objc_object(c_void_p=ctypes.c_void_p(int(widget.winId())))
        return view.window()
    except Exception:
        log.debug("could not reach NSWindow", exc_info=True)
        return None


def bring_to_front(widget: Any) -> None:
    try:
        from AppKit import NSApplication
        NSApplication.sharedApplication().activateIgnoringOtherApps_(True)
    except Exception:
        log.debug("activateIgnoringOtherApps failed", exc_info=True)
    try:
        widget.raise_()
        widget.activateWindow()
    except Exception:
        pass


def enable_blur(widget: Any, tint: Optional[int] = None) -> bool:
    return False    # panels paint their own frosted fill; no native blur on macOS yet


def prepare_app(qt_app: Any = None, overlay_widget: Any = None) -> None:
    """No Dock icon (accessory app); keep the overlay above full-screen apps. Main thread."""
    try:
        from AppKit import NSApplication, NSApplicationActivationPolicyAccessory
        NSApplication.sharedApplication().setActivationPolicy_(NSApplicationActivationPolicyAccessory)
    except Exception:
        log.warning("could not set accessory activation policy", exc_info=True)
    if overlay_widget is not None:
        win = _ns_window(overlay_widget)
        if win is not None:
            try:
                win.setCollectionBehavior_(_COLLECTION_BEHAVIOR)
                win.setLevel_(_FLOATING_WINDOW_LEVEL)
            except Exception:
                log.warning("could not configure overlay NSWindow", exc_info=True)


def permissions() -> dict:
    """{"accessibility": bool, "screen_recording": bool}; an unknown answer counts as granted."""
    def _ask(label, fn):
        try:
            return bool(fn())
        except Exception:
            log.info("cannot check %s permission; assuming granted", label, exc_info=True)
            return True

    def _ax():
        from ApplicationServices import AXIsProcessTrusted
        return AXIsProcessTrusted()

    def _screen():
        import Quartz
        return Quartz.CGPreflightScreenCaptureAccess()

    return {"accessibility": _ask("accessibility", _ax),
            "screen_recording": _ask("screen recording", _screen)}
