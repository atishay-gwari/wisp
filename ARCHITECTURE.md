# Wisp — Architecture

(Formerly "Assistant Cursor".) Wisp is a desktop tool you summon with a hotkey. You type a goal; an LLM
(gemini-2.5-flash-lite via OpenRouter) then works in a tool-use loop. Each step it reads a compact **list of
on-screen elements** from the OS accessibility tree (via agent-desktop, with a Windows UIA fallback),
picks a tool such as `click_element("e12")`, and Wisp performs it — headless when possible, with the real
mouse otherwise — while a glowing overlay cursor shows the user what is happening. Safe Mode asks before
every destructive action; Esc always cancels. For short map-style navigation see `docs/MAP.md`.

## Packages and who may import whom

```
                 main.py            hotkey, FSM, capture → input → run → follow-up
                    │
                    ▼
               executor/            runner (per-step UX), dispatch, observer
              ╱    │     ╲
             ▼     ▼      ▼
           ai/    ui/    a11y/ ──► tools/        tools/ = pyautogui input, screenshot, UIA
   (loop, llm,   (Qt)    (tree,                  
   prompts,        │      act,
   history,        │     provider)
   coords)         │        │
        ╲          ▼        ▼
         ╲──►  core/  context/   (capture, app state, memory, TTS · active window)
                    │
                    ▼
            wisp_platform/        the only OS-specific code (windows.py; mac.py in Phase 5)
                    │
                    ▼
                 config.py

   ai/tools.py: the shared tool table, stdlib only — any layer may import it.
```

Rules (enforced by `tests/test_layers.py`): lower layers (`core/`, `context/`, `tools/`, `a11y/`) never
import `ui/`, `executor/`, `ai.loop` or `main`; `ui/` imports no `executor/`, `a11y/`, `tools/` or `ai/`
(except `ai.tools`); `ai/` reaches the UI only through callbacks; `executor/` never imports `main`;
`wisp_platform/` imports only `config`; Windows-only APIs stay in `wisp_platform/windows.py`,
`wisp_platform/win_acrylic.py` and `tools/uia.py`.

## One step, end to end

1. **Hotkey.** `main.py` `on_hotkey()` flashes the overlay and moves the `AppFSM` (`core/app_state.py`) IDLE → ACTIVATED. A second press while busy is ignored with a toast. A worker thread starts `_pipeline()`.
2. **Capture + context.** `core/capture.py` grabs the screen (mss), downsizes it to ≤1280 px wide JPEG and fills `coord_space` (image ↔ screen mapping). `context/detector.py` reads the active app, window title, selected text and browser URL.
3. **Input.** `ui/input_dialog.py` shows the Spotlight-style box; the goal comes back to the worker thread. Empty → cancelled.
4. **Runner starts.** `executor/runner.py` `AgentRunner.run()` makes an `Observer` (`executor/observer.py`), shows the cursor, and calls `ai.loop.run_agent(...)` with callbacks.
5. **Observe.** `Observer.observe()` asks the provider (`a11y/provider.py`: agent-desktop, else UIA) for a snapshot and renders it with `a11y/tree.py` as rows like `e1 button "Save"`. Password fields are dropped. A screenshot is attached only if the tree is thin or unavailable.
6. **Model call.** `ai/loop.py` sends prompt + element list to `ai/llm.py`, which retries and walks the fallback model chain. Old element lists and screenshots are pruned (`ai/history.py`); history is compressed every 8 steps.
7. **Tool call.** The model replies with e.g. `click_element(id="e12", reason="…")`. `ai/coords.py` converts any pixel arguments from image to screen coordinates; element ids need no conversion.
8. **Registry lookup.** `executor/runner.py` `_handle_tool()` looks the tool up in `ai/tools.py` (label, voice line, `destructive`, `animates`, `burst`, `keyboard`). For element tools it resolves the element's screen point from the current snapshot; an unknown id returns an error to the model.
9. **Pause / cancel.** If F9 paused the run it waits; if Esc was pressed it returns "Cancelled".
10. **Safe Mode.** If `config.SAFE_MODE` and the tool is `destructive`, `ui/confirm_dialog.py` asks: Space = confirm, S = skip (model gets `skipped`), Esc = cancel the whole task.
11. **Cursor animation.** Tools that `animate` glide the cursor to the target, show a tooltip (`ui/tooltip.py`), settle briefly, and burst on clicks. Keyboard tools only show a tooltip. Voice readout (`core/tts.py`) is optional.
12. **Dispatch.** `executor/dispatch.py` routes the call. Element tools go to `Observer.perform()` → `a11y/act.py` `perform()`: **headless first** (UIA pattern through agent-desktop, no mouse). On `STALE_REF` it re-snapshots, finds the same role + name, and retries **once**. Only if the headless action provably was **not delivered** does it fall back to the real pointer (`tools/actions.py`). Pixel tools (`click`, `drag`, …) call `tools/actions.py` directly.
13. **Result.** The result dict is logged, step counters update, and it goes back to the model.
14. **Next observation.** If the tool changes the screen (flag in `ai/tools.py`), `observe()` runs again; the old list is expired and the new one appended.
15. **Repeat** from step 6 until the model calls `done`, the user cancels, the model stalls (3 text-only replies), or 25 steps pass. `done` shows its summary in a tooltip.
16. **Follow-up.** `main.py` shows "Anything else?"; a new goal re-runs from step 2's capture. When finished the FSM returns to IDLE and `core/session_logger.py` records the session.

## Robustness

Wisp is built to survive classes of failure, not single cases. Each layer is cheap and pure where possible:

| Layer | Where | What it stops |
|---|---|---|
| Off-image coordinates | `ai/coords.py` `out_of_image_refusal`, called in `ai/loop.py` before the image→screen conversion | A pixel click outside the image the model sees (e.g. a 0-1000 grid) is refused with the image size; nothing is clicked |
| Editable-role guard | `executor/guards.py` `editable_refusal`, in `AgentRunner._run_tool` | `type_into` / `set_value` on a label, button, group… (no pointer fallback); the hint points to `type_text` |
| Target / overwrite / sensitive-file guards | `executor/guards.py` | Wrong element picked, silent overwrite, acting inside a secrets file |
| Repeated failure | `executor/progress.py`, wrapped around `_handle_tool` | The same tool+args failing `REPEAT_FAIL_LIMIT` times: the next identical call is refused with "try a different approach" |
| No progress | `executor/observer.py` `_track_progress` | `NO_PROGRESS_STREAK` acting turns in a row with an unchanged element list add a nudge to the next observation |
| Smart open / URLs | `open_app` switches to an existing window before launching (restore, then SetForegroundWindow, AttachThreadInput, Alt tap; verified); `open_url` hands http(s) to the default browser, so no second browser process or profile picker | Duplicate launches, profile pickers, address-bar clicking |
| `ask_user` | `AgentRunner._ask_user` (existing `InputDialog`) | Sign-in, CAPTCHA, which profile/account, ambiguous choices: the model asks instead of guessing. Headless (bench): `{"answer": null}` |
| Elevated windows | `executor/dispatch.py` `_elevation_error` + `plat.is_elevated` | Windows (UIPI) silently drops input to administrator windows: input tools return a clear error and the model reports it via `done` |
| Window-scoped snapshots | `executor/observer.py` `_scope`, `a11y/provider.py` `snapshot(window_id=…)`, `pick_candidate` | Two windows of one app (browser + profile picker) made `--app` AMBIGUOUS_TARGET and clicks fell back to the pointer. The foreground hwnd is passed as `w-<hwnd>`; a thin scoped read (UWP frame host) falls back to the unscoped read; an ambiguous app name picks the foreground candidate |
| Deep web reads | `config.A11Y_WEB_MAX_DEPTH/_OBSERVE_MS/_MAX_ROWS`, `a11y/tree.py` `_choose_web`, `plat.is_browser_process` | Chromium pages were cut off at agent-desktop's default 3 s observation deadline (`complete=false`, ~10 of 61 links) and depth 10. Browsers get depth 30 + `timeout_ms` 8000 (same ~3 s of work), and the row cap keeps page links/headings/fields over layout groups, plus 25 chrome rows (address bar, tabs) |
| Reason / target consistency | `executor/guards.py` `reason_mismatch` | The `reason` quotes a name ("Attention Is All You Need") that is not the chosen element ("Skip to main content"): refused, with a pointer to `find_elements` |
| Scroll | `tools/actions.py` + `plat.wheel_delta` (Windows: 120 units per notch), `executor/dispatch.py` `_scroll` | `scroll` by element id, x/y, or (neither) the middle of the active window; the list is re-read afterwards. Optional headless `desktop_scroll` via `config.A11Y_HEADLESS_SCROLL` |
| Graceful stop | `core/control.py` `graceful_stop`, `main.py` `_on_stop_request` | `--stop` sets the cancel flag, waits up to 5 s for the pipeline thread, closes the a11y provider (state dir wiped last, incl. `latest_snapshot_id` / `refstore.lock`), then ends the Qt loop |
| Operator control | `core/control.py`, `main.py` | `python main.py --status` shows the FSM state; `--stop` asks the running Wisp to exit through its normal cleanup (a11y state wipe), refusing while busy unless `--force`. Never kill a busy Wisp blindly |

Order for one call: loop (coordinates) → runner (repeat check → guards → Safe Mode → animation) → dispatch (elevation check → tool) → progress record. Guards return `{"ok": False, "error": "refused: …"}` so the model can adapt; refusals are not steps.

## Threads

| Thread | Runs | Rule |
|---|---|---|
| Main | Qt event loop: overlay, cursor, panels, dialogs | All Qt access here; others call `overlay.run_on_main(fn)` |
| Hotkey | `pynput` `GlobalHotKeys` (always on) | Only starts the pipeline |
| Worker | one per activation: capture → input → agent loop → tools | Blocks on dialogs through `run_on_main` |
| KeyWatcher | `wisp_platform` key poller for Esc / F9 (and Space / S / Enter in dialogs) | Esc sets `AgentRunner._cancelled_flag` |

A short-lived `a11y-init` thread warms the accessibility provider at startup.

## Two modes

- **Element mode** (`config.A11Y_BACKEND` = `"agent_desktop"` or `"uia"`): the model sees the element list and uses element tools (`click_element`, `type_into`, `set_value`, `toggle_element`, `select_option`, `find_elements`, `refresh_elements`). Screenshots only when the tree is thin or the model asks.
- **Legacy screenshot mode** (`A11Y_BACKEND = "off"`): the model sees a screenshot every call and uses pixel tools (`click`, `type_text`, `get_ui_controls`, …) in image coordinates. Also the automatic fallback if the provider can't start.

## Glossary

- **Image coordinates** — pixels in the downscaled JPEG the model sees.
- **Screen coordinates** — real desktop pixels used by the OS, mss and pyautogui.
- **CoordSpace** — `core/capture.py` object (`coord_space`) that converts between the two (`to_screen`, `to_image`).
- **Element id (`eN`)** — short per-snapshot name the model uses for an element, e.g. `e12`.
- **Ref** — agent-desktop's own handle for an element; maps to the `eN` in one snapshot.
- **Snapshot** — the elements (role, name, state, bounds, ref) read from the accessibility tree at one moment.
- **Provider** — source of snapshots and actions (`a11y/provider.py`): agent-desktop, else Windows UIA.
- **Observer** — `executor/observer.py`; holds the provider and the current snapshot.
- **Headless action** — performing an element action through accessibility patterns, without moving the mouse.
- **Pointer fallback** — doing the action with the real mouse/keyboard when headless was provably not delivered.
- **STALE_REF** — the UI changed so a ref no longer resolves; Wisp re-snapshots and retries once.
- **Safe Mode** — confirm card before every `destructive` tool.
- **Step** — one model call plus its tool calls; only tools that act on the UI count toward the step total.
