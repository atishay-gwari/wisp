# core/control.py — operator control of a running Wisp: status file, graceful stop request, CLI helpers.
# Used by: main.py (--status, --stop [--force], status writes on every FSM change).
# Rule: stdlib + wisp_platform only (main.py calls cli() before any Qt/UI import).

# <tempdir>/wisp-status.json  {"pid", "state", "since"}   written on every FSM change, removed on exit
# <tempdir>/wisp-stop.json    {"pid", "force", "time"}    written by `--stop`, polled by the running Wisp

import json
import os
import tempfile
import threading
import time
from typing import Callable, Optional

POLL_SEC = 0.5
STOP_WAIT_SEC = 8.0


def _dir() -> str:
    return tempfile.gettempdir()


def status_path() -> str:
    return os.path.join(_dir(), "wisp-status.json")


def stop_path() -> str:
    return os.path.join(_dir(), "wisp-stop.json")


def _write_json(path: str, data: dict) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f)
    os.replace(tmp, path)               # readers never see a half-written file


def _read_json(path: str) -> Optional[dict]:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _remove(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


# ---- the running instance ----

def write_status(state: str) -> None:
    """Record the FSM state name (never raises: status is advisory)."""
    try:
        _write_json(status_path(), {"pid": os.getpid(), "state": state, "since": time.time()})
    except OSError:
        pass


def clear_status() -> None:
    """Remove the status file, but only if it is ours (another instance may have replaced it)."""
    data = _read_json(status_path())
    if data is None or data.get("pid") == os.getpid():
        _remove(status_path())


def start_stop_watcher(on_stop: Callable[[dict], None], poll_sec: float = POLL_SEC) -> threading.Thread:
    """Daemon thread: when a stop request for this pid appears, delete it and call on_stop(request)."""
    _remove(stop_path())                # a request left over from before we started is stale

    def run():
        while True:
            req = _read_json(stop_path())
            if req is not None and req.get("pid") in (None, os.getpid()):
                _remove(stop_path())
                on_stop(req)
            time.sleep(poll_sec)

    t = threading.Thread(target=run, daemon=True, name="wisp-stop-watcher")
    t.start()
    return t


def graceful_stop(cancel: Callable[[], None], worker: Optional[threading.Thread],
                  close: Callable[[], None], stop_ui: Callable[[], None],
                  wait_sec: float = 5.0) -> bool:
    """Stop in order: set the cancel flag, wait (bounded) for the agent/pipeline thread to finish
    its in-flight step, close the a11y provider (so its state dir is wiped AFTER the last snapshot),
    then end the UI loop. Returns True when the worker finished in time. Never raises."""
    try:
        cancel()
    except Exception:      # noqa: BLE001
        pass
    finished = True
    if worker is not None and worker.is_alive() and worker is not threading.current_thread():
        worker.join(wait_sec)
        finished = not worker.is_alive()
    for step in (close, stop_ui):
        try:
            step()
        except Exception:      # noqa: BLE001 - keep stopping
            pass
    return finished


# ---- the operator side ----

def read_status() -> Optional[dict]:
    """Status of a live instance, or None (a status file whose pid is gone is deleted)."""
    data = _read_json(status_path())
    if data is None:
        return None
    from wisp_platform import plat
    pid = data.get("pid")
    if not isinstance(pid, int) or not plat.pid_alive(pid):
        _remove(status_path())
        return None
    return data


def describe(status: Optional[dict], now: Optional[float] = None) -> str:
    if status is None:
        return "Wisp is not running."
    secs = int((now if now is not None else time.time()) - float(status.get("since", 0)))
    return f"Wisp is running (pid {status.get('pid')}): {status.get('state')} for {secs}s."


def request_stop(pid: int, force: bool) -> None:
    _write_json(stop_path(), {"pid": pid, "force": bool(force), "time": time.time()})


def stop(force: bool = False, wait_sec: float = STOP_WAIT_SEC, say: Callable[[str], None] = print) -> int:
    """Ask the running Wisp to exit cleanly. Exit codes: 0 stopped / not running, 2 busy (no
    --force), 3 did not exit in time."""
    status = read_status()
    if status is None:
        say("Wisp is not running.")
        return 0
    if status.get("state") != "IDLE" and not force:
        say(f"{describe(status)} It is busy — use --stop --force to stop it anyway.")
        return 2
    from wisp_platform import plat
    pid = status["pid"]
    request_stop(pid, force)
    deadline = time.monotonic() + wait_sec
    while time.monotonic() < deadline:
        if not plat.pid_alive(pid):
            say("Wisp stopped.")
            return 0
        time.sleep(0.1)
    _remove(stop_path())
    say(f"Wisp (pid {pid}) did not exit within {wait_sec:g}s.")
    return 3


def cli(argv: list, say: Callable[[str], None] = print) -> Optional[int]:
    """Handle --status / --stop [--force]; the exit code, or None when argv has neither flag."""
    if "--status" in argv:
        status = read_status()
        say(describe(status))
        return 0 if status else 1
    if "--stop" in argv:
        return stop(force="--force" in argv, say=say)
    return None
