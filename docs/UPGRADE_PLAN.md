# Wisp upgrade: speed → agent-desktop → Windows + macOS

Living document. A box is ticked only after Opus has reviewed the Sonnet subagent's diff and re-run the tests.
Branch: `wisp-speed-xplat` · Backup: tag `backup/pre-upgrade` (and branch `wip/latency-prompt`) · Phase tags: `phase-N-done`

---

## 1. Why

| Problem | Where | Fix |
|---|---|---|
| A ~150 KB screenshot is sent on most model calls | `ai/agent.py` | Send a compact element list from the accessibility tree; screenshots only as fallback |
| UI reads are slow (Python walks the whole UIA tree; cache cleared every call) | `tools/uia.py` | Phase 1: cache + scoped walk. Phase 3: replace with agent-desktop (native) |
| Fixed sleeps after every action | `executor/agent_runner.py` | Config-driven, shortened |
| Windows-only (9 files call win32 / `ctypes.windll`) | see §3 | Move behind `wisp_platform/` with `windows.py` and `mac.py` |

The AI model does not change: **gemini-2.5-flash via OpenRouter** (fallbacks: flash-lite, gpt-4o-mini).
**agent-desktop** (vercel-labs, Apache-2.0) is not an AI model. It is a native library that reads the OS accessibility tree (Windows UIA, macOS AX) and performs actions on elements.

---

## 2. Architecture

### Current: one agent step

```
ai/agent.py run_agent()
  → model gets: prompt + screenshot (~150 KB JPEG)
  → model guesses pixels: click(x, y)
  → _args_to_screen()                       image px → screen px (core/capture.coord_space)
  → executor/agent_runner._handle_tool()    animate cursor, sleep, pyautogui click
  → maybe screenshot() or get_ui_controls() (slow Python UIA walk) → next model call
```

### Target: one agent step

```
ai/agent.py run_agent()
  → model gets: prompt + element list (text, a few KB)
        e1 button "Save" · e2 edit "Search" · e3 tab "Display"
     (a11y/client.py → agent_desktop_ffi in-process: ad_snapshot, no process per step)
  → model picks: click_ref("e1")
  → executor/agent_runner._handle_tool()
        ref → bounds (from snapshot) → screen px → animate the glowing cursor there
        a11y.act(e1, "click")   (headless)  — or pyautogui at the centre when the action
                                               can't run headless (right/double-click, drag, hover)
        STALE_REF → re-snapshot, match role+name, retry once
  → next step: fresh element list. Screenshot only if the tree is thin or the model asks.
```

### Target layout

```
ai/agent.py            agent loop, tool schema, prompt (shared)
executor/agent_runner  tool dispatch + cursor animation (shared)
a11y/
  client.py            agent-desktop wrapper (FFI first, `agent-desktop mcp` fallback)
  tree.py              snapshot → compact rows + ref→bounds map
wisp_platform/         (not `platform/` — that would shadow Python's stdlib module)
  __init__.py          picks windows.py or mac.py by sys.platform
  base.py              Protocol: virtual_screen, primary_size, cursor_pos, foreground_app,
                       bring_to_front, KeyWatcher (Esc/F9/Space/Enter/S), enable_blur
  windows.py           all win32 / ctypes.windll code lives here only
  mac.py               pyobjc (AppKit/Quartz)
core/                  overlay, cursor, panels, capture, FSM (shared, Qt)
tools/actions.py       pyautogui input (shared, also the headless fallback)
tools/uia.py           pywinauto backend, kept as fallback until Phase 6
tests/                 offline pytest suite
bench/                 timing harness (live, Phase 7)
```

### Rules that never change
1. **Coordinates:** the model sees image pixels only. Conversion happens at the tool boundary through `core/capture.coord_space`. agent-desktop bounds are screen pixels and are converted with `to_image` before the model sees them.
2. **Threads:** Qt objects are touched only on the main thread, through `overlay.run_on_main`.
3. **Safety:** Safe Mode, F9 pause and Esc cancel keep working at every phase.
4. **Rollback:** every new path sits behind a `config.py` flag (`A11Y_BACKEND`, `SCREENSHOT_FALLBACK`).
5. `.env` is never read or written by tooling.

---

## 3. Windows-only code to move (Phase 4)

| File | Windows API |
|---|---|
| `context/detector.py` | win32gui, win32process, psutil |
| `core/win_acrylic.py` | SetWindowCompositionAttribute |
| `core/overlay.py` | GetSystemMetrics (virtual screen) |
| `core/confirm_dialog.py` | GetAsyncKeyState, GetSystemMetrics |
| `core/input_dialog.py` | GetSystemMetrics, SetForegroundWindow |
| `core/loading.py` | GetSystemMetrics |
| `core/capture.py` | GetCursorPos |
| `executor/agent_runner.py` | GetAsyncKeyState (Esc/F9), GetSystemMetrics |
| `tools/uia.py` | win32gui, pywinauto (replaced by agent-desktop) |

---

## 4. Tracker

### Phase 0: Foundations
- [x] 0.1 Tag `backup/pre-upgrade`; pytest + pytest-mock in `requirements-dev.txt` / `environment.yml`, installed
- [x] 0.2 This document
- [x] 0.3 `tests/` offline suite pinning current behaviour (CoordSpace, agent helpers, run_agent with a fake client, AppFSM, dispatch routing)
- [x] 0.4 `bench/run_bench.py`: Notepad line · Night light on (reset off before/after) · Explorer → Documents; results → `bench/results.csv`
- [x] 0.5 Offline dry run of the bench with a fake model and mocked actions
- [x] Tag `phase-0-done`, push

### Phase 1: Faster pywinauto (fallback backend)
- [x] 1.1 `tools/uia.py`: per-HWND cache, scoped walk with time budget and node cap
- [x] 1.2 Remove the fixed `time.sleep(0.25)` for keyboard tooltips (config-driven)
- [x] 1.3 Tests: mocked UIA tree, cache reuse, budget respected
- [x] Tag `phase-1-done`, push

### Phase 2: agent-desktop proof of concept (go/no-go)
- [x] 2.1 Install agent-desktop; locate `agent_desktop_ffi.dll` + header
- [x] 2.2 `a11y/client.py` (ctypes; MCP fallback)
- [x] 2.3 Read-only probe of Notepad / Settings / Explorer: time, size, bounds vs mss pixels
- [x] 2.4 Decision recorded below: GO (agent-desktop via MCP, UIA fallback)
- [x] Tag `phase-2-done`, push

### Phase 3: Element list instead of screenshots
- [x] 3.1 `a11y/tree.py`: compact rows (≤150), ref→bounds
- [x] 3.1b (3A) `a11y/provider.py` (agent-desktop primary, UIA fallback) + `a11y/act.py` (headless first; pointer fallback only when the action provably was not dispatched; one STALE_REF retry on same role+name)
- [x] 3.2 `ai/agent.py`: element tools (`click_element`, `toggle_element`, `type_into`, `set_value`, `select_option`, `find_elements`, `refresh_elements`, …); element list first; screenshot only when thin/failed/asked; only the latest list kept in history
- [x] 3.3 `executor/agent_runner.py` + `executor/observer.py`: bounds → cursor animation → act (fallback + STALE_REF retry live in `a11y/act.py`); Safe Mode covers element tools; `_dispatch` missing-arg KeyError fixed
- [x] 3.4 `config.A11Y_BACKEND` switch (`"off"` = legacy screenshot mode); provider warmed at startup, closed at exit
- [x] 3.5 Tests with a fake client (318 passing; bench dry run 100%)
- [x] Tag `phase-3-done`, push

### Phase 4: `wisp_platform/` layer
- [x] 4.1 `base.py` Protocol + selector (`from wisp_platform import plat`)
- [x] 4.2 `windows.py` holds all code from §3 (acrylic moved to `wisp_platform/win_acrylic.py`)
- [x] 4.3 Call sites switched to a `KeyWatcher` interface (Windows keeps GetAsyncKeyState polling; pynput watcher ready for macOS)
- [x] 4.4 `config.UI_FONT` per platform
- [x] 4.5 Tests: no `windll`/`win32` outside `wisp_platform/windows.py`; Protocol conformance; KeyWatcher (329 passing)
- [x] Tag `phase-4-done`, push

### Phase 4.5: Readability refactor (no behaviour change)
Rules: move code first and improve it in a separate commit; old import paths keep working until the last step; `git mv` for renames; tests + bench dry run + diff review after every step.
- [x] R1 One tool registry `ai/tools.py` (schema, label, voice, tooltip, destructive / changes-screen / counts-as-step) used by agent, runner and Safe Mode
- [x] R2 Split `ai/agent.py` into `prompts.py`, `llm.py`, `history.py`, `loop.py`
- [x] R3 Split `executor/agent_runner.py` into `runner.py`, `dispatch.py`, `tooltip.py`
- [x] R4 `ui/` folder for overlay, cursor, panels, dialogs (capture + app state stay in `core/`)
- [x] R5 Layer test (allowed imports) + 3-line header on every module
- [x] R6 `docs/MAP.md`, rewrite `CLAUDE.md` + `ARCHITECTURE.md`; remove the temporary re-export files
- [x] Tag `refactor-done`, push

### Phase 5: macOS
- [x] 5.1 `wisp_platform/mac.py` (NSScreen, CGEventGetLocation, NSWorkspace, Retina scale, permission check, accessory app, overlay level)
- [x] 5.2 `requirements-mac.txt` + platform markers in `requirements.txt` / `environment.yml`
- [x] 5.3 Cmd+Shift+Space hotkey, Cmd copy/paste, macOS prompt line, darwin agent-desktop binary
- [x] 5.4 Tests with mocked pyobjc (479 passing on Windows)
- [x] 5.5 `docs/MAC_TESTING.md`, read-only `bench/mac_probe.py`, Mac bench tasks (textedit, finder; nightshift opt-in)
- [x] Tag `phase-5-done`, push · [ ] user verified on a Mac

### Phase 6: Cleanup
- [ ] 6.1 Remove `tools/uia.py` (if Phase 3 shipped); update CLAUDE.md, ARCHITECTURE.md, README.md

### Phase 7: Live timing (one session, user OK first)
- [ ] 7.1 Time `main`, `backup/pre-upgrade`, `phase-1/3/4-done`, branch head: 3 tasks × 2 runs (git worktrees)
- [ ] 7.2 Fill in the results table; fix any regression
- [ ] 7.3 Visual check with the user watching

---

## 5. Results (filled in during Phase 7)

| Build | Notepad (s / calls / ok) | Night light (s / calls / ok) | Explorer (s / calls / ok) |
|---|---|---|---|
| `main` (original) | | | |
| `backup/pre-upgrade` (latency prompt) | | | |
| `phase-1-done` | | | |
| `phase-3-done` | | | |
| `phase-4-done` | | | |
| head | | | |

## 6. Decisions log
- 2026-12-19: Settings benchmark task = turn on Night light (reset off automatically).
- 2026-12-19: Push the branch + tag after each phase; live timing batched into Phase 7; user has a Mac for Phase 5.
- 2026-12-19: Tests found `_dispatch("click", {})` raises KeyError instead of returning an error; fix in Phase 3.
- 2026-12-19: Phase 7 worktrees go in `.worktrees/` (git-ignored) so they inherit the repo `.env` without copying the key.
- 2026-12-19: Phase 1 read-only check (Brave window): get_ui_controls 1406 → 206 ms (6.8×), find_element 1975 → 416 ms (4.7×). Off-screen elements are now skipped. Unlabeled edit fields show "(text field)" instead of placeholder text (UIA Name only), accepted since this becomes the fallback in Phase 3.
- 2026-12-19: Phase 2 probe (read-only, 100% scale). agent-desktop 1.4.1 FFI snapshot has refs but NO bounds; the MCP server gives refs + bounds matching UIA to 0 px. Snapshot time (median): MCP Notepad 444 ms / Settings 722 / Explorer 955 / VS Code ~3.1 s; Phase 1 fast UIA on the same windows 106 / 88 / 252 ms. Some elements report 0x0 bounds; filter them out. MCP `mcp` has no --read-only flag; headed mode is a server start flag.
- 2026-12-19: Phase 2 coverage check (user asked: accuracy over speed). agent-desktop exposes every element Phase 1 shows plus targets Phase 1 misses: Notepad text editor (Document type not in WANTED), Explorer address bar (beyond the 80 cap), Settings brightness; Night light is a distinct `switch` role. Positions identical. DECISION: GO. agent-desktop (MCP) is the primary reader on Windows and macOS; Phase 1 UIA is the Windows fallback. Accepting ~0.4-0.7 s extra per step for accuracy.
- 2026-12-19: Privacy: agent-desktop stores a refmap per snapshot INCLUDING text-field values under ~/.agent-desktop and never prunes it. Probe leftovers (5.6 MB, no API key found) were deleted. Wisp now sets AGENT_DESKTOP_HOME to a temp dir (A11Y_STATE_DIR) and wipes it on client start and close (verified live). Password/protected field values are never sent to the model.
- 2026-12-19: Research: open-source farzaa/clicky (MIT) is fully sequential (transcript, then screenshot, then full Claude reply, then point, then full TTS). Its speed comes from short answers (max_tokens 1024), fast STT/TTS, one warm connection and small JPEGs. Pointing is `[POINT:x,y:label]` pixel guesses with no verification. To copy: connection warm-up, image labels with size and cursor screen, text-only history capped at 10, `[POINT:eN]` tag for guide mode, hotkey cancels in-flight work, distance-scaled arc cursor flight (0.6-1.4 s). HeyClicky (closed) is NOT reverse engineered: its terms forbid it.
- 2026-12-19: Phase 3B check for Phase 7: after a click the next element list is read right away; if a page loads slowly (e.g. Settings) the list may be one step behind. Watch for this live; fix = short wait-for-change in `observe`.
- 2026-12-19: Phase 4: on Windows, Esc/F9 and Safe Mode keys keep the proven GetAsyncKeyState polling behind the `KeyWatcher` interface (Esc is the safety stop); the pynput watcher is for macOS only. Left for Phase 5: Cmd+C in selected-text capture, `wisp_platform` in build hidden imports, Helvetica Neue font fallback.
- 2026-12-19: User asked for a refactor so humans and agents can follow the code easily; added Phase 4.5 before Phase 5.
- 2026-12-19: Phase 4.5 done: 442 tests. ai/agent.py and executor/agent_runner.py removed; bench loads old tags through `import_first` (new path, then old) so Phase 7 still works.
- 2026-12-19: Phase 5 written on Windows, never run on a Mac. 12 assumptions listed in docs/MAC_TESTING.md (agent-desktop app names, screen origin, Retina scale, overlay level, hotkey permissions...). Night Shift bench task is opt-in: no public API, toggles a real setting.
- 2026-12-19: Platform package named `wisp_platform/` (not `platform/`, which shadows the stdlib).
- 2026-12-20: Live Calculator run failed (UWP frame host showed 3 elements; model typed its own wrong answer 7912; 502s cost 16 s; pynput hotkey went dead). Fixed in 4bb2f40: RegisterHotKey for Alt+Space, UWP child resolution plus thin-list re-read, immediate 5xx fallback, "do the work in the app" prompt rule. Live re-check: 1152 in 22 s.
- 2026-12-20: Phase 3D (robustness by failure class): smart open_app (switch to running window), open_url, image-bounds coordinate guard, editable-role guard, repetition detector, ask_user, elevated-window detection, `main.py --status/--stop`. UI polish of all cards (shared tokens, no glyph icons, adaptive widths). HeyClicky itself is still not reverse engineered: it is closed source, its terms forbid it, and the rea skill says to skip REA for source repositories, so we study open-source clicky instead. Clicky only points and never drives the UI, so it never hits these action failures.
