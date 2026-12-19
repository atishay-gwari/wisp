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
    def is_browser_process(self, name: str) -> bool: ...    # web-browser process: deep page tree
    def wheel_delta(self, notches: int) -> int: ...         # notches -> pyautogui.scroll units (Windows: x120)
    def window_id(self, handle: Any) -> Optional[str]: ...  # agent-desktop window id ("w-<hwnd>") or None
    def open_app(self, name: str, timeout: float = 8.0) -> dict: ...   # {"ok", "app", "title", "how": "switched"|"launched", "seconds"} | {"ok": False, "error"}
    def open_url(self, url: str, timeout: float = 6.0) -> dict: ...   # default browser; {"ok", "app", "title", "url", "how", "seconds"}
    def is_elevated(self, handle: Any) -> bool: ...    # window's process runs as administrator (always False on macOS)
    def self_elevated(self) -> bool: ...               # Wisp itself runs as administrator
    def pid_alive(self, pid: int) -> bool: ...
    def browser_url(self, handle: Any) -> str: ...
    def bring_to_front(self, widget: Any) -> None: ...
    def start_hotkey(self, hotkey: str, callback: Callable[[], None]) -> None: ...   # pynput-style string; daemon thread, returns at once
    def enable_blur(self, widget: Any, tint: Optional[int] = None) -> bool: ...
    # Optional (call through getattr; Windows: no-op / all True):
    #   prepare_app(qt_app, overlay_widget=None) -> None
    #   permissions() -> {"accessibility": bool, "screen_recording": bool}


API_NAMES = ("virtual_screen", "primary_size", "cursor_pos", "foreground_app",
             "window_info", "list_windows", "window_rect", "is_browser_process", "wheel_delta", "window_id", "open_app", "open_url", "is_elevated", "self_elevated", "pid_alive", "browser_url", "bring_to_front", "start_hotkey",
             "enable_blur", "KeyWatcher")
