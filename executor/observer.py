# executor/observer.py — owns the a11y provider and the CURRENT element snapshot

import logging
from typing import Optional

import config
import core.capture as _capture

log = logging.getLogger("assistant-cursor")

# element tool name -> a11y.act action
ELEMENT_ACTIONS = {
    "click_element":        "click",
    "double_click_element": "double_click",
    "right_click_element":  "right_click",
    "toggle_element":       "toggle",
    "type_into":            "type",
    "set_value":            "set_value",
    "select_option":        "select",
}

ELEMENT_LOOKUPS = ("find_elements", "refresh_elements")

_UNAVAILABLE = "(element list unavailable — call screenshot() and use the pixel tools)"
_PARTIAL_MIN = 20
_FIND_LIMIT = 10


class Observer:
    def __init__(self, provider):
        self._provider = provider
        self._snapshot = None

    @property
    def snapshot(self):
        return self._snapshot

    def observe(self, app_hint: Optional[str] = None, image_b64: Optional[str] = None) -> dict:
        from a11y.tree import Snapshot, to_rows

        snap = None
        try:
            snap = self._provider.snapshot(app_hint)
        except Exception as e:      # noqa: BLE001 - any reader failure -> screenshot fallback
            log.warning("element snapshot failed: %s", e)
        self._snapshot = snap if snap is not None else Snapshot(complete=False)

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
