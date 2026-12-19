"""Benchmark task definitions: prompt + precheck / check / cleanup (+ finalize).

LIVE-ONLY helpers (pywinauto / win32gui / psutil) are imported lazily inside
the functions that use them, so importing this module is always side-effect
free. Every check fails LOUDLY: it returns ``(False, "could not verify: ...")``
rather than ever reporting a false success.

Hook contract (called by bench.run_bench for each run):
    prompt(token) -> str     # token is unique per run
    precheck()               # raise PrecheckFailed to skip this run
    check() -> (ok, note)
    cleanup()                # always runs, even after errors; must tolerate a
                             # precheck that never completed
    finalize()               # once, at the very end of the whole bench
"""
from __future__ import annotations

import os
import sys
import time
from typing import Callable, Optional

CouldNotVerify = "could not verify"


class PrecheckFailed(Exception):
    """Abort this task run (not the whole bench) with a clear message."""


class Task:
    id = "task"

    def prompt(self, token: str) -> str:
        raise NotImplementedError

    def precheck(self) -> None:
        pass

    def check(self) -> tuple[bool, str]:
        raise NotImplementedError

    def cleanup(self) -> None:
        pass

    def finalize(self) -> None:
        pass


def normalize_check(result) -> tuple[bool, str]:
    """Coerce anything a check returned into a loud (bool, note) pair."""
    if (isinstance(result, tuple) and len(result) == 2
            and isinstance(result[0], bool)):
        ok, note = result
        return ok, str(note or "")
    if result is None:
        return False, f"{CouldNotVerify}: check returned None"
    return False, f"{CouldNotVerify}: unexpected check result {result!r}"


# ---------------------------------------------------------------------------
# Windows helpers (live only)
# ---------------------------------------------------------------------------

def _list_windows(class_name: str) -> dict[int, str]:
    """{hwnd: title} of visible top-level windows with the given class."""
    import win32gui
    found: dict[int, str] = {}

    def _enum(hwnd, _):
        try:
            if (win32gui.IsWindowVisible(hwnd)
                    and win32gui.GetClassName(hwnd) == class_name):
                found[hwnd] = win32gui.GetWindowText(hwnd)
        except Exception:
            pass
        return True

    win32gui.EnumWindows(_enum, None)
    return found


def _post_close(hwnd: int) -> None:
    """Ask a window to close politely (WM_CLOSE). Never kills processes."""
    import win32con
    import win32gui
    try:
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
    except Exception:
        pass


def _running_pids(exe_name: str) -> set[int]:
    import psutil
    out = set()
    for p in psutil.process_iter(["name", "pid"]):
        try:
            if (p.info["name"] or "").lower() == exe_name.lower():
                out.add(p.info["pid"])
        except Exception:
            pass
    return out


# ---------------------------------------------------------------------------
# 1. Notepad
# ---------------------------------------------------------------------------

def _notepad_texts() -> list[str]:
    """Document text of every Notepad window (UIA). Live only."""
    from pywinauto import Desktop
    texts: list[str] = []
    for w in Desktop(backend="uia").windows(class_name="Notepad"):
        for d in w.descendants():
            try:
                ctype = d.element_info.control_type
            except Exception:
                continue
            if ctype not in ("Document", "Edit"):
                continue
            text = None
            for getter in (
                lambda: d.iface_text.DocumentRange.GetText(-1),
                lambda: d.iface_value.CurrentValue,
                lambda: d.window_text(),
            ):
                try:
                    text = getter()
                    if text:
                        break
                except Exception:
                    continue
            if text:
                texts.append(text)
    return texts


class NotepadTask(Task):
    id = "notepad"

    def __init__(self, pids_fn: Callable = None, texts_fn: Callable = None,
                 terminate_fn: Callable = None, titles_fn: Callable = None):
        self._titles = titles_fn or (lambda: list(_list_windows("Notepad").values()))
        self._pids = pids_fn or (lambda: _running_pids("notepad.exe"))
        self._texts = texts_fn or _notepad_texts
        self._terminate = terminate_fn or _terminate_pids
        self.token: Optional[str] = None
        self.pids_before: Optional[set[int]] = None

    def prompt(self, token: str) -> str:
        self.token = token
        return (f"Open Notepad, create a new tab (Ctrl+N), and type this line: "
                f"Wisp benchmark {token}")

    def precheck(self) -> None:
        running = self._pids()
        if running:
            raise PrecheckFailed("Notepad is already running - close Notepad first")
        self.pids_before = set(running)

    def check(self) -> tuple[bool, str]:
        if not self.token:
            return False, f"{CouldNotVerify}: no run token"
        try:
            texts = self._texts()
        except Exception as e:
            return False, f"{CouldNotVerify}: UIA error {e!r}"
        if not texts:
            return False, f"{CouldNotVerify}: no Notepad document text found"
        expected = f"Wisp benchmark {self.token}"
        for t in texts:
            if expected in [ln.strip() for ln in t.replace("\r", "\n").split("\n")]:
                return True, "token line found"
        return False, "Notepad open but token line not found"

    def cleanup(self) -> None:
        if self.pids_before is None:      # precheck never completed -> touch nothing
            return
        try:      # never close/save anything here: only warn about unsaved restored tabs
            for title in self._titles():
                t = title.lstrip()
                if t.startswith("*") and not t.lower().startswith("*untitled"):      # *Untitled = the run's own new tab
                    print(f"WARNING: Notepad window titled {title!r} has unsaved changes "
                          "(a restored tab?). Open Notepad and DISCARD it; Wisp did not save or close it.")
        except Exception as e:      # noqa: BLE001
            print(f"(could not check Notepad titles: {e!r})")
        new = set(self._pids()) - self.pids_before
        if new:
            self._terminate(new)
        self.pids_before = None


def _terminate_pids(pids) -> None:
    import psutil
    for pid in pids:
        try:
            p = psutil.Process(pid)
            if (p.name() or "").lower() == "notepad.exe":   # belt and braces
                p.terminate()
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 2. Night light
# ---------------------------------------------------------------------------

_UNSET = object()


def _open_settings_display() -> None:
    os.startfile("ms-settings:display")  # type: ignore[attr-defined]


def _find_night_light(timeout: float = 8.0):
    """Return (settings_window, toggle_control) or (window_or_None, None).

    UNVERIFIED on a live machine: matches a control named "Night light" (or
    starting with it) that exposes the UIA Toggle pattern.
    """
    from pywinauto import Desktop
    end = time.time() + timeout
    win = None
    while time.time() < end:
        try:
            for w in Desktop(backend="uia").windows(class_name="ApplicationFrameWindow"):
                if (w.window_text() or "").strip().lower() == "settings":
                    win = w
                    break
            if win is not None:
                best = None
                for d in win.descendants():
                    try:
                        name = (d.element_info.name or "").strip().lower()
                    except Exception:
                        continue
                    if not name.startswith("night light"):
                        continue
                    try:
                        d.iface_toggle.CurrentToggleState      # supports Toggle?
                    except Exception:
                        continue
                    if name == "night light":
                        return win, d
                    best = best or d
                if best is not None:
                    return win, best
        except Exception:
            pass
        time.sleep(0.5)
    return win, None


def _close_window(win) -> None:
    try:
        _post_close(win.handle)
    except Exception:
        pass


def read_night_light() -> Optional[bool]:
    """True/False, or None if the toggle could not be found/read."""
    _open_settings_display()
    win, ctrl = _find_night_light()
    try:
        if ctrl is None:
            return None
        state = ctrl.iface_toggle.CurrentToggleState   # 0 off, 1 on, 2 indeterminate
        return {0: False, 1: True}.get(int(state))
    except Exception:
        return None
    finally:
        if win is not None:
            _close_window(win)


def set_night_light(on: bool) -> Optional[bool]:
    """Set Night light via the UIA Toggle pattern (headless, no mouse).

    Returns True if the state now equals ``on``, False if not, None if the
    toggle could not be found.
    """
    _open_settings_display()
    win, ctrl = _find_night_light()
    try:
        if ctrl is None:
            return None
        cur = int(ctrl.iface_toggle.CurrentToggleState)
        if cur not in (0, 1):
            return None
        if bool(cur) != on:
            ctrl.iface_toggle.Toggle()
            time.sleep(0.7)
            cur = int(ctrl.iface_toggle.CurrentToggleState)
        return bool(cur) == on
    except Exception:
        return None
    finally:
        if win is not None:
            _close_window(win)


class NightLightTask(Task):
    id = "nightlight"

    def __init__(self, read: Callable = None, set_: Callable = None):
        self._read = read or read_night_light
        self._set = set_ or set_night_light
        self.original = _UNSET          # user's state at the FIRST precheck

    def prompt(self, token: str) -> str:
        return "Turn on Night light in Windows Settings"

    def precheck(self) -> None:
        if self.original is _UNSET:
            orig = self._read()
            if orig is None:
                raise PrecheckFailed(
                    "could not read Night light state (toggle not found) - skipping")
            self.original = orig
        if self._read() is not False:
            self._set(False)
            if self._read() is not False:
                raise PrecheckFailed("could not turn Night light off before the run")

    def check(self) -> tuple[bool, str]:
        state = self._read()
        if state is None:
            return False, f"{CouldNotVerify}: Night light toggle not readable"
        return (True, "night light on") if state else (False, "night light still off")

    def cleanup(self) -> None:
        if self.original is _UNSET:       # precheck never recorded anything
            return
        self._set(False)

    def finalize(self) -> None:
        if self.original is _UNSET or self.original is None:
            return
        self._set(bool(self.original))


# ---------------------------------------------------------------------------
# 3. Explorer
# ---------------------------------------------------------------------------

class ExplorerTask(Task):
    id = "explorer"

    def __init__(self, list_fn: Callable = None, close_fn: Callable = None):
        self._list = list_fn or (lambda: _list_windows("CabinetWClass"))
        self._close = close_fn or _post_close
        self.before: Optional[set[int]] = None

    def prompt(self, token: str) -> str:
        return "Open the Documents folder in File Explorer"

    def precheck(self) -> None:
        existing = self._list()
        if any("documents" in t.lower() for t in existing.values()):
            raise PrecheckFailed(
                "an Explorer window titled 'Documents' is already open - close it first")
        self.before = set(existing)

    def check(self) -> tuple[bool, str]:
        try:
            wins = self._list()
        except Exception as e:
            return False, f"{CouldNotVerify}: window enumeration failed {e!r}"
        if not wins:
            return False, f"{CouldNotVerify}: no Explorer windows found"
        for t in wins.values():
            if "documents" in t.lower():
                return True, f"found window {t!r}"
        return False, "no Explorer window titled Documents"

    def cleanup(self) -> None:
        if self.before is None:
            return
        try:
            for hwnd in set(self._list()) - self.before:
                self._close(hwnd)
        finally:
            self.before = None


# ---------------------------------------------------------------------------
# 4. Calculator
# ---------------------------------------------------------------------------

_CALC_FRAME_CLASS = "ApplicationFrameWindow"


def _calculator_windows() -> dict[int, str]:
    """{hwnd: title} of visible Calculator frame windows."""
    return {h: t for h, t in _list_windows(_CALC_FRAME_CLASS).items() if "calculator" in t.lower()}


def _calculator_display() -> Optional[str]:
    """Name of Calculator's result display, e.g. "Display is 1,152" (UIA, read-only). Live only."""
    from pywinauto import Desktop
    for w in Desktop(backend="uia").windows(title_re=".*Calculator.*"):
        for d in w.descendants(auto_id="CalculatorResults"):
            name = d.element_info.name
            if name:
                return name
    return None


def digits_of(text: Optional[str]) -> str:
    """"Display is 1,152" -> "1152" (digits only, so separators and wording don't matter)."""
    return "".join(c for c in (text or "") if c.isdigit())


class CalculatorTask(Task):
    id = "calculator"
    expected = "1152"

    def __init__(self, windows_fn: Callable = None, display_fn: Callable = None,
                 close_fn: Callable = None):
        self._windows = windows_fn or _calculator_windows
        self._display = display_fn or _calculator_display
        self._close = close_fn or _post_close
        self.before: Optional[set[int]] = None

    def prompt(self, token: str) -> str:
        return "Open Calculator and calculate 128 times 9"

    def precheck(self) -> None:
        self.before = set(self._windows())        # an already-open Calculator is left alone

    def check(self) -> tuple[bool, str]:
        try:
            shown = self._display()
        except Exception as e:
            return False, f"{CouldNotVerify}: UIA error {e!r}"
        if not shown:
            return False, f"{CouldNotVerify}: Calculator display not found"
        if digits_of(shown) == self.expected:
            return True, f"display {shown!r}"
        return False, f"display reads {shown!r}, expected {self.expected}"

    def cleanup(self) -> None:
        if self.before is None:
            return
        try:
            for hwnd in set(self._windows()) - self.before:      # only the instance this run opened
                self._close(hwnd)
        finally:
            self.before = None


# ---------------------------------------------------------------------------

TASK_FACTORIES = {
    "notepad": NotepadTask,
    "nightlight": NightLightTask,
    "explorer": ExplorerTask,
    "calculator": CalculatorTask,
}
ALL_TASKS = list(TASK_FACTORIES)          # the Windows set; see default_task_names() for the host OS


def mac_tables() -> tuple[dict, list]:
    """(factories, default names) of the macOS tasks. Imported lazily (it imports this module)."""
    from bench import tasks_mac
    return tasks_mac.MAC_FACTORIES, tasks_mac.MAC_DEFAULT


def task_table(platform: Optional[str] = None) -> dict:
    """name -> factory for the host OS (``sys.platform`` unless given)."""
    return dict(mac_tables()[0]) if (platform or sys.platform) == "darwin" else dict(TASK_FACTORIES)


def default_task_names(platform: Optional[str] = None) -> list[str]:
    return list(mac_tables()[1]) if (platform or sys.platform) == "darwin" else list(ALL_TASKS)


def build_live_tasks(names: list[str], force: bool = False, platform: Optional[str] = None) -> list[Task]:
    table = task_table(platform)
    unknown = [n for n in names if n not in table]
    if unknown:
        raise ValueError(f"unknown task(s): {unknown}; choose from {list(table)}")
    return [table[n](force=force) if getattr(table[n], "accepts_force", False) else table[n]()
            for n in names]


class FakeTask(Task):
    """Dry-run task: records hook order into a shared list, touches nothing."""

    def __init__(self, id_: str, log: list):
        self.id = id_
        self._log = log

    def prompt(self, token):
        return f"dry-run {self.id} {token}"

    def precheck(self):
        self._log.append((self.id, "precheck"))

    def check(self):
        self._log.append((self.id, "check"))
        return True, "dry-run ok"

    def cleanup(self):
        self._log.append((self.id, "cleanup"))

    def finalize(self):
        self._log.append((self.id, "finalize"))


def build_fake_tasks(names: list[str], log: list) -> list[Task]:
    """Dry-run tasks. Windows names -> FakeTask; macOS names -> the REAL mac task classes driven
    by an in-memory fake osascript world (so their precheck/check/cleanup logic is exercised)."""
    mac_names = mac_tables()[0]
    unknown = [n for n in names if n not in TASK_FACTORIES and n not in mac_names]
    if unknown:
        raise ValueError(f"unknown task(s): {unknown}; choose from "
                         f"{list(TASK_FACTORIES) + list(mac_names)}")
    world = None
    out: list[Task] = []
    for n in names:
        if n in TASK_FACTORIES:
            out.append(FakeTask(n, log))
        else:
            from bench.fakes import FakeMacWorld, SimulatedMacTask
            world = world or FakeMacWorld()
            out.append(SimulatedMacTask(n, world, log))
    return out
