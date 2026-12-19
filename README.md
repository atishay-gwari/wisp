# Wisp

> Summon an AI agent with a hotkey. It sees your screen, takes your goal in
> plain English, and **drives your mouse and keyboard for you** — while a
> glowing guide cursor shows you exactly what it's doing.

Wisp is a Windows desktop assistant. Press a hotkey over any app, type what you
want done, and a glowing arrow glides across the screen performing the steps. A
top-center HUD shows progress; press **F9** any time to pause, take control, and
resume from the same place.

---

## Features

- **Agentic tool-use loop** — vision + Windows UI Automation, powered by
  Gemini via OpenRouter, with a config-driven model fallback chain.
- **Glowing guide cursor** — a bold animated pointer that glides to each target
  and shows a tooltip explaining the action (antialiased PySide6 overlay).
- **Works at the OS level** — drives whatever app is focused (not tied to any
  one program).
- **Pause / resume (F9)** — take manual control mid-task, then hand it back.
- **Esc to cancel** anytime.
- **Session memory** — recent tasks inform future runs.
- **Frosted floating UI** — Spotlight-style input, top HUD pill, tooltips.

## Stack

Python 3.11 · PySide6 (Qt overlay) · OpenRouter (Gemini tool-use) · agent-desktop
(accessibility tree, UIA fallback) · mss (capture) · pyautogui (input) · pynput (hotkey).

## Setup

```bash
conda env create -f environment.yml      # or: pip install -r requirements.txt
conda activate assistant-cursor
npm i -g agent-desktop                    # accessibility backend (v1.4.1)
cp .env.example .env                      # then add your OpenRouter key
python main.py
```

Press **Ctrl+Shift+Space** over any app, type your goal, hit Enter.
`F9` pause/resume · `Esc` cancel.

macOS (untested): see [docs/MAC_TESTING.md](docs/MAC_TESTING.md).

## Configuration

All settings live in [`config.py`](config.py): hotkey, model + fallbacks,
Safe Mode, TTS, grounding verification, session memory.

Set your API key in `.env`:

```
OPENROUTER_API_KEY=sk-or-...
```

## Status

Working end-to-end on desktop apps (UI Automation + OS-level clicking).
Browser/web tasks are the next major workstream — they need a DOM-level driver
rather than screenshot clicking. See [ARCHITECTURE.md](ARCHITECTURE.md) and
[docs/MAP.md](docs/MAP.md) for details.

## Tests

```bash
python -m pytest        # offline; no network, no real input
```

## Caveats

- Windows only.
- Drives your real mouse/keyboard — keep `F9`/`Esc` handy.
- Best as a **co-pilot**: stay in the loop for long or sensitive tasks.
