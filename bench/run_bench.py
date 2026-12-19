"""Wisp timing harness.

    python -m bench.run_bench --wisp-root PATH --label NAME --runs 2 \
        [--tasks notepad,nightlight,explorer,calculator | textedit,finder[,nightshift]] [--force]
        [--out bench/results.csv] [--dry-run | --show-ui]
    python -m bench.run_bench --compare a.csv:labelA b.csv:labelB

LIVE mode really drives the mouse/keyboard. --dry-run swaps in fakes for every
side effect (model client, input, capture, window queries, task hooks).
--show-ui (live only) draws the real Wisp overlay/cursor/HUD like main.py; Qt runs on the main thread
and the bench on a worker thread.
"""
from __future__ import annotations

import argparse
import atexit
import contextlib
import csv
import datetime as _dt
import importlib
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Callable, Optional

from bench import tasks as tasks_mod
from bench.fakes import FakeCursor, FakeOverlay, FakeSpinner, ScriptedClient
from bench.tasks import PrecheckFailed

REPO_ROOT = Path(__file__).resolve().parent.parent
COLUMNS = ["timestamp", "label", "commit", "task", "run", "seconds",
           "model_calls", "steps", "success", "cancelled", "error", "notes"]
DEFAULT_OUT = "bench/results.csv"
DEFAULT_DRY_OUT = "bench/results_dryrun.csv"
INTER_TASK_SLEEP = 1.5

_MISSING = object()


# --------------------------------------------------------------------------
# sys.path / git helpers
# --------------------------------------------------------------------------

def prepend_sys_path(root) -> str:
    """Put ``root`` first on sys.path (dedup'd). Must run BEFORE Wisp imports."""
    root = str(Path(root).resolve())
    sys.path[:] = [p for p in sys.path if p != root]
    sys.path.insert(0, root)
    return root


def git_commit(root) -> str:
    try:
        out = subprocess.run(["git", "-C", str(root), "rev-parse", "--short", "HEAD"],
                             capture_output=True, text=True, timeout=15)
        return out.stdout.strip() if out.returncode == 0 and out.stdout.strip() else "unknown"
    except Exception:
        return "unknown"


class Patcher:
    """setattr with guaranteed restore (reads the raw __dict__ entry so
    classmethods/staticmethods are restored faithfully)."""

    def __init__(self):
        self._saved: list = []

    def set(self, obj, name, value):
        self._saved.append((obj, name, vars(obj).get(name, _MISSING)))
        setattr(obj, name, value)

    def restore(self):
        for obj, name, old in reversed(self._saved):
            if old is _MISSING:
                with contextlib.suppress(AttributeError):
                    delattr(obj, name)
            else:
                setattr(obj, name, old)
        self._saved.clear()


# --------------------------------------------------------------------------
# Wisp loading + patching
# --------------------------------------------------------------------------

def import_first(*names: str):
    """Import and return the first module in `names` that exists (new path, then old-tag path)."""
    for name in names[:-1]:
        try:
            return importlib.import_module(name)
        except ModuleNotFoundError as exc:
            if exc.name != name:                     # a real missing dependency inside it: don't hide it
                raise
    return importlib.import_module(names[-1])


def load_wisp(root, patcher: Patcher) -> SimpleNamespace:
    root = prepend_sys_path(root)
    import config                                   # noqa: E402  (after sys.path)
    cfg_dir = os.path.realpath(os.path.dirname(os.path.realpath(config.__file__)))
    if cfg_dir != os.path.realpath(root):
        raise RuntimeError(
            f"config imported from {cfg_dir}, not --wisp-root {root}; "
            "a different Wisp copy was already imported in this process")

    # Fairness / headless overrides (older tags may lack some attributes).
    for name, val in (("CONTEXT_SELECTION_ENABLED", False),
                      ("SESSION_MEMORY_ENABLED", False),
                      ("SAFE_MODE", False),
                      ("TTS_ENABLED", False)):
        patcher.set(config, name, val)

    # New module paths first, then the layout of older Wisp tags (Phase 7 benchmarks them too).
    AgentRunner = import_first("executor.runner", "executor.agent_runner").AgentRunner
    llm_mod = import_first("ai.llm", "ai.agent")      # holds _call_with_retry
    import core.capture as capture
    import context.detector as detector
    return SimpleNamespace(config=config, AgentRunner=AgentRunner, llm=llm_mod,
                           capture=capture, detector=detector, root=root)


def close_a11y() -> None:
    """Close the agent-desktop provider and wipe its snapshot dir (they hold full element
    values). Safe to call repeatedly, with or without a provider, on any exit path."""
    try:
        from a11y import provider as prov
        prov.reset_provider()
    except Exception as e:      # noqa: BLE001 - older tags may lack a11y/; never mask a real error
        print(f"(a11y cleanup skipped: {e!r})")
    try:
        from a11y.client import wipe_snapshots
        wipe_snapshots()
    except Exception:      # noqa: BLE001
        pass


def install_call_counter(wisp, patcher: Patcher) -> dict:
    counter = {"n": 0}
    real = wisp.llm._call_with_retry

    def counting(*a, **k):
        counter["n"] += 1
        return real(*a, **k)

    patcher.set(wisp.llm, "_call_with_retry", counting)
    return counter


def install_dry_run(wisp, patcher: Patcher) -> None:
    """Replace every side effect with a recorder/fake."""
    from PIL import Image
    import base64
    import io
    import tools.actions as t_actions
    import tools.screen as t_screen
    try:
        import tools.uia as t_uia
    except ImportError:                      # macOS: no pywin32; dispatch carries a stub
        import executor.dispatch as _dispatch
        t_uia = _dispatch.t_uia

    cfg = wisp.config
    for name in ("ANIMATION_DURATION_MS", "CLICK_SETTLE_SEC", "DONE_DWELL_SEC"):
        patcher.set(cfg, name, 0)

    actions_log: list = []
    wisp.dry_actions = actions_log

    def _recorder(name):
        def rec(*a, **k):
            actions_log.append((name, a, k))
            return {"ok": True}
        return rec

    for name in ("click", "double_click", "right_click", "type_text", "press_keys",
                 "scroll", "hover", "drag"):
        patcher.set(t_actions, name, _recorder(name))
    from executor import dispatch as _dispatch      # open_app goes through the platform layer
    patcher.set(_dispatch.plat, "open_app", lambda n, timeout=8.0: (
        actions_log.append(("open_app", (n,), {})) or {"ok": True, "app": "dryrun.exe", "title": n}))
    patcher.set(_dispatch.plat, "open_url", lambda u, timeout=6.0: (
        actions_log.append(("open_url", (u,), {})) or {"ok": True, "app": "dryrun.exe", "title": u}))
    patcher.set(_dispatch, "_elevation_error", lambda: None)      # never probe the real foreground window

    buf = io.BytesIO()
    Image.new("RGB", (64, 36), (40, 90, 160)).save(buf, format="JPEG")
    tiny_b64 = base64.standard_b64encode(buf.getvalue()).decode()

    patcher.set(t_screen, "screenshot", lambda *a, **k: {"ok": True, "b64": tiny_b64})
    patcher.set(t_uia, "find_element", lambda *a, **k: {"ok": False, "error": "dry-run"})
    patcher.set(t_uia, "get_ui_controls", lambda *a, **k: {"ok": False, "error": "dry-run"})

    element_mode = hasattr(cfg, "A11Y_BACKEND")
    if element_mode:
        import a11y.provider as a11y_provider
        from bench.fakes import FakeProvider
        fake_provider = FakeProvider(actions_log)
        patcher.set(cfg, "A11Y_BACKEND", "agent_desktop")
        patcher.set(cfg, "A11Y_SETTLE_MAX_SEC", 0)   # the fixed fake snapshot never changes; don't poll
        patcher.set(a11y_provider, "get_provider", lambda: fake_provider)
    patcher.set(wisp.llm, "_get_client", lambda: ScriptedClient(elements=element_mode))

    def fake_capture():
        wisp.capture.coord_space.update(
            {"left": 0, "top": 0, "width": 1920, "height": 1080}, 64, 36)
        return None, tiny_b64, (64, 36)

    patcher.set(wisp.capture, "capture_screen", fake_capture)
    patcher.set(wisp.detector, "detect", lambda: wisp.detector.ContextInfo(
        app_name="DryRun", process_name="dryrun.exe",
        window_title="Dry run", domain="generic"))
    # No GetAsyncKeyState poller thread in dry-run.
    patcher.set(wisp.AgentRunner, "_ensure_poller", classmethod(lambda cls: None))


# --------------------------------------------------------------------------
# One run
# --------------------------------------------------------------------------

def _row(label, commit, task_id, run):
    return {"timestamp": _dt.datetime.now().isoformat(timespec="seconds"),
            "label": label, "commit": commit, "task": task_id, "run": run,
            "seconds": "", "model_calls": "", "steps": "", "success": False,
            "cancelled": False, "error": "", "notes": ""}


def run_once(wisp, counter: dict, task, run_idx: int, label: str, commit: str,
             verbose: bool = False) -> dict:
    row = _row(label, commit, task.id, run_idx)
    token = f"t{int(time.time() * 1000)}r{run_idx}"
    def _print_log(m):
        try:
            print(f"    {m}")
        except Exception:        # noqa: BLE001 - a console encoding error must never abort a run
            pass
    log = _print_log if verbose else (lambda m: None)
    try:
        # ---- precheck (failure skips just this run) ----
        try:
            prompt = task.prompt(token)
            task.precheck()
        except PrecheckFailed as e:
            row["error"] = "precheck failed"
            row["notes"] = str(e)
            return row
        except Exception as e:
            row["error"] = f"precheck error: {e!r}"
            row["notes"] = "run skipped"
            return row

        # ---- agent run ----
        try:
            _, b64, _ = wisp.capture.capture_screen()
            context = wisp.detector.detect()
            cs = wisp.capture.coord_space
            sw, sh = cs.screen_w or 1920, cs.screen_h or 1080
            cfg = wisp.config
            ui = getattr(wisp, "ui", None)       # (overlay, cursor, spinner) with --show-ui
            if ui is None:
                ui = (FakeOverlay(sw, sh),
                      FakeCursor(lambda: getattr(cfg, "ANIMATION_DURATION_MS", 0) / 1000.0),
                      FakeSpinner())
            runner = wisp.AgentRunner(*ui, sw, sh)
            counter["n"] = 0
            t0 = time.perf_counter()
            try:
                steps = runner.run(b64, prompt, context, log=log)
            finally:
                row["seconds"] = round(time.perf_counter() - t0, 3)
                row["model_calls"] = counter["n"]
            row["steps"] = steps
            row["cancelled"] = bool(wisp.AgentRunner._cancelled_flag.is_set())
        except Exception as e:
            row["error"] = repr(e)
            return row

        if row["cancelled"]:
            row["notes"] = "cancelled by user (Esc)"
            return row

        # ---- check ----
        try:
            ok, note = tasks_mod.normalize_check(task.check())
        except Exception as e:
            ok, note = False, f"{tasks_mod.CouldNotVerify}: check raised {e!r}"
        row["success"] = bool(ok)
        row["notes"] = note
        return row
    finally:
        try:
            task.cleanup()
        except Exception as e:
            row["notes"] = (row["notes"] + f" | cleanup error {e!r}").strip(" |")


# --------------------------------------------------------------------------
# CSV + summaries
# --------------------------------------------------------------------------

def append_rows(path, rows: list[dict]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists() or path.stat().st_size == 0
    with open(path, "a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=COLUMNS)
        if new:
            w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in COLUMNS})


def read_rows(path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _num(v) -> Optional[float]:
    try:
        return float(v) if v not in ("", None) else None
    except (TypeError, ValueError):
        return None


def _truthy(v) -> bool:
    return str(v).strip().lower() in ("true", "1")


def _median(vals):
    vals = [v for v in vals if v is not None]
    return statistics.median(vals) if vals else None


def summarize(rows: list[dict]) -> dict[str, dict]:
    """Per task: median seconds / model calls / success rate."""
    out: dict[str, dict] = {}
    for task in dict.fromkeys(r["task"] for r in rows):
        rs = [r for r in rows if r["task"] == task]
        ok = [r for r in rs if _truthy(r["success"])]
        out[task] = {
            "n": len(rs),
            "median_seconds": _median([_num(r["seconds"]) for r in rs]),
            "median_seconds_ok": _median([_num(r["seconds"]) for r in ok]),
            "median_calls": _median([_num(r["model_calls"]) for r in rs]),
            "success_rate": len(ok) / len(rs) if rs else 0.0,
        }
    return out


def _fmt(v, spec="{:.2f}") -> str:
    return "-" if v is None else spec.format(v)


def format_summary(rows: list[dict], title: str = "") -> str:
    s = summarize(rows)
    lines = [title] if title else []
    lines.append(f"{'task':<12}{'n':>3}{'med s':>9}{'med s ok':>10}{'med calls':>11}{'success':>9}")
    for task, v in s.items():
        lines.append(f"{task:<12}{v['n']:>3}{_fmt(v['median_seconds']):>9}"
                     f"{_fmt(v['median_seconds_ok']):>10}{_fmt(v['median_calls'], '{:.1f}'):>11}"
                     f"{v['success_rate'] * 100:>8.0f}%")
    return "\n".join(lines)


def parse_compare_spec(spec: str) -> tuple[str, Optional[str]]:
    """'path[:label]' -> (path, label). A drive-letter colon (index 1) isn't a split."""
    i = spec.rfind(":")
    if i > 1:
        return spec[:i], spec[i + 1:] or None
    return spec, None


def build_groups(specs: list[str], default_csv: str) -> dict[str, list[dict]]:
    """Group rows by label (named per spec; whole file split by label if no label)."""
    groups: dict[str, list[dict]] = {}
    for spec in (specs or [default_csv]):
        path, label = parse_compare_spec(spec)
        rows = read_rows(path)
        labels = [label] if label else list(dict.fromkeys(r["label"] for r in rows))
        for lb in labels:
            name = lb
            if name in groups:
                name = f"{Path(path).stem}:{lb}"
            groups[name] = [r for r in rows if r["label"] == lb]
    return groups


def format_compare(groups: dict[str, list[dict]]) -> str:
    sums = {name: summarize(rows) for name, rows in groups.items()}
    names = list(groups)
    tasks = list(dict.fromkeys(t for s in sums.values() for t in s))
    lines = []
    for task in tasks:
        lines.append(f"[{task}]")
        lines.append(f"  {'label':<24}{'n':>3}{'med s':>9}{'med calls':>11}{'success':>9}")
        for name in names:
            v = sums[name].get(task)
            if not v:
                lines.append(f"  {name:<24}{'-':>3}")
                continue
            lines.append(f"  {name:<24}{v['n']:>3}{_fmt(v['median_seconds']):>9}"
                         f"{_fmt(v['median_calls'], '{:.1f}'):>11}{v['success_rate'] * 100:>8.0f}%")
        if len(names) >= 2:
            a, b = sums[names[0]].get(task), sums[names[-1]].get(task)
            if a and b and a["median_seconds"] is not None and b["median_seconds"] is not None:
                d = b["median_seconds"] - a["median_seconds"]
                pct = f" ({d / a['median_seconds'] * 100:+.0f}%)" if a["median_seconds"] else ""
                lines.append(f"  delta {names[-1]} vs {names[0]}: {d:+.2f}s{pct}")
    return "\n".join(lines)


# --------------------------------------------------------------------------
# Bench driver
# --------------------------------------------------------------------------

def countdown(seconds: int = 5, sleep: Callable = time.sleep, out: Callable = print):
    out("=" * 62)
    out(" Wisp will control your mouse. Esc cancels, F9 pauses. Hands off.")
    out("=" * 62)
    for i in range(seconds, 0, -1):
        out(f"  starting in {i}...")
        sleep(1)


def run_bench(wisp, counter, tasks: list, runs: int, label: str, commit: str,
              out_csv, settle_sec: float = INTER_TASK_SLEEP,
              verbose: bool = False, sleep: Callable = time.sleep) -> list[dict]:
    """Run every task ``runs`` times. Finalizers always run at the very end."""
    all_rows: list[dict] = []
    stop = False
    try:
        for ti, task in enumerate(tasks):
            for run_idx in range(1, runs + 1):
                print(f"[{task.id}] run {run_idx}/{runs} ...", flush=True)
                row = run_once(wisp, counter, task, run_idx, label, commit, verbose)
                all_rows.append(row)
                append_rows(out_csv, [row])
                print(f"    {'-' if row['seconds'] == '' else row['seconds']}s "
                      f"calls={'-' if row['model_calls'] == '' else row['model_calls']} "
                      f"success={row['success']} {row['error'] or row['notes']}")
                if row["cancelled"]:
                    stop = True
                    break
                if settle_sec:
                    sleep(settle_sec)
            if stop:
                print("Cancelled - stopping the bench.")
                break
    finally:
        for task in tasks:
            try:
                task.finalize()
            except Exception as e:
                print(f"finalize({task.id}) failed: {e!r}")
    return all_rows


def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(prog="bench.run_bench", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--wisp-root", default=str(REPO_ROOT))
    p.add_argument("--label", default="run")
    p.add_argument("--runs", type=int, default=2)
    p.add_argument("--tasks", default=",".join(tasks_mod.default_task_names()),
                   help="default depends on the OS (Windows: notepad,nightlight,explorer,calculator; "
                        "macOS: textedit,finder; nightshift is opt-in)")
    p.add_argument("--force", action="store_true",
                   help="macOS textedit: run even if TextEdit already has documents "
                        "(only documents containing the run token are ever closed)")
    p.add_argument("--out", default=None)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--verbose", action="store_true")
    p.add_argument("--show-ui", action="store_true",
                   help="live runs: show the real Wisp overlay, cursor and HUD (not with --dry-run)")
    p.add_argument("--compare", nargs="*", metavar="CSV[:LABEL]", default=None,
                   help="compare medians; no args = group --out CSV by label")
    args = p.parse_args(argv)

    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="replace")

    if args.compare is not None:
        default = args.out or (DEFAULT_DRY_OUT if args.dry_run else DEFAULT_OUT)
        print(format_compare(build_groups(args.compare, default)))
        return 0

    if args.show_ui and args.dry_run:
        p.error("--show-ui cannot be combined with --dry-run (dry runs are headless)")

    out = args.out or (DEFAULT_DRY_OUT if args.dry_run else DEFAULT_OUT)
    names = [n.strip() for n in args.tasks.split(",") if n.strip()]
    patcher = Patcher()
    atexit.register(close_a11y)         # last resort (os-level exits, unhandled errors)
    try:
        wisp = load_wisp(args.wisp_root, patcher)
        commit = git_commit(wisp.root)
        counter = install_call_counter(wisp, patcher)
        if args.dry_run:
            install_dry_run(wisp, patcher)
            hook_log: list = []
            tasks = tasks_mod.build_fake_tasks(names, hook_log)
            settle = 0.0
            print(f"DRY RUN: no real input, windows, Settings or network. commit={commit}")
        else:
            from core.logging_setup import setup_logging
            setup_logging()      # live runs write logs/app.log like main.py
            tasks = tasks_mod.build_live_tasks(names, force=args.force)
            settle = INTER_TASK_SLEEP

        def _go():
            if not args.dry_run:
                countdown(5)
            return run_bench(wisp, counter, tasks, args.runs, args.label, commit,
                             out, settle_sec=settle, verbose=args.verbose)

        rows = _run_with_ui(wisp, _go) if args.show_ui else _go()
    finally:
        if not args.dry_run:
            close_a11y()          # normal, exception, Ctrl+C, Esc-cancel and --show-ui exits
        patcher.restore()

    print()
    print(format_summary(rows, f"=== {args.label} @ {commit} ==="))
    print(f"\nresults appended to {out}")
    return 0


def _run_with_ui(wisp, work: Callable):
    """Build the real Overlay/AssistantCursor/LoadingSpinner like main.py: Qt owns THIS (main) thread,
    ``work`` runs on a worker thread once the overlay is ready, then the Qt loop is quit."""
    import threading
    from ui.overlay import Overlay
    from ui.cursor import AssistantCursor
    from ui.loading import LoadingSpinner
    from wisp_platform import plat

    overlay = Overlay()
    box: dict = {}

    def worker():
        try:
            overlay.wait_ready()
            prepare = getattr(plat, "prepare_app", None)
            if prepare:
                overlay.run_on_main(lambda: prepare(overlay.app, overlay.window))
            wisp.ui = (overlay, AssistantCursor(overlay), LoadingSpinner(overlay))
            box["rows"] = work()
        except BaseException as e:      # noqa: BLE001 - re-raised on the main thread below
            box["error"] = e
        finally:
            if not getattr(wisp, "dry_run", False):
                close_a11y()      # before the Qt loop quits: the main-thread exit path may not unwind
            overlay.stop()

    t = threading.Thread(target=worker, name="bench-worker", daemon=True)
    t.start()
    overlay.start()                      # blocks in the Qt event loop until overlay.stop()
    t.join()
    if "error" in box:
        raise box["error"]
    return box.get("rows", [])


if __name__ == "__main__":
    sys.exit(main())
