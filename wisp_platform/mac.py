# wisp_platform/mac.py — macOS implementation of the platform API (pyobjc: AppKit, Quartz, ApplicationServices).
# Used by: wisp_platform/__init__.py (exposed as `plat` on darwin).
# Rule: AppKit/Quartz/objc/ApplicationServices are imported only here, lazily inside functions.

# Coordinates: Cocoa frames are points with a BOTTOM-left origin on the primary screen; mss and
# pyautogui use a TOP-left origin, so top_y = primary_height - (cocoa_y + height).
# Nothing here has been run on a real Mac yet: see docs/MAC_TESTING.md.

import ctypes
import logging
import subprocess
import threading
import time
from typing import Any, Callable, Optional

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


def window_rect(handle: Any) -> Optional[tuple]:
    """(left, top, right, bottom) in top-left global points from kCGWindowBounds, or None."""
    try:
        for w in _on_screen_windows():
            if w.get("kCGWindowNumber") == handle:
                b = w.get("kCGWindowBounds") or {}
                x, y, wd, ht = (float(b.get(k, 0)) for k in ("X", "Y", "Width", "Height"))
                if wd > 0 and ht > 0:
                    return (int(round(x)), int(round(y)), int(round(x + wd)), int(round(y + ht)))
    except Exception:
        log.debug("window_rect failed", exc_info=True)
    return None


def _spotlight_open(name: str) -> None:
    """Fallback when `open -a` fails: Spotlight (cmd+space), type the name, Enter."""
    import pyautogui
    pyautogui.hotkey("command", "space")
    time.sleep(0.4)
    pyautogui.write(name, interval=0)
    time.sleep(0.5)
    pyautogui.press("enter")


def _same_app(app: Optional[AppInfo], name: str) -> bool:
    if app is None or not name:
        return False
    have, want = (app.process_name or "").lower(), name.lower()
    return bool(have) and (want in have or have in want)


def open_app(name: str, timeout: float = 8.0) -> dict:
    """Open or switch to an app with `open -a`; wait until it is frontmost."""
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "open_app needs an app name"}
    t0 = time.monotonic()
    before = foreground_app()
    running = _same_app(before, name)      # already frontmost -> `open -a` just switches/keeps
    try:
        subprocess.run(["open", "-a", name], timeout=5, check=True, capture_output=True)
    except Exception:
        log.info("open -a %r failed; falling back to Spotlight", name, exc_info=True)
        try:
            _spotlight_open(name)
        except Exception as e:
            return {"ok": False, "error": f"could not open {name!r}: {e}"}
    deadline = time.monotonic() + timeout
    while True:
        app = foreground_app()
        if app is not None and app.process_name and (
                _same_app(app, name) or before is None
                or (app.process_name, app.handle) != (before.process_name, before.handle)):
            return {"ok": True, "app": app.process_name, "title": app.title,
                    "how": "switched" if running else "launched",
                    "seconds": round(time.monotonic() - t0, 2)}
        if time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    return {"ok": False, "error": f"{name!r} did not open within {timeout:g}s — it may not be "
            "installed. Check the name; for web tasks use open_url, or ask_user."}


_BROWSER_NAMES = ("safari", "chrome", "firefox", "brave", "edge", "opera", "vivaldi", "arc")


def is_browser_process(name: str) -> bool:
    name = (name or "").lower()
    return any(b in name for b in _BROWSER_NAMES)


def wheel_delta(notches: int) -> int:
    """pyautogui's scroll units are already per-click on macOS."""
    return int(notches)


def window_id(handle: Any) -> Optional[str]:
    return None      # unscoped snapshots; the ambiguity fallback picks by candidates


def _is_browser(app: Optional[AppInfo]) -> bool:
    name = ((app.process_name if app else "") or "").lower()
    return any(b in name for b in _BROWSER_NAMES)


def open_url(url: str, timeout: float = 6.0) -> dict:
    """Open `url` in the default browser (`open <url>`: a tab in the existing profile); wait for it."""
    url = (url or "").strip()
    if not url:
        return {"ok": False, "error": "open_url needs a url"}
    t0 = time.monotonic()
    before = foreground_app()
    try:
        subprocess.run(["open", url], timeout=5, check=True, capture_output=True)
    except Exception as e:
        return {"ok": False, "error": f"could not open {url!r}: {e}"}
    deadline = time.monotonic() + timeout
    while True:
        app = foreground_app()
        if _is_browser(app) and (before is None or (app.process_name, app.title)
                                 != (before.process_name, before.title)):
            return {"ok": True, "app": app.process_name, "title": app.title, "url": url,
                    "how": "opened_url", "seconds": round(time.monotonic() - t0, 2)}
        if time.monotonic() >= deadline:
            break
        time.sleep(0.1)
    app = foreground_app()
    if _is_browser(app):
        return {"ok": True, "app": app.process_name, "title": app.title, "url": url,
                "how": "opened_url", "seconds": round(time.monotonic() - t0, 2)}
    return {"ok": False, "error": "no browser window came to the foreground after open_url — "
            "take a screenshot to see what happened, or ask_user."}


def is_elevated(handle: Any) -> bool:
    return False        # no UIPI on macOS


def self_elevated() -> bool:
    return False


def pid_alive(pid: int) -> bool:
    import os
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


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


def start_hotkey(hotkey: str, callback: Callable[[], None]) -> None:
    """Global hotkey via pynput on a daemon thread; returns at once."""
    def _run():
        from pynput import keyboard as kb
        with kb.GlobalHotKeys({hotkey: callback}) as h:
            h.join()
    threading.Thread(target=_run, daemon=True, name="wisp-hotkey").start()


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
