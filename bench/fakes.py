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
        first = (_tc("click_element", {"id": "e1", "target": "OK", "reason": "dry-run target"}, "c1")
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


# --------------------------------------------------------------------------
# macOS dry-run: an in-memory TextEdit / Finder / Night Shift so the REAL mac task classes
# (bench/tasks_mac.py) run offline.  No osascript, no agent-desktop.
# --------------------------------------------------------------------------

class FakeMacWorld:
    """Understands exactly the AppleScript snippets bench/tasks_mac.py sends."""

    def __init__(self, textedit_docs=None, textedit_running=None, finder=None, night_on=False):
        self.docs: list = list(textedit_docs or [])
        self.textedit_running = bool(self.docs) if textedit_running is None else textedit_running
        self.finder: dict = dict(finder if finder is not None else {1: "Desktop"})
        self.night_on = night_on
        self.scripts: list = []              # every script seen, for assertions

    # -- osascript
    def run(self, script: str) -> str:
        import re
        self.scripts.append(script)
        if script == 'application "TextEdit" is running':
            return "true" if self.textedit_running else "false"
        if script.endswith("count documents"):
            return str(len(self.docs))
        if script.endswith("get text of every document"):
            return ", ".join(self.docs)
        m = re.search(r'close \(every document whose text contains "([^"]*)"\) saving no', script)
        if m:
            self.docs = [d for d in self.docs if m.group(1) not in d]
            return ""
        if script.endswith("to quit"):
            self.textedit_running, self.docs = False, []
            return ""
        if script.endswith("get name of every Finder window"):
            return ", ".join(self.finder.values())
        if script.endswith("get id of every Finder window"):
            return ", ".join(str(i) for i in self.finder)
        m = re.search(r"close \(Finder window id (\d+)\)", script)
        if m:
            self.finder.pop(int(m.group(1)), None)
            return ""
        raise AssertionError(f"FakeMacWorld: unexpected script {script!r}")

    def subprocess_run(self, argv, **kw):
        """Stand-in for subprocess.run(["osascript", "-e", script], ...)."""
        assert argv[0] == "osascript" and argv[1] == "-e", argv
        try:
            out = self.run(argv[2])
            return NS(returncode=0, stdout=out + "\n", stderr="")
        except AssertionError:
            raise
        except Exception as e:                # noqa: BLE001
            return NS(returncode=1, stdout="", stderr=str(e))

    # -- agent-desktop (Night Shift)
    def snapshot(self) -> dict:
        return {"app": "System Settings", "tree": {"role": "window", "children": [
            {"ref_id": "@s:e1", "role": "switch", "name": "Night Shift",
             "states": ["checked"] if self.night_on else []}]}}

    def toggle(self, ref: str) -> None:
        self.night_on = not self.night_on

    # -- "the agent did the task"
    def agent_does(self, name: str, token: str) -> None:
        if name == "textedit":
            self.textedit_running = True
            self.docs.append(f"Wisp benchmark {token}")
        elif name == "finder":
            self.finder[max(self.finder, default=0) + 1] = "Documents"
        elif name == "nightshift":
            self.night_on = True


class SimulatedMacTask:
    """Dry-run wrapper: runs the real mac task against a FakeMacWorld and, right after a
    successful precheck, applies the effect the agent would have had."""

    def __init__(self, name: str, world: FakeMacWorld, log: list):
        from bench import tasks_mac
        self.id, self._world, self._log, self._token = name, world, log, ""
        if name == "nightshift":
            self._inner = tasks_mac.NightShiftTask(world.snapshot, world.toggle,
                                                   close_fn=lambda: None, say=lambda m: None)
        elif name == "textedit":
            self._inner = tasks_mac.TextEditTask(run=world.run)
        else:
            self._inner = tasks_mac.MAC_FACTORIES[name](run=world.run)

    def prompt(self, token):
        self._token = token
        return self._inner.prompt(token)

    def precheck(self):
        self._log.append((self.id, "precheck"))
        self._inner.precheck()
        self._world.agent_does(self.id, self._token)

    def check(self):
        self._log.append((self.id, "check"))
        return self._inner.check()

    def cleanup(self):
        self._log.append((self.id, "cleanup"))
        self._inner.cleanup()

    def finalize(self):
        self._log.append((self.id, "finalize"))
        self._inner.finalize()
