# Wisp — where to change what

Read `ARCHITECTURE.md` for how a step flows; this page tells you which file to open.

## Where do I change…?

| I want to… | Open | Also touch |
|---|---|---|
| add or change an agent tool (schema, tooltip text, voice line, Safe Mode flag) | `ai/tools.py` | `executor/dispatch.py` if it needs new routing; `tests/tool_registry_expected.json` |
| change the system prompt | `ai/prompts.py` | |
| change model, retries or the fallback chain | `ai/llm.py` | `config.py` (`AI_MODEL`, `MODEL_FALLBACKS`) |
| change the agent loop (steps, stall handling, message order) | `ai/loop.py` | `ai/history.py` for compression and pruning |
| change what the model sees each step (element list, thin-tree screenshot) | `executor/observer.py` | `a11y/tree.py` (row format, secret filtering) |
| change how an element action runs (headless first, STALE_REF retry, pointer fallback) | `a11y/act.py` | `a11y/provider.py`, `a11y/client.py` |
| change where snapshots come from (agent-desktop vs UIA), window scoping, web depth/timeout | `a11y/provider.py`, `executor/observer.py` (`_scope`) | `config.py` (`A11Y_BACKEND`, `A11Y_WEB_*`), `a11y/tree.py` (`_choose_web` row cap) |
| change scroll (wheel units, element/window-centre targets) | `tools/actions.py`, `executor/dispatch.py` (`_scroll`) | `wisp_platform/windows.py` (`wheel_delta`), `ai/tools.py` |
| change the glowing cursor look or animation | `ui/cursor.py` | `config.py` (colours) |
| change tooltips, HUD pill, input box, toasts | `ui/tooltip.py`, `ui/loading.py`, `ui/input_dialog.py`, `ui/overlay.py` | `ui/panel.py` |
| change Safe Mode (what asks first, the confirm card) | `ui/confirm_dialog.py` and the `destructive` flag in `ai/tools.py` | `executor/runner.py` |
| change per-step cursor, voice, pause and cancel handling | `executor/runner.py` | |
| change the hotkey, the pipeline or the follow-up prompt | `main.py` (hotkey: `plat.start_hotkey`; Windows uses RegisterHotKey, pynput fallback) | `core/app_state.py`, `wisp_platform/windows.py` |
| change Windows or macOS specifics (screen size, keys, blur, active window) | `wisp_platform/` | `wisp_platform/windows.py`, `wisp_platform/base.py` |
| change screenshot capture, which monitor is captured, or coordinate mapping | `core/capture.py` | `ai/coords.py` |
| change how apps are opened (`open_app`: switch-or-launch, aliases) or how links open (`open_url`) | `wisp_platform/windows.py`, `wisp_platform/mac.py` | `executor/dispatch.py`, `executor/guards.py` (`build_url`), `ai/prompts.py` |
| change a guard that refuses a bad call (off-image click, typing into a label, repeated failure, administrator window) | `ai/coords.py` (`out_of_image_refusal`), `executor/guards.py` (incl. `reason_mismatch`), `executor/progress.py`, `executor/dispatch.py` (`_elevation_error`) | `config.py` (`REPEAT_FAIL_LIMIT`, `NO_PROGRESS_STREAK`), `ARCHITECTURE.md` "Robustness" |
| change the no-progress nudge | `executor/observer.py` (`_track_progress`) | `ai/loop.py` |
| change `ask_user` (question box for sign-in, CAPTCHA, profile choice) | `executor/runner.py` (`_ask_user`) | `ai/tools.py`, `ai/prompts.py` |
| check on or stop a running Wisp (`main.py --status`, `--stop [--force]`) | `core/control.py` (`graceful_stop`) | `main.py` |
| change a setting or default | `config.py` | `.env.example` for secrets |
| test on macOS | `docs/MAC_TESTING.md` | `bench/mac_probe.py`, `bench/tasks_mac.py` |
| change the benchmark | `bench/run_bench.py`, `bench/tasks.py` | `bench/README.md` |

## Tests

| Area | File |
|---|---|
| layer rules and module headers | `tests/test_layers.py` |
| doc paths exist | `tests/test_docs_paths.py` |
| tool table | `tests/test_tool_registry.py` |
| agent loop | `tests/test_agent_loop.py`, `tests/test_agent_elements.py`, `tests/test_agent_helpers.py` |
| runner and dispatch | `tests/test_runner_dispatch.py`, `tests/test_runner_elements.py` |
| element actions, tree, provider | `tests/test_a11y_act.py`, `tests/test_a11y_tree.py`, `tests/test_a11y_provider.py` |
| observer | `tests/test_observer.py` |
| coordinates | `tests/test_capture_coords.py` |
| platform layer, open_app, capture monitor choice | `tests/test_platform.py`, `tests/test_open_app.py` |
| guard layers, open_url, ask_user, elevation, status/stop control | `tests/test_robustness.py` |
| window-scoped/deep web snapshots, wheel scroll, reason guard, graceful stop | `tests/test_web_scope.py` |
| benchmark harness | `tests/test_bench.py` |
| UWP app resolution, hotkey, 5xx fallback, thin list after open_app, calculator task | `tests/test_reliability.py` |

## Rules that must not break

- **Coordinates:** the model sees image pixels only; convert at the tool boundary with `core/capture.py` `coord_space` (`ai/coords.py`). Never mix image and screen pixels.
- **Threads:** touch Qt only on the main thread, via `overlay.run_on_main`.
- **Esc always cancels** the running task, even while paused or waiting on a confirm.
- **Windows calls** (`win32*`, `ctypes.windll`, `pywinauto`, `psutil`) live only in `wisp_platform/windows.py`, `wisp_platform/win_acrylic.py` and `tools/uia.py`. Everything else uses `from wisp_platform import plat`.
- **Passwords and protected fields are never sent to the model** (`a11y/tree.py`).
- **Pointer fallback only when the headless action provably was not delivered**, so a toggle can never fire twice (`a11y/act.py`).
- **Never read or commit `.env`.** Tools must not open it.
- **Layer rules** (who may import whom) are enforced by `tests/test_layers.py`; fix the import, don't edit the rule.
- Every module starts with `# <path> — <what it does>` and a `Used by:` line.

## How to verify a change

```
C:/Users/atish/.conda/envs/assistant-cursor/python.exe -m pytest
C:/Users/atish/.conda/envs/assistant-cursor/python.exe -m bench.run_bench --dry-run --runs 1 --label dry --out bench/_dry.csv
```

The dry run uses a fake model and mocked input: expect 100% success and 2 model calls per task. Delete `bench/_dry.csv` afterwards.

**Never run Wisp live without the user's OK — it moves the real mouse and types on the real keyboard.**
