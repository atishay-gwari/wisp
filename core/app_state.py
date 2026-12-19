# core/app_state.py — thread-safe application lifecycle state machine (AppFSM).
# Used by: main.py.
# Rule: change state only through AppFSM transitions; invalid ones are rejected.

# Replaces the bare threading.Lock() approach in main.py.
# Every state transition is validated; invalid transitions are silently
# rejected and the caller can check the return value.

from enum import Enum, auto
import threading
from typing import Optional, Callable


class AppState(Enum):
    IDLE      = auto()   # ready, waiting for hotkey
    ACTIVATED = auto()   # hotkey fired, capturing screenshot
    INPUT     = auto()   # showing input dialog, waiting for user text
    RUNNING   = auto()   # agent loop is active
    DONE      = auto()   # task completed, showing final tooltip
    ERROR     = auto()   # unhandled exception occurred
    CANCELLED = auto()   # user pressed Esc


# Which transitions are legal
_TRANSITIONS: dict[AppState, set[AppState]] = {
    AppState.IDLE:      {AppState.ACTIVATED},
    AppState.ACTIVATED: {AppState.INPUT,   AppState.IDLE, AppState.ERROR},
    AppState.INPUT:     {AppState.RUNNING, AppState.CANCELLED, AppState.IDLE},
    AppState.RUNNING:   {AppState.DONE,    AppState.CANCELLED, AppState.ERROR},
    AppState.DONE:      {AppState.IDLE},
    AppState.ERROR:     {AppState.IDLE},
    AppState.CANCELLED: {AppState.IDLE},
}


class AppFSM:
    """
    Thread-safe finite state machine for the app lifecycle.
    All public methods are safe to call from any thread.
    """

    def __init__(self, on_change: Optional[Callable[[AppState, AppState], None]] = None):
        self._state    = AppState.IDLE
        self._lock     = threading.Lock()
        self._on_change = on_change   # callback(old, new) — optional

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    @property
    def state(self) -> AppState:
        return self._state

    def is_idle(self)    -> bool: return self._state == AppState.IDLE
    def is_running(self) -> bool: return self._state == AppState.RUNNING
    def is_busy(self)    -> bool: return self._state not in (AppState.IDLE,)

    # ------------------------------------------------------------------
    # Transitions
    # ------------------------------------------------------------------

    def transition(self, new_state: AppState) -> bool:
        """
        Attempt a transition.  Returns True if accepted, False if invalid.
        Thread-safe — safe to call from any thread.
        """
        with self._lock:
            if new_state not in _TRANSITIONS.get(self._state, set()):
                return False
            old = self._state
            self._state = new_state

        if self._on_change:
            try:
                self._on_change(old, new_state)
            except Exception:
                pass
        return True

    def reset(self):
        """Force back to IDLE — use only for emergency recovery."""
        with self._lock:
            old = self._state
            self._state = AppState.IDLE
        if self._on_change and old != AppState.IDLE:
            try:
                self._on_change(old, AppState.IDLE)
            except Exception:
                pass
