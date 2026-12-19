#!/usr/bin/env python3
"""
wisp_bench.py — starter benchmark harness for Wisp / assistant-cursor.

Purpose
-------
Make "state-of-the-art" provable. This is a SKELETON you extend: it defines the
task suite format, the metrics, and the regression report so every latency /
accuracy change has a measurable before/after. See references/evaluation.md.

It supports two modes:

  1. live      — drive the real app end-to-end (highest fidelity, flaky/slow).
                 You wire run_task_live() to your app entry point or to
                 ai.agent.run_agent with a real executor on a controlled VM.
  2. replay    — replay a recorded message trace and assert on behavior
                 (deterministic, fast, good for CI / loop-logic regressions).

This file intentionally has NO hard dependency on the Wisp modules so it can be
dropped in and filled out. The integration points are marked `TODO`.

Usage
-----
    python wisp_bench.py --suite tasks.json --mode replay --out results.csv
    python wisp_bench.py --suite tasks.json --mode live --label direct-click

Then compare two result CSVs:
    python wisp_bench.py --compare baseline.csv direct-click.csv
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import statistics
import sys
import time
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Optional


# --------------------------------------------------------------------------- #
# Task + result models
# --------------------------------------------------------------------------- #

@dataclass
class Task:
    id: str
    prompt: str
    setup: Optional[str] = None            # shell cmd to set up state (optional)
    success_check: dict[str, Any] = field(default_factory=dict)
    max_steps: int = 25


@dataclass
class Result:
    task_id: str
    label: str
    success: bool = False
    model_calls: int = 0
    action_steps: int = 0
    wall_seconds: float = 0.0
    wrong_clicks: int = 0
    outcome: str = "unknown"               # done|stalled|max_steps|error|cancelled
    tokens: int = 0
    note: str = ""


# --------------------------------------------------------------------------- #
# Success checks
# --------------------------------------------------------------------------- #

def check_success(check: dict[str, Any]) -> bool:
    """Evaluate a task's machine-checkable success condition.

    Extend with the check types your suite needs. Tasks needing human judgment
    should use {"type": "manual"} and be reviewed from the trace.
    """
    kind = check.get("type", "manual")
    if kind == "manual":
        return False  # require human grading; surfaced in the report
    if kind == "file_exists":
        return Path(os.path.expanduser(check["path"])).exists()
    if kind == "file_contains":
        p = Path(os.path.expanduser(check["path"]))
        return p.exists() and check["text"] in p.read_text(errors="ignore")
    # TODO: add "window_title_contains", "uia_element_present", etc.
    raise ValueError(f"unknown success_check type: {kind!r}")


# --------------------------------------------------------------------------- #
# Runners — fill these in to integrate with Wisp
# --------------------------------------------------------------------------- #

def run_task_live(task: Task, label: str) -> Result:
    """Drive the real app for one task and collect metrics.

    Integration points (see references/evaluation.md):
      - Run task.setup if present (shell) to put the desktop in a known state.
      - Invoke Wisp's pipeline for task.prompt. The cleanest hook is to import
        ai.agent.run_agent with the real executor, OR to expose a headless
        entry point in main.py that returns a run summary.
      - Make run_agent return (or log) model_calls, action_steps, outcome,
        tokens. Count model_calls by incrementing in _call_with_retry; count
        wrong_clicks by hashing the screen before/after each action.
      - Best practice: run on a VM snapshot so state is reproducible.
    """
    r = Result(task_id=task.id, label=label)
    t0 = time.time()
    try:
        if task.setup:
            os.system(task.setup)
            time.sleep(1.5)

        # TODO: invoke Wisp here and populate the metrics below.
        #   summary = run_wisp_headless(task.prompt, max_steps=task.max_steps)
        #   r.model_calls  = summary.model_calls
        #   r.action_steps = summary.action_steps
        #   r.outcome      = summary.outcome
        #   r.tokens       = summary.tokens
        raise NotImplementedError(
            "Wire run_task_live() to your app entry point — see the docstring."
        )
    except NotImplementedError as e:
        r.outcome, r.note = "error", str(e)
    except Exception as e:  # noqa: BLE001
        r.outcome, r.note = "error", repr(e)
    finally:
        r.wall_seconds = round(time.time() - t0, 2)
        if r.outcome not in ("error",):
            r.success = check_success(task.success_check)
    return r


def run_task_replay(task: Task, label: str, trace_dir: Path) -> Result:
    """Replay a recorded message trace and assert on behavior.

    Expects a trace file at trace_dir/<task.id>.json containing the message
    sequence + tool calls Wisp logged in BENCHMARK_MODE. This lets you regression
    test the loop logic (e.g. "did the prompt change cut model_calls without
    changing the click decisions?") without a real desktop.
    """
    r = Result(task_id=task.id, label=label)
    trace_path = trace_dir / f"{task.id}.json"
    if not trace_path.exists():
        r.outcome, r.note = "error", f"no trace at {trace_path}"
        return r
    trace = json.loads(trace_path.read_text())

    # Derive metrics from the recorded trace.
    r.model_calls = sum(1 for m in trace.get("messages", []) if m.get("role") == "assistant")
    tool_events = trace.get("tool_events", [])
    r.action_steps = sum(1 for e in tool_events
                         if e["name"] not in ("screenshot", "get_ui_controls",
                                              "find_element", "done"))
    r.wrong_clicks = sum(1 for e in tool_events if e.get("no_visual_change"))
    r.outcome = trace.get("outcome", "unknown")
    r.success = trace.get("success", r.outcome == "done")
    r.wall_seconds = trace.get("wall_seconds", 0.0)
    r.tokens = trace.get("tokens", 0)
    return r


# --------------------------------------------------------------------------- #
# Suite runner + reporting
# --------------------------------------------------------------------------- #

def load_suite(path: str) -> list[Task]:
    raw = json.loads(Path(path).read_text())
    return [Task(**t) for t in raw]


def run_suite(tasks: list[Task], mode: str, label: str,
              trace_dir: Optional[Path]) -> list[Result]:
    results = []
    for t in tasks:
        print(f"[{mode}] {t.id} … ", end="", flush=True)
        if mode == "live":
            r = run_task_live(t, label)
        elif mode == "replay":
            r = run_task_replay(t, label, trace_dir or Path("traces"))
        else:
            raise ValueError(f"unknown mode {mode!r}")
        print(f"{r.outcome} success={r.success} calls={r.model_calls} "
              f"{r.wall_seconds}s")
        results.append(r)
    return results


def write_csv(results: list[Result], out: str) -> None:
    with open(out, "w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(asdict(results[0]).keys()))
        w.writeheader()
        for r in results:
            w.writerow(asdict(r))
    print(f"\nwrote {out}")


def summarize(results: list[Result]) -> dict[str, float]:
    n = len(results) or 1
    def mean(key: str) -> float:
        vals = [getattr(r, key) for r in results]
        return round(statistics.mean(vals), 2) if vals else 0.0
    return {
        "n": len(results),
        "success_rate": round(sum(r.success for r in results) / n, 3),
        "calls_per_task": mean("model_calls"),
        "sec_per_task": mean("wall_seconds"),
        "steps_per_task": mean("action_steps"),
        "wrong_click_rate": round(
            sum(r.wrong_clicks for r in results)
            / max(1, sum(r.action_steps for r in results)), 3),
    }


def print_report(label: str, results: list[Result]) -> None:
    s = summarize(results)
    print(f"\n=== {label} (n={s['n']}) ===")
    print(f"  success rate   : {s['success_rate']*100:.0f}%")
    print(f"  calls / task   : {s['calls_per_task']}")
    print(f"  seconds / task : {s['sec_per_task']}")
    print(f"  steps / task   : {s['steps_per_task']}")
    print(f"  wrong-click    : {s['wrong_click_rate']*100:.0f}%")


def compare(csv_a: str, csv_b: str) -> None:
    def load(path: str) -> list[Result]:
        with open(path) as f:
            return [Result(**{k: _coerce(k, v) for k, v in row.items()})
                    for row in csv.DictReader(f)]
    a, b = load(csv_a), load(csv_b)
    print_report(Path(csv_a).stem, a)
    print_report(Path(csv_b).stem, b)
    sa, sb = summarize(a), summarize(b)
    print("\n=== delta (b - a) ===")
    for k in ("success_rate", "calls_per_task", "sec_per_task", "wrong_click_rate"):
        print(f"  {k:16}: {round(sb[k]-sa[k], 3):+}")


def _coerce(key: str, v: str):
    if key in ("success",):
        return v in ("True", "true", "1")
    if key in ("model_calls", "action_steps", "wrong_clicks", "tokens"):
        return int(float(v or 0))
    if key in ("wall_seconds",):
        return float(v or 0)
    return v


# --------------------------------------------------------------------------- #
# CLI
# --------------------------------------------------------------------------- #

def main(argv: Optional[list[str]] = None) -> int:
    p = argparse.ArgumentParser(description="Wisp benchmark harness (starter).")
    p.add_argument("--suite", help="path to tasks.json")
    p.add_argument("--mode", choices=["live", "replay"], default="replay")
    p.add_argument("--label", default="run", help="config label for this run")
    p.add_argument("--trace-dir", default="traces", help="replay traces dir")
    p.add_argument("--out", default="results.csv")
    p.add_argument("--compare", nargs=2, metavar=("A.csv", "B.csv"),
                   help="compare two result CSVs and print the delta")
    args = p.parse_args(argv)

    if args.compare:
        compare(*args.compare)
        return 0

    if not args.suite:
        p.error("--suite is required unless using --compare")

    tasks = load_suite(args.suite)
    results = run_suite(tasks, args.mode, args.label, Path(args.trace_dir))
    if results:
        write_csv(results, args.out)
        print_report(args.label, results)
    return 0


if __name__ == "__main__":
    sys.exit(main())
