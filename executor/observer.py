# executor/observer.py — owns the accessibility provider and the current element snapshot.
# Used by: executor/dispatch.py, executor/runner.py.

import logging
import time
from typing import Callable, Optional

import config
from ai import tools as registry
import core.capture as _capture

log = logging.getLogger("assistant-cursor")

# element tool name -> a11y.act action (from the tool registry)
ELEMENT_ACTIONS = registry.element_actions()
ELEMENT_LOOKUPS = registry.element_lookups()

_UNAVAILABLE = "(element list unavailable — call screenshot() and use the pixel tools)"
_PARTIAL_MIN = 20
_FIND_LIMIT = 10


_SIGNATURE_ROWS = 30


def snapshot_signature(snap):
    """Cheap, deterministic fingerprint of a snapshot: (app, title, element count, first 30
    (role, name, value, states) rows). Bounds are excluded. None for a missing snapshot."""
    if snap is None:
        return None
    rows = tuple((e.role, e.name, e.value, tuple(e.states))
                 for e in snap.elements[:_SIGNATURE_ROWS])
    return (snap.app, snap.title, len(snap.elements), rows)


class Observer:
    def __init__(self, provider):
        self._provider = provider
        self._snapshot = None

    @property
    def snapshot(self):
        return self._snapshot

    def _take(self, app_hint):
        try:
            return self._provider.snapshot(app_hint)
        except Exception as e:      # noqa: BLE001 - any reader failure -> screenshot fallback
            log.warning("element snapshot failed: %s", e)
            return None

    def observe(self, app_hint: Optional[str] = None, image_b64: Optional[str] = None,
                settle: bool = False, is_cancelled: Optional[Callable[[], bool]] = None) -> dict:
        """Snapshot the UI. With settle=True (after a UI-changing turn) keep re-snapshotting
        until the signature differs from the previous snapshot's, or the settle cap passes."""
        from a11y.tree import Snapshot, to_rows

        t0 = time.monotonic()
        prev_sig = snapshot_signature(self._snapshot) if settle else None
        snap = self._take(app_hint)
        polls = 0
        if settle and prev_sig is not None:
            max_sec = config.A11Y_SETTLE_MAX_SEC
            while (snapshot_signature(snap) == prev_sig
                   and time.monotonic() - t0 < max_sec
                   and not (is_cancelled and is_cancelled())):
                time.sleep(config.A11Y_SETTLE_POLL_SEC)
                snap = self._take(app_hint)
                polls += 1
        self._snapshot = snap if snap is not None else Snapshot(complete=False)
        log.info("elements: %s — %s (%d) after %d ms, %d polls",
                 snap.app if snap else "?", snap.title if snap else "?",
                 len(snap.elements) if snap else 0,
                 int((time.monotonic() - t0) * 1000), polls)

        n = len(snap.elements) if snap is not None else 0
        need_image = (snap is None
                      or n < config.A11Y_THIN_TREE
                      or (snap.complete is False and n < _PARTIAL_MIN))
        text = to_rows(snap) if snap is not None else _UNAVAILABLE

        image, size = None, None
        if need_image:
            image, size = self._image(image_b64)
        return {"text": text, "image_b64": image, "image_size": size, "snapshot": snap}

    @staticmethod
    def _image(image_b64: Optional[str]):
        try:
            if image_b64:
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

    def perform(self, element_id: str, action: str, text: Optional[str] = None) -> dict:
        from a11y import act as a11y_act
        if self._snapshot is None:
            return {"ok": False, "error": "no element list yet — call refresh_elements()"}
        result, new_snap = a11y_act.perform(self._provider, self._snapshot, element_id,
                                            action, text)
        self._snapshot = new_snap
        return result
