# bench/tasks_mac.py — macOS benchmark tasks (TextEdit, Finder Documents, Night Shift) with osascript checks.
# Used by: bench/tasks.py (task table on darwin), bench/run_bench.py, tests/test_bench_mac.py.
# Rule: only touch what the run created; every check fails LOUDLY ("could not verify"), never a false pass.

"""Same hook contract as bench/tasks.py (prompt / precheck / check / cleanup / finalize).

All AppleScript goes through one injectable ``run(script) -> str`` so tests fake it; the default
shells out to ``osascript -e``.  Nothing here runs at import time.

Safety rules baked into the tasks:
  * TextEdit: refuse to start if it already has documents (unless --force); cleanup closes only
    documents containing this run's token, WITHOUT saving; quit only if Wisp launched TextEdit.
  * Finder: cleanup closes only windows that were not open before the run (by window id).
  * Night Shift: no public API, so it is read/toggled through agent-desktop; see NightShiftTask.
"""
from __future__ import annotations

import re
import subprocess
from typing import Callable, Optional

from bench.tasks import CouldNotVerify, PrecheckFailed, Task

_UNSET = object()
_TOKEN_OK = re.compile(r"^[A-Za-z0-9_-]+$")


class OsascriptError(RuntimeError):
    pass


def osascript(script: str, timeout: float = 20.0) -> str:
    """Run one AppleScript snippet; returns stdout (stripped). Raises OsascriptError."""
    try:
        res = subprocess.run(["osascript", "-e", script], capture_output=True, text=True,
                             timeout=timeout)
    except Exception as e:
        raise OsascriptError(f"osascript failed to run: {e!r}") from e
    if res.returncode != 0:
        raise OsascriptError((res.stderr or res.stdout or "osascript error").strip()[:300])
    return (res.stdout or "").strip()


def _safe(token: str) -> str:
    """Tokens are embedded in AppleScript source; refuse anything that is not plain."""
    if not _TOKEN_OK.match(token or ""):
        raise ValueError(f"unsafe token {token!r}")
    return token


def _truthy(s: str) -> bool:
    return s.strip().lower() == "true"


def _ids(out: str) -> list:
    return [int(p) for p in re.split(r"[,\s]+", out.strip()) if p]


# ---------------------------------------------------------------------------
# 1. TextEdit
# ---------------------------------------------------------------------------

class TextEditTask(Task):
    id = "textedit"
    accepts_force = True

    def __init__(self, run: Callable[[str], str] = None, force: bool = False):
        self._run = run or osascript
        self.force = force
        self.token: Optional[str] = None
        self.was_running: Optional[bool] = None      # state at the FIRST precheck
        self._armed = False                          # precheck completed

    # -- helpers
    def _running(self) -> bool:
        return _truthy(self._run('application "TextEdit" is running'))   # does not launch it

    def _doc_count(self) -> int:
        return int(self._run('tell application "TextEdit" to count documents') or 0)

    # -- hooks
    def prompt(self, token: str) -> str:
        self.token = _safe(token)
        return f"Open TextEdit, create a new document and type: Wisp benchmark {token}"

    def precheck(self) -> None:
        running = self._running()
        if running and self._doc_count() and not self.force:
            raise PrecheckFailed("TextEdit already has open documents - close them, "
                                 "or pass --force (only documents with the run token are closed)")
        if self.was_running is None:
            self.was_running = running
        self._armed = True

    def check(self) -> tuple[bool, str]:
        if not self.token:
            return False, f"{CouldNotVerify}: no run token"
        try:
            if not self._running():
                return False, f"{CouldNotVerify}: TextEdit is not running"
            texts = self._run('tell application "TextEdit" to get text of every document')
        except Exception as e:
            return False, f"{CouldNotVerify}: osascript error {e!r}"
        if not texts:
            return False, f"{CouldNotVerify}: no TextEdit document text found"
        line = re.escape(f"Wisp benchmark {self.token}")
        if re.search(line + r"(?![A-Za-z0-9_-])", texts):
            return True, "token line found"
        return False, "TextEdit has documents but the token line is not in them"

    def cleanup(self) -> None:
        if not self._armed or not self.token:     # precheck never completed -> touch nothing
            return
        try:
            if self._running():
                self._run('tell application "TextEdit" to close (every document whose text '
                          f'contains "{_safe(self.token)}") saving no')
        finally:
            self._armed = False

    def finalize(self) -> None:
        if self.was_running is not False:         # user had TextEdit open (or never recorded)
            return
        try:
            if self._running() and self._doc_count() == 0:
                self._run('tell application "TextEdit" to quit')
        except Exception:
            pass


# ---------------------------------------------------------------------------
# 2. Finder: Documents
# ---------------------------------------------------------------------------

class FinderDocumentsTask(Task):
    id = "finder"

    NAMES = 'tell application "Finder" to get name of every Finder window'
    IDS = 'tell application "Finder" to get id of every Finder window'

    def __init__(self, run: Callable[[str], str] = None):
        self._run = run or osascript
        self.before: Optional[set] = None

    def _names(self) -> list:
        return [n.strip() for n in self._run(self.NAMES).split(",") if n.strip()]

    def prompt(self, token: str) -> str:
        return "Open the Documents folder in Finder"

    def precheck(self) -> None:
        if any(n.lower() == "documents" for n in self._names()):
            raise PrecheckFailed("a Finder window named 'Documents' is already open - close it first")
        self.before = set(_ids(self._run(self.IDS)))

    def check(self) -> tuple[bool, str]:
        try:
            names = self._names()
        except Exception as e:
            return False, f"{CouldNotVerify}: osascript error {e!r}"
        if not names:
            return False, f"{CouldNotVerify}: no Finder windows found"
        if any(n.lower() == "documents" for n in names):
            return True, "found Finder window 'Documents'"
        return False, f"no Finder window named Documents (have {names})"

    def cleanup(self) -> None:
        if self.before is None:
            return
        try:
            for wid in sorted(set(_ids(self._run(self.IDS))) - self.before):
                self._run(f'tell application "Finder" to close (Finder window id {int(wid)})')
        finally:
            self.before = None


# ---------------------------------------------------------------------------
# 3. Night Shift (via agent-desktop; NOT in the default list)
# ---------------------------------------------------------------------------

_TOGGLE_ROLES = ("switch", "checkbox", "togglebutton", "radiobutton")
SETTINGS_APP = "System Settings"


def find_night_shift_toggle(data: dict) -> Optional[tuple]:
    """(ref, is_on) of the Night Shift switch/checkbox in a System Settings snapshot, else None.

    UNVERIFIED on a real Mac: Night Shift lives in Displays > Night Shift... (a sheet), so that
    sheet must be open. Prefers a control named "Night Shift"; falls back to the manual
    "Turn on until tomorrow" checkbox the sheet contains."""
    from a11y.client import iter_refs
    rows = [r for r in iter_refs(data) if str(r["role"]).lower() in _TOGGLE_ROLES]
    for needle in ("night shift", "turn on until"):
        for r in rows:
            if needle in str(r["name"]).lower():
                states = [str(s).lower() for s in r["states"]]
                if "indeterminate" in states:
                    return None
                return r["ref"], ("checked" in states or "on" in states)
    return None


class _AgentDesktopIO:
    """Lazy McpClient wrapper: snapshot System Settings, headless toggle. Closed in finalize."""

    def __init__(self):
        self._cl = None

    def _client(self):
        if self._cl is None:
            from a11y.client import McpClient
            self._cl = McpClient()
        return self._cl

    def snapshot(self) -> dict:
        return self._client().snapshot(app=SETTINGS_APP, interactive_only=False,
                                       include_bounds=False)

    def toggle(self, ref: str) -> None:
        self._client().act(ref, "toggle")

    def close(self) -> None:
        if self._cl is not None:
            self._cl.close()
            self._cl = None


class NightShiftTask(Task):
    """Read/restore through agent-desktop (the only way: Night Shift has no public API).

    The user must have System Settings > Displays > Night Shift... open before the run
    (the precheck refuses otherwise).  The ORIGINAL state is recorded at the first precheck;
    the toggle is flipped back (an accessibility action on this Mac!) in cleanup/finalize only
    if it differs, and the task prints what it will do before the first such action."""
    id = "nightshift"

    def __init__(self, snapshot_fn: Callable[[], dict] = None, toggle_fn: Callable[[str], None] = None,
                 close_fn: Callable[[], None] = None, say: Callable[[str], None] = print):
        io = None if snapshot_fn and toggle_fn else _AgentDesktopIO()
        self._snapshot = snapshot_fn or io.snapshot
        self._toggle = toggle_fn or io.toggle
        self._close = close_fn or (io.close if io else (lambda: None))
        self._say = say
        self.original = _UNSET
        self._announced = False

    def _read(self) -> Optional[bool]:
        try:
            found = find_night_shift_toggle(self._snapshot())
        except Exception:
            return None
        return None if found is None else found[1]

    def _set(self, on: bool) -> Optional[bool]:
        """Toggle only if needed. True = state now equals `on`; None = could not verify."""
        try:
            found = find_night_shift_toggle(self._snapshot())
            if found is None:
                return None
            ref, cur = found
            if cur != on:
                if not self._announced:
                    self._say(f"[nightshift] will toggle the Night Shift control via agent-desktop "
                              f"in '{SETTINGS_APP}' to restore your original setting "
                              f"({'on' if self.original is True else 'off'}).")
                    self._announced = True
                self._toggle(ref)
                found = find_night_shift_toggle(self._snapshot())
            return bool(found and found[1] == on)
        except Exception:
            return None

    def prompt(self, token: str) -> str:
        return "Turn on Night Shift in System Settings"

    def precheck(self) -> None:
        if self.original is _UNSET:
            orig = self._read()
            if orig is None:
                raise PrecheckFailed("could not read the Night Shift state - open System Settings > "
                                     "Displays > Night Shift... first, then re-run")
            self.original = orig
        if self._read() is not False:
            self._set(False)
            if self._read() is not False:
                raise PrecheckFailed("could not turn Night Shift off before the run")

    def check(self) -> tuple[bool, str]:
        state = self._read()
        if state is None:
            return False, f"{CouldNotVerify}: Night Shift control not readable in {SETTINGS_APP}"
        return (True, "night shift on") if state else (False, "night shift still off")

    def cleanup(self) -> None:
        if self.original is _UNSET:
            return
        self._set(False)

    def finalize(self) -> None:
        try:
            if self.original is not _UNSET and self.original is not None:
                self._set(bool(self.original))
        finally:
            self._close()


# ---------------------------------------------------------------------------

MAC_FACTORIES = {
    "textedit": TextEditTask,
    "finder": FinderDocumentsTask,
    "nightshift": NightShiftTask,
}
MAC_DEFAULT = ["textedit", "finder"]       # nightshift is opt-in: fragile + toggles a real setting
