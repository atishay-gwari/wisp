# wisp_platform/_pynput_keys.py — pynput-based KeyWatcher for macOS (edge-triggered via a pressed set).
# Used by: nothing yet; macOS support arrives in Phase 5.

import logging
from typing import Callable

log = logging.getLogger(__name__)


def _key_name(key) -> str:
    name = getattr(key, "name", None)
    if name:
        return str(name).lower()
    char = getattr(key, "char", None)
    return char.lower() if char else ""


class PynputKeyWatcher:
    def __init__(self, keys: set, on_press: Callable[[str], None], interval: float = 0.05):
        self._keys = set(keys)
        self._on_press_cb = on_press
        self._pressed: set = set()
        self._listener = None

    def _on_press(self, key) -> None:
        name = _key_name(key)
        if name not in self._keys or name in self._pressed:
            return
        self._pressed.add(name)
        try:
            self._on_press_cb(name)
        except Exception:
            log.exception("key callback failed")

    def _on_release(self, key) -> None:
        self._pressed.discard(_key_name(key))

    def start(self) -> None:
        if self._listener is not None:
            return
        from pynput import keyboard
        self._listener = keyboard.Listener(on_press=self._on_press,
                                           on_release=self._on_release)
        self._listener.daemon = True
        self._listener.start()

    def stop(self) -> None:
        if self._listener is not None:
            self._listener.stop()
            self._listener = None
