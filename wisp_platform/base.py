# wisp_platform/base.py — platform contract: the names every OS module (windows.py, later mac.py) must expose.
# Used by: wisp_platform/windows.py, wisp_platform/mac.py.

from dataclasses import dataclass
from typing import Any, Callable, Optional, Protocol


@dataclass
class AppInfo:
    process_name: str
    title: str
    handle: Any = None


class KeyWatcherProtocol(Protocol):
    """Edge-triggered: one on_press(name) per physical press; held keys do not re-fire."""

    def __init__(self, keys: set, on_press: Callable[[str], None],
                 interval: float = 0.05) -> None: ...
    def start(self) -> None: ...
    def stop(self) -> None: ...


KEY_NAMES = ("esc", "f9", "space", "enter", "s")


class PlatformAPI(Protocol):
    KeyWatcher: type

    def virtual_screen(self) -> tuple: ...
    def primary_size(self) -> tuple: ...
    def cursor_pos(self) -> tuple: ...
    def foreground_app(self) -> Optional[AppInfo]: ...
    def window_info(self, handle: Any) -> AppInfo: ...
    def list_windows(self) -> list: ...
    def window_rect(self, handle: Any) -> Optional[tuple]: ...    # (left, top, right, bottom) screen px
    def open_app(self, name: str, timeout: float = 8.0) -> dict: ...   # {"ok", "app", "title", "seconds"} | {"ok": False, "error"}
    def browser_url(self, handle: Any) -> str: ...
    def bring_to_front(self, widget: Any) -> None: ...
    def start_hotkey(self, hotkey: str, callback: Callable[[], None]) -> None: ...   # pynput-style string; daemon thread, returns at once
    def enable_blur(self, widget: Any, tint: Optional[int] = None) -> bool: ...
    # Optional (call through getattr; Windows: no-op / all True):
    #   prepare_app(qt_app, overlay_widget=None) -> None
    #   permissions() -> {"accessibility": bool, "screen_recording": bool}


API_NAMES = ("virtual_screen", "primary_size", "cursor_pos", "foreground_app",
             "window_info", "list_windows", "window_rect", "open_app", "browser_url", "bring_to_front", "start_hotkey",
             "enable_blur", "KeyWatcher")
