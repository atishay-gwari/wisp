# Wisp — Architecture

A Windows desktop tool that summons an AI agent via hotkey. It screenshots the
screen, reads the user's goal, and **autonomously drives the mouse and
keyboard** through an agentic tool-use loop — while an animated glowing cursor
shows the user what the agent is doing. Safe Mode pauses before every
destructive action for user confirmation.

---

## Stack

- **Python 3.11** (conda env: `assistant-cursor`)
- **AI**: `google/gemini-2.5-flash` via OpenRouter (OpenAI-compatible tool-use
  API), with a config-driven fallback model chain
- **UI**: `PySide6` (Qt) — fullscreen transparent click-through overlay for the
  glowing cursor/tooltip (antialiased QPainter) + frosted **acrylic** panels for
  the Spotlight input, top-center HUD pill, confirm card and toast (macOS-style
  black theme with Windows blur-behind)
- **Hotkey**: `pynput` global listener
- **Screen capture**: `mss` (downscaled JPEG for the AI; `CoordSpace` maps
  between image and screen pixel coordinates)
- **UI Automation**: `pywinauto` (element lookup) + `pyautogui` (input)
- **Windows APIs**: `pywin32` + `psutil` for active window detection
- **Config**: `.env` file loaded via `python-dotenv`

---

## Project Structure

```
assistant-cursor/
├── main.py                  # Entry point — FSM, hotkey → pipeline, follow-up loop
├── config.py                # All settings; loads .env on import
├── requirements.txt / environment.yml
├── .env                     # OPENROUTER_API_KEY (never commit)
│
├── core/
│   ├── capture.py           # mss capture → JPEG b64 + CoordSpace (image↔screen)
│   ├── input_dialog.py      # Spotlight-style centered input (tkinter)
│   ├── overlay.py           # Fullscreen transparent topmost window + toasts
│   ├── cursor.py            # Animated glowing circle (pulse, burst, ease-in-out)
│   ├── loading.py           # Top-center HUD pill spinner with step badge
│   ├── confirm_dialog.py    # Safe Mode confirm card (Space/S/Esc)
│   ├── tts.py               # Optional pyttsx3 readout
│   ├── app_state.py         # Thread-safe lifecycle FSM
│   ├── session_logger.py    # Append-only sessions.json
│   ├── session_memory.py    # Recent-session context prefix for the agent
│   └── logging_setup.py     # Console + rotating file logging
│
├── ai/
│   └── agent.py             # Agentic loop: tool schema, retry/fallback chain,
│                            #   history compression, coord-space conversion
│
├── context/
│   └── detector.py          # Active app/domain + selected text + browser URL
│
├── tools/
│   ├── screen.py            # screenshot tool
│   ├── uia.py               # find_element / get_ui_controls (+ fuzzy match,
│   │                        #   optional vision grounding verification)
│   └── actions.py           # click/type/press_keys/scroll/drag via pyautogui
│
├── executor/
│   └── agent_runner.py      # UI controller: cursor animation, tooltips,
│                            #   Safe Mode confirms, TTS, tool dispatch
└── build/build.py           # PyInstaller packaging
```

---

## Key Concepts

### Agentic loop
`ai/agent.py run_agent()` sends the screenshot + task to the model with a tool
schema (screenshot, find_element, get_ui_controls, click, type_text,
press_keys, scroll, hover, drag, done). Each tool call is dispatched through
`executor/agent_runner.py`, which animates the assistant cursor, shows a
tooltip, enforces Safe Mode, then executes via `tools/`. After each
screen-changing action a fresh screenshot is auto-appended. History is
compressed every 8 steps (keeping the latest screenshot); old screenshots are
pruned to the 2 most recent.

### Coordinate spaces — critical invariant
Screenshots sent to the AI are downscaled (≤1280px wide). **The model works
entirely in image coordinates**; `core/capture.py`'s module-level `coord_space`
converts to absolute screen pixels at the tool boundary (in `ai/agent.py`):
model args → `to_screen()` before dispatch, UIA results → `to_image()` before
being returned to the model. Never mix the two spaces.

### Threading model
- **Main thread** — tkinter overlay (all UI must run here)
- **Background thread** — `GlobalHotKeys` listener (always running)
- **Worker thread** — capture → input → agent loop (per activation)
- Cross-thread communication via `overlay.run_on_main(fn)`
- Esc cancellation via a `GetAsyncKeyState` poller thread

### Transparent overlay + acrylic panels
`overlay.py` is a frameless Qt `QWidget` with `WA_TranslucentBackground` and
`WindowTransparentForInput` (click-through), spanning the virtual desktop. It
paints a registry of **layers** (cursor, click burst, tooltip, hotkey flash)
via antialiased `QPainter` in absolute screen coords. Frosted **panels**
(input, HUD pill, confirm, toast) are separate top-level windows whose
backdrop is blurred via the undocumented `SetWindowCompositionAttribute`
acrylic API (`core/win_acrylic.py`), since blur-behind applies per-window.
Worker threads marshal onto the Qt thread through `overlay.run_on_main()`
(a queued signal).

---

## Running

```bash
conda activate assistant-cursor
python main.py
# Press Ctrl+Shift+Space over any app, type your goal, hit Enter
# Esc cancels · Safe Mode: Space confirm / S skip / Esc cancel
# After a task completes, a follow-up input appears ("Anything else?")
```

Logs: console + `logs/app.log` (rotating).

---

## Environment Variables (.env)

| Key | Description |
|---|---|
| `OPENROUTER_API_KEY` | Your OpenRouter API key from openrouter.ai/keys |

---

## What's Built
- [x] Phase 1: hotkey, capture, overlay, animated cursor, input dialog
- [x] Phase 2: agentic tool-use loop, Safe Mode, TTS, session memory,
      grounding verification, model fallback chain, PyInstaller build
- [x] macOS-style UI refresh (Spotlight input, HUD pill, rounded tooltips/toasts)
- [x] CoordSpace image↔screen mapping (multi-monitor + downscale correct)
- [x] Selected-text + browser-URL context capture
- [x] Fuzzy element matching fallback
- [x] Mid-session follow-up tasks
- [x] Structured logging + config validation

## What's Next
- [ ] Chess domain module (OpenCV board detection + Stockfish)
- [ ] Browser domain module (URL-aware prompting)
- [ ] User preference learning from session history
- [ ] Code signing for the packaged installer
