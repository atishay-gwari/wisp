# executor/observer.py — owns the accessibility provider and the current element snapshot.
# Used by: executor/dispatch.py, executor/runner.py.

import logging
import time
from typing import Callable, Optional

import config
from ai import tools as registry
import core.capture as _capture
from wisp_platform import plat

log = logging.getLogger("assistant-cursor")

# element tool name -> a11y.act action (from the tool registry)
ELEMENT_ACTIONS = registry.element_actions()
ELEMENT_LOOKUPS = registry.element_lookups()

_UNAVAILABLE = "(element list unavailable — call screenshot() and use the pixel tools)"
_PARTIAL_MIN = 20
_FIND_LIMIT = 10


_SIGNATURE_ROWS = 30
_REUSED_NOTE = "(unchanged window — list from previous step)"
_NO_PROGRESS_NUDGE = ("note: your last {n} actions did not change the screen. Stop repeating them — "
                      "try a different element, open_url, screenshot(), or ask_user.")


def snapshot_signature(snap):
    """Cheap, deterministic fingerprint of a snapshot: (app, title, element count, first 30
    (role, name, value, states) rows). Bounds are excluded. None for a missing snapshot."""
    if snap is None:
        return None
    rows = tuple((e.role, e.name, e.value, tuple(e.states))
                 for e in snap.elements[:_SIGNATURE_ROWS])
    return (snap.app, snap.title, len(snap.elements), rows)


def _debug_log_input(text: str) -> None:
    """Local-only: append the element text exactly as sent to the model (already redacted)."""
    if not getattr(config, "DEBUG_LOG_MODEL_INPUT", False):
        return
    try:
        import os
        d = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "logs")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "model_input.log"), "a", encoding="utf-8") as f:
            f.write(f"--- {time.strftime('%Y-%m-%d %H:%M:%S')} ---\n{text}\n")
    except Exception as e:      # noqa: BLE001 - debug aid must never break a step
        log.warning("model_input log failed: %s", e)


def _count(snap) -> int:
    return len(snap.elements) if snap is not None else 0


class Observer:
    def __init__(self, provider):
        self._provider = provider
        self._snapshot = None
        self._last_fg = None            # (handle, process, title) at the last real snapshot
        self._last_take_sec = 0.0       # duration of the last real snapshot call
        self._seen_sig = None           # signature of the list the model saw last
        self._still_streak = 0          # consecutive acting turns that left that signature unchanged

    @property
    def snapshot(self):
        return self._snapshot

    @staticmethod
    def _scope(app_hint, fg) -> dict:
        """Provider options for this read: the exact foreground window id (so a second window of
        the same app can't make it ambiguous) and deep=True for a browser page."""
        from a11y.provider import _proc_stem
        proc = fg[1] if fg else ""
        same = bool(fg) and (not app_hint or _proc_stem(app_hint) == _proc_stem(proc))
        extra: dict = {}
        try:
            wid = plat.window_id(fg[0]) if same and fg[0] is not None else None
            if wid:
                extra["window_id"] = wid
            if plat.is_browser_process(proc if same else app_hint or ""):
                extra["deep"] = True
        except Exception:      # noqa: BLE001 - scoping is an optimisation; never break a read
            pass
        return extra

    def _take(self, app_hint, fg=None):
        t = time.monotonic()
        extra = self._scope(app_hint, fg) if fg is not None or app_hint else {}
        try:
            snap = self._provider.snapshot(app_hint, **extra)
            if snap is not None:
                snap.web = bool(extra.get("deep"))
                snap.window_id = extra.get("window_id")
            return snap
        except Exception as e:      # noqa: BLE001 - any reader failure -> screenshot fallback
            log.warning("element snapshot failed: %s", e)
            return None
        finally:
            self._last_take_sec = time.monotonic() - t

    @staticmethod
    def _foreground():
        """(handle, process, title) of the foreground window, or None if unknown / Wisp itself."""
        try:
            app = plat.foreground_app()
            if app is None:
                return None
            from context.detector import is_own_window
            from a11y.provider import is_own_app
            if is_own_window(app) or is_own_app(app.process_name):
                return None
            return (app.handle, (app.process_name or "").lower(), app.title or "")
        except Exception:      # noqa: BLE001
            return None

    def _can_reuse(self, fg, keyboard_only: bool, force: bool) -> bool:
        """Conservative: reuse the last list only after a keyboard-only turn, when the last
        snapshot was slow and the foreground window (handle, process, title) is unchanged."""
        last = self._last_fg
        return (not force and keyboard_only and self._snapshot is not None
                and getattr(self._snapshot, "complete", True) is not False
                and self._last_take_sec > config.A11Y_SLOW_SNAPSHOT_SEC
                and fg is not None and last is not None
                and fg[0] is not None and fg == last)

    def observe(self, app_hint: Optional[str] = None, image_b64: Optional[str] = None,
                settle: bool = False, is_cancelled: Optional[Callable[[], bool]] = None,
                keyboard_only: bool = False, opened_app: bool = False,
                force: bool = False, acted: bool = False) -> dict:
        """Snapshot the UI. With settle=True (after a UI-changing turn) keep re-snapshotting
        until the signature differs from the previous snapshot's, or the settle cap passes.
        Settling is skipped when the foreground window (handle or process) changed, and after
        open_app (opened_app=True): the change is already proven. keyboard_only=True lets a slow
        snapshot of an unchanged window be reused; force=True (refresh_elements) never reuses.
        acted=True marks a turn with state-changing tools; NO_PROGRESS_STREAK of them in a row that
        leave the list unchanged put a "nudge" string in the result."""
        from a11y.tree import Snapshot, to_rows

        t0 = time.monotonic()
        fg = self._foreground()
        last = self._last_fg
        fg_changed = fg is not None and last is not None and (fg[0] != last[0] or fg[1] != last[1])
        if opened_app or fg_changed:
            settle = False
        reused = (not opened_app and not fg_changed
                  and self._can_reuse(fg, keyboard_only, force))
        if reused:
            snap = self._snapshot
            log.info("elements: reused previous list (unchanged window, last snapshot %d ms)",
                     int(self._last_take_sec * 1000))
            return self._result(snap, image_b64, to_rows(snap), reused=True)
        prev_sig = snapshot_signature(self._snapshot) if settle else None
        snap = self._take(app_hint, fg)
        polls = 0
        if settle and prev_sig is not None:
            max_sec = config.A11Y_SETTLE_MAX_SEC
            while (snapshot_signature(snap) == prev_sig
                   and time.monotonic() - t0 < max_sec
                   and not (is_cancelled and is_cancelled())):
                time.sleep(config.A11Y_SETTLE_POLL_SEC)
                snap = self._take(app_hint, fg)
                polls += 1
        if opened_app and _count(snap) < config.A11Y_THIN_LIST:
            snap, polls = self._retry_thin(snap, t0, is_cancelled, fg)
        self._snapshot = snap if snap is not None else Snapshot(complete=False)
        self._last_fg = self._foreground() or fg
        log.info("elements: %s — %s (%d) after %d ms, %d polls",
                 snap.app if snap else "?", snap.title if snap else "?",
                 len(snap.elements) if snap else 0,
                 int((time.monotonic() - t0) * 1000), polls)

        text = to_rows(snap) if snap is not None else _UNAVAILABLE
        out = self._result(snap, image_b64, text)
        nudge = self._track_progress(snap, acted)
        if nudge:
            out["nudge"] = nudge
        return out

    def _track_progress(self, snap, acted: bool) -> Optional[str]:
        """Count acting turns whose element list is identical to the one before; nudge at the limit."""
        sig = snapshot_signature(snap)
        if acted and sig is not None and sig == self._seen_sig:
            self._still_streak += 1
        elif acted or sig is None:
            self._still_streak = 0
        self._seen_sig = sig
        if self._still_streak >= config.NO_PROGRESS_STREAK:
            return _NO_PROGRESS_NUDGE.format(n=self._still_streak)
        return None

    def _retry_thin(self, snap, t0, is_cancelled, fg=None):
        """After open_app the hinted snapshot may be only a frame host. Re-read the foreground
        window (no hint) until it has enough elements or the settle cap passes; keep the fuller list."""
        best, polls = snap, 0
        log.info("elements: only %d after open_app — re-reading the foreground window", _count(snap))
        while True:
            again = self._take(None, fg)
            polls += 1
            if _count(again) > _count(best):
                best = again
            if (_count(best) >= config.A11Y_THIN_LIST
                    or time.monotonic() - t0 >= config.A11Y_SETTLE_MAX_SEC
                    or (is_cancelled and is_cancelled())):
                break
            time.sleep(config.A11Y_SETTLE_POLL_SEC)
        return best, polls

    def _result(self, snap, image_b64, text, reused: bool = False) -> dict:
        n = len(snap.elements) if snap is not None else 0
        need_image = (snap is None
                      or n < config.A11Y_THIN_TREE
                      or (snap.complete is False and n < _PARTIAL_MIN))
        if reused:
            text = _REUSED_NOTE + "\n" + text
        _debug_log_input(text)
        image, size = None, None
        if need_image:
            image, size = self._image(image_b64)
        return {"text": text, "image_b64": image, "image_size": size, "snapshot": snap}

    @staticmethod
    def _image(image_b64: Optional[str]):
        try:
            if image_b64 and not _capture.needs_recapture():
                cs = _capture.coord_space
                return image_b64, (cs.img_w, cs.img_h)
            _, b64, size = _capture.capture_screen()
            return b64, tuple(size)
        except Exception as e:      # noqa: BLE001
            log.warning("fallback screenshot failed: %s", e)
            return None, None

    def element(self, element_id: str):
        return self._snapshot.get(element_id) if self._snapshot is not None else None

    def target_point(self, element_id: str):
        el = self.element(element_id)
        return el.center() if el else None

    def label(self, element_id: str) -> Optional[str]:
        el = self.element(element_id)
        return el.label() if el else None

    def find(self, text: str) -> list:
        from a11y.tree import row_text
        if self._snapshot is None:
            return []
        return [row_text(e) for e in self._snapshot.find(text)[:_FIND_LIMIT]]

    def scroll(self, element_id: str, direction: str = "down", amount: int = 3) -> dict:
        """Headless scroll of the container behind an element; ok=False when it can't be done."""
        el = self.element(element_id)
        if el is None or not getattr(el, "ref", None):
            return {"ok": False, "error": "no ref"}
        try:
            self._provider.scroll(el, direction, amount)
            return {"ok": True, "method": "headless", "action": f"scrolled {direction}"}
        except Exception as e:      # noqa: BLE001 - caller falls back to the mouse wheel
            return {"ok": False, "error": str(e)}

    def perform(self, element_id: str, action: str, text: Optional[str] = None) -> dict:
        from a11y import act as a11y_act
        if self._snapshot is None:
            return {"ok": False, "error": "no element list yet — call refresh_elements()"}
        result, new_snap = a11y_act.perform(self._provider, self._snapshot, element_id,
                                            action, text)
        self._snapshot = new_snap
        return result
