"""Headless stand-ins for the Qt overlay/cursor/spinner, plus dry-run fakes.

Nothing here touches the real mouse, keyboard, windows or network.
"""
from __future__ import annotations

import json
import time
from types import SimpleNamespace as NS
from typing import Callable, Optional


class FakeOverlay:
    """Runs marshalled callables inline; all painting calls are no-ops."""

    def __init__(self, vw: int = 1920, vh: int = 1080):
        self.vw, self.vh = vw, vh
        self.window = None

    def run_on_main(self, fn, *a, **k):
        return fn(*a, **k)

    def set_layer(self, *a, **k): pass
    def remove_layer(self, *a, **k): pass
    def clear(self, *a, **k): pass
    def show_toast(self, *a, **k): pass
    def request_paint(self, *a, **k): pass


class FakeCursor:
    """Approximates the real glide by sleeping for the animation duration."""

    def __init__(self, duration_s: Callable[[], float]):
        self._duration_s = duration_s
        self._visible = False
        self._x = 100.0
        self._y = 100.0

    def show(self, x, y):
        self._x, self._y = x, y
        self._visible = True

    def hide(self):
        self._visible = False

    def burst(self):
        pass

    def move_to(self, x, y, on_done: Optional[Callable] = None):
        d = self._duration_s()
        if d > 0:
            time.sleep(d)
        self._x, self._y = x, y
        if on_done:
            on_done()


class FakeProvider:
    """Fixed snapshot; act() records into `log` as (action, ref, text)."""

    def __init__(self, log: list):
        from a11y.tree import Element, Snapshot
        rows = [("button", "OK"), ("textfield", "Text editor"), ("button", "Cancel"),
                ("button", "Apply"), ("checkbox", "Remember"), ("link", "Help")]
        els = [Element(id=f"e{i + 1}", ref=f"r{i + 1}", role=r, name=n, value=None,
                       states=[], bounds=(10, 10 + 30 * i, 80, 24), index=i)
               for i, (r, n) in enumerate(rows)]
        self._snap = Snapshot(elements=els, app="dryrun.exe", title="Dry run")
        self.log = log

    def snapshot(self, app_hint=None):
        return self._snap

    def act(self, element, action, text=None):
        self.log.append((action, (element.ref,), {"text": text}))
        return {"ok": True}

    def warm(self): pass
    def close(self): pass


class FakeSpinner:
    def show(self, *a, **k): pass
    def hide(self, *a, **k): pass
    def update(self, *a, **k): pass
    def set_step(self, *a, **k): pass


# --------------------------------------------------------------------------
# Dry-run model client: scripted click -> done, no network.
# --------------------------------------------------------------------------

def _tc(name, args, id_):
    return NS(id=id_, function=NS(name=name, arguments=json.dumps(args)))


def _reply(tool_calls):
    return NS(choices=[NS(message=NS(tool_calls=tool_calls, content=None))])


class ScriptedClient:
    """OpenAI-shaped client returning a click (or click_element), then done()."""

    def __init__(self, elements: bool = False):
        self.calls = 0
        first = (_tc("click_element", {"id": "e1", "reason": "dry-run target"}, "c1")
                 if elements else
                 _tc("click", {"x": 32, "y": 18, "reason": "dry-run target"}, "c1"))
        script = [
            _reply([first]),
            _reply([_tc("done", {"summary": "dry-run complete"}, "c2")]),
        ]
        self._script = script
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        self.calls += 1
        return self._script.pop(0)
