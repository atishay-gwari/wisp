# Evaluation — make "state-of-the-art" provable

A demo improves by feel; a product improves by number. This harness is what lets
you say a change made Wisp better and prove it. Stand it up **before** the
latency/accuracy work so every change has a before/after.

## What to measure

For each task, record:

- **Success** (bool) — did the end state satisfy the task? This is the headline.
- **Model calls** — number of LLM round-trips (the latency driver).
- **Wall-clock seconds** — total time from task start to `done()`/timeout.
- **Action steps** — clicks/types/etc. executed (already returned by
  `AgentRunner.run()`).
- **Wrong-click rate** — actions that produced no/incorrect screen change.
- **Outcome** — `done` / `stalled` / `max_steps` / `error` / `cancelled`.
- **Tokens** (if available from the API response) — cost proxy.

Aggregate as mean ± stddev across the suite, and always report success rate
alongside speed so you never celebrate a speedup that tanked accuracy.

## The task suite

Build ~10–15 realistic, deterministic, checkable tasks. Cover the breadth Wisp
targets:

- Simple single-click: "open the Extensions panel in VS Code."
- Type + submit: "search for 'weather' in the Start menu and open it."
- Multi-step: "in Notepad, type 'hello world' and save to Desktop as note.txt."
- Menu navigation: "in the browser, open a new tab."
- Ambiguous target (stress grounding): "click the second result."
- A task that *should* fail gracefully (target absent) — tests stall detection.

Store them as JSON with a machine-checkable success condition where possible
(file exists, window title contains X, a UIA element is present). For tasks that
need a human eye, mark them `manual` and review the trace.

```json
{
  "id": "notepad-save",
  "prompt": "In Notepad, type 'hello world' and save it to the Desktop as note.txt",
  "setup": "open -a notepad",
  "success_check": {"type": "file_exists", "path": "~/Desktop/note.txt"},
  "max_steps": 15
}
```

## Two evaluation modes

**1. Live (end-to-end, on a real desktop).** Runs the full app against real
windows. Highest fidelity, but flaky and slow, and needs a controlled machine/VM
so state is reproducible. Use a clean VM snapshot per run if you can. This is the
only way to measure true success rate.

**2. Trace replay (offline, fast, deterministic).** Wisp already appends to
`sessions.json`; extend logging to capture the full message trace (screenshots,
tool calls, results) per task. Then you can replay a trace and assert on
behavior, count model calls, and diff prompts — without driving a real desktop.
Great for CI and for catching regressions in the *loop logic* (e.g. "did the
prompt change reduce calls without changing decisions?").

`scripts/wisp_bench.py` scaffolds both: a task runner that shells out to the app
(or imports `run_agent` with a mock executor) and an aggregator that prints the
report.

## Instrumenting the code

Minimal hooks needed in `ai/agent.py` / `executor/agent_runner.py`:

- Count model calls: increment a counter each time `_call_with_retry` returns a
  response. Expose it on the run result.
- Record per-action outcome + whether the screen changed (compare image hashes
  before/after) to compute wrong-click rate.
- Persist a structured trace (timestamps, tool, args, ok, model used) to a
  per-run JSON next to `sessions.json`.

Keep all of this behind a `config.BENCHMARK_MODE` flag so it adds zero overhead
in normal use.

## The regression report

After a change, run the suite on old vs new and emit a table:

```
config        success   calls/task   sec/task   wrong-click
baseline        82%         5.4         14.1s        9%
direct-click    80%         1.9          5.3s        14%
+ grounding     88%         2.3          6.0s         5%
```

This is the artifact that makes the case. The middle row shows the raw speed win
from the prompt rewrite (and the accuracy dip); the third shows grounding earning
the accuracy back at small cost. Decisions become obvious when you can see the
curve.

## Optional: use the skill-creator eval loop

If you want a richer review UI, the `skill-creator` skill ships an eval viewer
and benchmark aggregator (`eval-viewer/generate_review.py`,
`scripts/aggregate_benchmark.py`). You can borrow the JSON shapes and the
viewer to review traces side-by-side. Not required — a plain table is enough to
drive decisions.

## Cadence

- Run the full suite before/after any latency or accuracy change.
- Keep a CSV of every run so you can see the trajectory over time.
- Treat a success-rate drop > a few points as a blocker unless the speed win is
  large and the user explicitly accepts the trade.
