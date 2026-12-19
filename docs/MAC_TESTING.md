# Testing Wisp on macOS

The macOS adapter (`wisp_platform/mac.py`) was written on Windows and has **never run on a Mac**. This page
walks you through checking it, cheapest and safest step first. Steps 1–2 are read-only; step 3 moves your mouse.

## 0. Setup

Prereqs: Xcode Command Line Tools (`xcode-select --install`), git, conda (Miniforge is fine), Node ≥ 18.

```bash
git clone https://github.com/atishay-gwari/wisp.git agenticCursor && cd agenticCursor
git switch wisp-speed-xplat
conda env create -f environment.yml        # or: conda create -n assistant-cursor python=3.11 && pip install -r requirements-mac.txt
conda activate assistant-cursor
npm i -g agent-desktop@1.4.1               # accessibility backend
cp .env.example .env                       # then put your OpenRouter key in .env yourself
```

Check `agent-desktop` landed: `ls "$(npm root -g)/agent-desktop/bin"` should list `agent-desktop-darwin-arm64` (or `-x64`).

### Permissions (do this before step 2)

macOS grants permissions to the **app that launches Python** — your terminal (Terminal, iTerm, VS Code…), not to Python itself.
In **System Settings → Privacy & Security** add that app to:

| Pane | Why |
|---|---|
| **Accessibility** | read the UI tree (agent-desktop), `pyautogui` clicks and typing |
| **Screen & System Audio Recording** (older macOS: *Screen Recording*) | screenshots, window titles |
| **Input Monitoring** | `pynput` global hotkey and Esc/F9/Space/S keys |

agent-desktop's own helper binary may also trigger a prompt the first time — allow it. **Quit and reopen the terminal after granting**
(permissions are read at process start). Wisp shows a toast naming the missing pane if Accessibility or Screen Recording is absent.

## 1. Offline tests (safe)

```bash
python -m pytest
```

Expect everything to pass. Tests that are **skipped on macOS** because they need Windows (pywin32 / Win32 key polling):

- `tests/test_uia.py` (whole module; `tools/uia.py` imports `win32gui`)
- `tests/test_a11y_provider.py`: `test_uia_provider_uses_collect_with_extra_types`, `test_uia_provider_own_window_switches_to_hint`
- `tests/test_platform.py`: `test_selected_module_conforms`, `test_windows_keywatcher_edges`, `test_windows_keywatcher_multi_key_order_and_bad_callback`

Any *other* failure or skip is a finding: send the output.

## 2. Read-only probe (safe — never sends input)

```bash
python -m bench.mac_probe --json probe_default.json            # switch to any app within 5 s; it probes the frontmost one
open -a TextEdit
python -m bench.mac_probe --app TextEdit --json probe_textedit.json
```

Each line is `PASS`, `FAIL`, `INFO` (just data) or `SKIP` (needs a permission you haven't granted — the line names the pane). The script always exits 0.

| Line | PASS means | FAIL means |
|---|---|---|
| pyobjc imports | `requirements-mac.txt` installed | install it |
| permission accessibility / screen_recording | granted to your terminal | grant it, restart the terminal |
| mss monitor 1 size == `primary_size()` | points are consistent between Cocoa and mss | screen-origin math in `mac.py` is wrong |
| `pyautogui.size()` == `primary_size()` | pyautogui and Wisp share top-left points | clicks would land in the wrong place |
| capture raw width == width × backingScaleFactor | Retina assumption holds (capture is in pixels, everything else in points) | `CoordSpace` scaling is wrong — **send the JSON** |
| `coord_space.scale` and round trip | image px → points mapping is exact | cursor will land offset |
| `cursor_pos()` vs `pyautogui.position()` | within 1 pt | cursor overlay misaligned |
| agent-desktop executable found | npm path resolved | see Troubleshooting |
| `snapshot(app=…)` returned elements | agent-desktop accepts the localized app name | name is wrong/permission missing |
| element centres inside `virtual_screen` (≥ 95 %) | element bounds are screen points | bounds are in another space |

Send back: **both JSON files** (they contain screen sizes, process names and window titles — skim them first).

## 3. First live run (moves your mouse!)

```bash
python main.py
```

Open TextEdit with an empty document, press **Cmd+Shift+Space**, type `type hello`, Enter. Watch the glowing cursor glide to the text area and
`hello` appear. **Esc cancels, F9 pauses/resumes.** `config.SAFE_MODE` is `False` by default, so Wisp does **not** pause for confirmation;
set it to `True` in `config.py` to get the confirm card (Space confirm / S skip / Esc cancel). Keep a hand on Esc.

Look for: no Dock icon; input/HUD panels readable (no native blur on Mac, they paint their own fill); the cursor stays visible over a
full-screen app; the cursor lands on the right spot on an external monitor too. Logs: `logs/app.log`.

## 4. Timing bench (moves your mouse for several minutes)

```bash
python -m bench.run_bench --label mac --runs 2 --tasks textedit,finder
```

- `textedit`: refuses to run if TextEdit already has documents (pass `--force` to run anyway — only documents containing the run token are ever closed, never saved). Wisp quits TextEdit at the end only if it launched it.
- `finder`: opens Documents in Finder; only windows that were not open before are closed. Close any Finder window named *Documents* first.
- `nightshift` (**opt-in**, not in the default list): open System Settings → Displays → Night Shift… first; it reads/toggles the switch through agent-desktop and restores your original setting at the end. Fragile — run it last: `--tasks nightshift`.
- First run asks macOS for **Automation** permission (your terminal controlling TextEdit/Finder) — allow it.
- A 5 s countdown precedes the run; hands off. `--dry-run --tasks textedit,finder,nightshift` rehearses everything with fakes.

Send back `bench/results.csv`.

## Assumptions to confirm

| # | Assumption | Confirmed by |
|---|---|---|
| 1 | agent-desktop `app` accepts localized names ("System Settings", "TextEdit") | step 2 `--app TextEdit` snapshot; bench `nightshift` |
| 2 | `NSScreen.screens()[0]` is primary; mss and pyautogui share top-left points | step 2 geometry PASS lines |
| 3 | Window titles are empty until Screen Recording is granted | step 2 "foreground title empty" INFO before/after granting |
| 4 | `winId()` → NSView → NSWindow works, so the overlay floats above full-screen apps | step 3: cursor visible over a full-screen app; no "could not reach NSWindow" in `logs/app.log` |
| 5 | `<cmd>+<shift>+<space>` via pynput works (needs Accessibility/Input Monitoring) | step 3 hotkey opens the input |
| 6 | No conflict with Spotlight (Cmd+Space) | step 3: Spotlight stays closed when pressing the hotkey |
| 7 | Permission toast names the correct panes | revoke a permission, start `main.py`, read the toast |
| 8 | Dock icon is hidden (accessory app) | step 3: no Python icon in the Dock |
| 9 | Own-process skipping ("Python") | step 3: Wisp's snapshots are of TextEdit, not itself (`logs/app.log`) |
| 10 | pyautogui accepts `"command"` | step 3 a task using a Cmd shortcut, e.g. "select all text" |
| 11 | Panels look right without native blur | step 3 visual check |
| 12 | Retina downscale maps image px → points | step 2 capture/round-trip lines; step 3 cursor lands on target |

## What to send back

1. `probe_default.json` and `probe_textedit.json`
2. `bench/results.csv`
3. `logs/app.log` (it can contain window titles and task text)
4. Screenshots of any misaligned cursor or ugly panel, plus which monitor it was on
5. The `python -m pytest` tail if anything failed

## Troubleshooting

- **Hotkey does nothing** — grant the terminal Input Monitoring *and* Accessibility, then fully quit and reopen the terminal.
- **Black screenshots / empty window titles** — Screen Recording is missing for the terminal.
- **agent-desktop not found** — run `npm root -g`; the binary is `<that path>/agent-desktop/bin/agent-desktop-darwin-<arm64|x64>`. Set `AGENT_DESKTOP_EXE = "<that path>"` in `config.py`.
- **Overlay hidden behind a full-screen app** — expected if assumption 4 fails; note which app and send `logs/app.log`.
- **Cursor offset, especially on an external monitor** — Retina scale mismatch; send the probe JSON (the `nsscreens`, `mss_monitors` and `coord_space` entries) and a screenshot.
- **osascript "not authorized" in the bench** — System Settings → Privacy & Security → Automation: allow your terminal to control TextEdit/Finder.
