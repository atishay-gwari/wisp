# wisp_platform/windows.py — Windows implementation of the platform API (win32, ctypes, psutil, pywinauto).
# Used by: wisp_platform/__init__.py (exposed as `plat`).
# Rule: Windows calls live here (and win_acrylic.py, tools/uia.py); other code goes through `plat`.

import ctypes
import logging
import threading
from typing import Any, Callable, Optional

from wisp_platform.base import AppInfo
from wisp_platform.win_acrylic import enable_acrylic

log = logging.getLogger(__name__)

_SM_XVIRTUALSCREEN  = 76
_SM_YVIRTUALSCREEN  = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_VK = {"space": 0x20, "enter": 0x0D, "s": 0x53, "esc": 0x1B, "f9": 0x78}

_ADDRESS_BAR_NAMES = ("address and search bar", "search or enter address",
                      "address bar")


def virtual_screen() -> tuple:
    u = ctypes.windll.user32
    return (
        u.GetSystemMetrics(_SM_XVIRTUALSCREEN),
        u.GetSystemMetrics(_SM_YVIRTUALSCREEN),
        u.GetSystemMetrics(_SM_CXVIRTUALSCREEN),
        u.GetSystemMetrics(_SM_CYVIRTUALSCREEN),
    )


def primary_size() -> tuple:
    u = ctypes.windll.user32
    return u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def cursor_pos() -> tuple:
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    pt = POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def window_info(handle: Any) -> AppInfo:
    try:
        import psutil
        import win32gui
        import win32process
        title = win32gui.GetWindowText(handle)
        pid = win32process.GetWindowThreadProcessId(handle)[1]
        return AppInfo(psutil.Process(pid).name(), title, handle)
    except Exception:
        return AppInfo("", "", handle)


def foreground_app() -> Optional[AppInfo]:
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if not win32gui.IsWindowVisible(hwnd):
            return None
        return window_info(hwnd)
    except Exception:
        return None


def list_windows() -> list:
    """Handles of visible top-level windows that have a title, in EnumWindows order."""
    import win32gui
    found: list = []

    def _enum(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h):
            found.append(h)

    win32gui.EnumWindows(_enum, None)
    return found


def browser_url(handle: Any) -> str:
    try:
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_element_info import UIAElementInfo
        win = UIAWrapper(UIAElementInfo(handle))
        for elem in win.descendants(control_type="Edit"):
            try:
                name = (elem.element_info.name or "").lower()
                if any(n in name for n in _ADDRESS_BAR_NAMES):
                    url = elem.get_value()
                    return url or ""
            except Exception:
                continue
    except Exception:
        pass
    return ""


def bring_to_front(widget: Any) -> None:
    try:
        ctypes.windll.user32.SetForegroundWindow(int(widget.winId()))
    except Exception:
        pass


def enable_blur(widget: Any, tint: Optional[int] = None) -> bool:
    hwnd = int(widget.winId())
    return enable_acrylic(hwnd) if tint is None else enable_acrylic(hwnd, tint)


def prepare_app(qt_app: Any = None, overlay_widget: Any = None) -> None:
    """Nothing to do on Windows (macOS hides the Dock icon here)."""


def permissions() -> dict:
    return {"accessibility": True, "screen_recording": True}


def _key_down(vk: int) -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class KeyWatcher:
    """Polls GetAsyncKeyState; one callback per physical press (rising edge)."""

    def __init__(self, keys: set, on_press: Callable[[str], None], interval: float = 0.05):
        self._names = [k for k in _VK if k in keys]
        self._on_press = on_press
        self._interval = interval
        self._prev = {k: False for k in self._names}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def tick(self) -> None:
        cur = {k: _key_down(_VK[k]) for k in self._names}
        for k in self._names:
            if cur[k] and not self._prev[k]:
                try:
                    self._on_press(k)
                except Exception:
                    log.exception("key callback failed")
        self._prev = cur

    def _run(self) -> None:
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self._interval)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
