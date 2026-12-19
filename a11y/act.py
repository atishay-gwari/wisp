# a11y/act.py — performs an action on an element id, trying headless UIA patterns before the real pointer.
# Used by: executor/observer.py.

# Headless (UIA-pattern, no mouse) actions are tried first when available; the real pointer
# is the fallback.  A STALE_REF (the UI changed under us) triggers one re-snapshot and ONE
# retry on the same-role/same-name element — never on a guess.

from __future__ import annotations

import logging
from typing import Optional, Tuple

import config
from a11y.client import A11yError
from a11y.tree import Element, Snapshot
from tools import actions as _default_pointer

log = logging.getLogger("assistant-cursor")

ACTIONS = ("click", "double_click", "right_click", "type", "set_value", "toggle",
           "select", "focus")
_HEADLESS_ONLY = {"select", "focus"}
_POINTER_ONLY = {"double_click", "right_click"}
# Fallback to the pointer ONLY when the headless action provably was not dispatched, so a
# toggle can never fire twice.  Codes (agent-desktop errors-and-recovery docs + ours):
#   POLICY_DENIED, ACTION_NOT_SUPPORTED, PLATFORM_NOT_SUPPORTED, ELEMENT_NOT_FOUND,
#   INVALID_ARGS (refused before delivery), NOT_SUPPORTED (our UIA provider),
#   HEADED_UNAVAILABLE (our client).  Also any error whose disposition.delivery is
#   "not_delivered".  Everything else (TIMEOUT, TRANSPORT_CLOSED, ACTION_FAILED,
#   TEXT_DROPPED, EXCEPTION...) may have been dispatched -> uncertain.
NOT_DISPATCHED = {"POLICY_DENIED", "ACTION_NOT_SUPPORTED", "PLATFORM_NOT_SUPPORTED",
                  "ELEMENT_NOT_FOUND", "INVALID_ARGS", "NOT_SUPPORTED", "HEADED_UNAVAILABLE"}


def _not_dispatched(e: Exception) -> bool:
    if not isinstance(e, A11yError):
        return False
    if e.code in NOT_DISPATCHED:
        return True
    det = e.details if isinstance(e.details, dict) else {}
    disp = det.get("disposition")
    return isinstance(disp, dict) and disp.get("delivery") == "not_delivered"


# Unnamed elements are only re-matched when the replacement sits almost exactly where it was.
_UNNAMED_MAX_DIST = 40


def target_point(snapshot: Snapshot, element_id: str) -> Optional[Tuple[int, int]]:
    """Screen-pixel centre of the element (for animating the cursor before acting)."""
    el = snapshot.get(element_id)
    return el.center() if el else None


def find_replacement(new: Snapshot, old: Element) -> Optional[Element]:
    """Same role AND name as `old`; if several, nearest to the old centre; else None."""
    cands = [e for e in new.elements if e.role == old.role and e.name == old.name]
    if not cands:
        return None
    ox, oy = old.center()

    def dist(e: Element) -> float:
        x, y = e.center()
        return ((x - ox) ** 2 + (y - oy) ** 2) ** 0.5

    best = min(cands, key=dist)
    if not old.name and dist(best) > _UNNAMED_MAX_DIST:
        return None
    return best


def _rescope(snap: Snapshot) -> dict:
    """Same window / depth options the snapshot was originally read with."""
    extra: dict = {}
    if getattr(snap, "window_id", None):
        extra["window_id"] = snap.window_id
    if getattr(snap, "web", False):
        extra["deep"] = True
    return extra


def _err(code: str, e: Exception) -> str:
    return f"{code}: {e}" if code else str(e)


def _result(el: Element, method: str, ok: bool, **extra) -> dict:
    out = {"ok": ok, "method": method, "element": el.label()}
    out.update(extra)
    return out


def _pointer_flow(pointer, el: Element, action: str, text: Optional[str]) -> dict:
    x, y = el.center()
    if action == "double_click":
        r = pointer.double_click(x, y)
    elif action == "right_click":
        r = pointer.right_click(x, y)
    elif action in ("click", "toggle"):
        r = pointer.click(x, y)
    elif action in ("type", "set_value"):
        r = pointer.click(x, y)
        if r.get("ok", True):
            if action == "set_value":
                r = pointer.press_keys("ctrl+a")
            if r.get("ok", True):
                r = pointer.type_text(text or "")
    else:
        r = {"ok": False, "error": f"no pointer fallback for {action}"}
    if r.get("ok"):
        return _result(el, "pointer", True)
    return _result(el, "pointer", False, error=r.get("error", "pointer action failed"))


def perform(provider, snapshot: Snapshot, element_id: str, action: str,
            text: Optional[str] = None, pointer=_default_pointer) -> Tuple[dict, Snapshot]:
    el = snapshot.get(element_id)
    if el is None:
        return ({"ok": False, "error": f"unknown element {element_id} — "
                 "use the ids from the latest element list"}, snapshot)
    if action not in ACTIONS:
        return _result(el, "headless", False, error=f"unsupported action {action}"), snapshot
    if action in ("type", "set_value") and text is None:
        return _result(el, "headless", False, error=f"{action} needs text"), snapshot

    if action in _POINTER_ONLY:
        return _pointer_flow(pointer, el, action, text), snapshot

    want_headless = bool(el.ref) and (config.A11Y_PREFER_HEADLESS or action in _HEADLESS_ONLY)
    if not want_headless:
        if action in _HEADLESS_ONLY:
            return _result(el, "headless", False,
                           error=f"{action} is not available for this element"), snapshot
        return _pointer_flow(pointer, el, action, text), snapshot

    # ---- headless attempt (with at most one stale-ref retry) ----
    retried = False
    last_err = ""
    safe = False
    while True:
        try:
            provider.act(el, action, text)
            return _result(el, "headless", True), snapshot
        except A11yError as e:
            code, last_err, safe = e.code, _err(e.code, e), _not_dispatched(e)
        except Exception as e:      # noqa: BLE001 - unexpected transport failure
            code, last_err, safe = "EXCEPTION", _err("EXCEPTION", e), False

        if code == "STALE_REF":
            stale = {"ok": False, "stale": True, "method": "headless", "element": el.label(),
                     "error": "element changed; use the new element list"}
            if retried:
                return stale, snapshot
            retried = True
            try:
                new = provider.snapshot(snapshot.app or None, **_rescope(snapshot))
                new.web, new.window_id = snapshot.web, snapshot.window_id
            except Exception as e:      # noqa: BLE001
                log.warning("re-snapshot after STALE_REF failed: %s", e)
                return stale, snapshot
            repl = find_replacement(new, el)
            snapshot = new
            if repl is None:
                return stale, snapshot
            el = repl
            continue
        break

    # ---- headless failed (not stale) ----
    if action in _HEADLESS_ONLY:
        return _result(el, "headless", False, error=last_err), snapshot
    if not safe:
        return _result(el, "headless", False, error=last_err, uncertain=True), snapshot
    log.info("headless %s failed (%s); falling back to pointer", action, last_err)
    return _pointer_flow(pointer, el, action, text), snapshot
