# Wisp timing harness

Times the same 3 tasks (Notepad line, Night light on, open Documents in Explorer)
through the real `AgentRunner.run(...)` on any Wisp checkout/tag.

## Live run (moves your real mouse!)

```
python -m bench.run_bench --wisp-root <checkout> --label <name> --runs 2 \
    [--tasks notepad,nightlight,explorer,calculator] [--out bench/results.csv]
```

- `--wisp-root` defaults to this repo; for older tags use a git worktree
  (`git worktree add ../wisp-v1 <tag>`). The worktree needs its own `.env`
  (or `OPENROUTER_API_KEY` set in the environment). Run from this repo so `bench` imports.
- A 5 s countdown precedes the run. **Hands off. Esc cancels (stops the whole bench), F9 pauses.**
- Config overrides applied: selection capture, session memory, Safe Mode, TTS all off.
- Rows are appended to the CSV (`timestamp,label,commit,task,run,seconds,model_calls,steps,success,cancelled,error,notes`); commit it.
- Close Notepad and any Explorer window titled "Documents" first (prechecks skip the run otherwise).
- Notepad: Windows 11 restores your previous tabs. The task asks for a NEW tab (Ctrl+N), but if a restored
  document (e.g. a file with secrets) is active Wisp now refuses to act in a sensitive file. At cleanup the bench
  prints a loud `WARNING` for any Notepad window titled `*<file>` (unsaved restored tab); it never saves or closes
  it for you - open Notepad and discard that change yourself.
- The agent-desktop state dir (`<tmp>/wisp-a11y/snapshots`, full element values) is wiped on every bench exit path.
- Night light: your original state is recorded at the first precheck and restored at the very end.
  It is toggled headlessly through the Settings UIA Toggle pattern; Settings windows are closed with WM_CLOSE.
- Cleanup only closes/terminates things the run created (new notepad.exe PIDs, new Explorer windows). `explorer.exe` is never killed.
- A check that cannot verify fails loudly (`could not verify: ...`) - never a false pass.

## macOS

Tasks `textedit`, `finder` (default) and `nightshift` (opt-in) live in `bench/tasks_mac.py`; `python -m bench.mac_probe` is a read-only environment check. See `docs/MAC_TESTING.md`.

## Seeing Wisp's UI during live runs (`--show-ui`)

`python -m bench.run_bench --show-ui ...` builds the real overlay, glowing cursor and HUD pill exactly like
`main.py` (Qt on the main thread, the bench on a worker thread; the Qt loop quits when the bench ends and the
exit code is the bench's). Without it the bench uses headless fakes. Not supported with `--dry-run`.

## Dry run (safe, no side effects)

`python -m bench.run_bench --dry-run --runs 1 --label dry` (writes `bench/results_dryrun.csv` by default).
Fake model client, recorded input, fake capture/context/tasks; no poller thread.

## Compare

```
python -m bench.run_bench --compare a.csv:old b.csv:new
python -m bench.run_bench --compare --out bench/results.csv     # group one CSV by label
```
Medians are over timed rows (skipped prechecks have blank seconds); `med s ok` uses successful runs only.

## Before a live run
- Close Notepad, any Explorer window showing Documents, and Windows Settings.
  Reading or setting Night light opens Settings > Display and then closes it.
- Older tags: create worktrees **inside** this repo, e.g. `git worktree add .worktrees/main main`.
  Wisp's `load_dotenv()` searches parent folders, so it finds this repo's `.env`;
  the key is never copied.
