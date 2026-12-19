# Accuracy & reliability — clicks that land, recovery that works

Speed is worthless if the agent clicks the wrong thing or declares success
without doing the task. These changes make Wisp *trustworthy*, which is the
other half of state-of-the-art. Many of them are the natural counterweight to
the latency changes in `latency.md` — direct clicking is faster but needs better
grounding to stay precise.

## 1. Strengthen vision grounding

**Context.** `tools/uia.py::_verify_at()` already crops a 120×120 region around a
candidate coordinate and asks `gemini-2.5-flash-lite` "does this look like
<label>?" It's gated behind `config.GROUNDING_VERIFY` (off by default because it
adds a call).

**Changes.**
- When you adopt direct-clicking (latency #1), grounding matters more. Instead of
  a per-`find_element` verify (slow), do a *single* cheap check only on
  high-stakes/destructive clicks, or when a click's follow-up screenshot shows no
  change.
- Improve the crop prompt: ask the model to return the corrected pixel offset if
  the element is near but not centered, not just YES/NO. That turns verification
  into correction and recovers near-misses without another full round-trip.
- Consider an OCR pass (e.g. RapidOCR/Tesseract, local, no API call) to resolve
  text-labeled targets to coordinates without an LLM call at all — fast and
  precise for buttons/menus with visible text.

## 2. Smarter element resolution

`get_ui_controls()` walks the entire UIA tree via `win.descendants()` and caps at
80 controls; `find_element()` does substring + difflib fuzzy fallback.

**Changes.**
- **Rank, don't just match.** When multiple controls match, prefer the one
  nearest the model's intended region, visible, and enabled. Return the top few
  with coordinates so the model can disambiguate in one shot.
- **Scope the tree walk.** UIA descendants on browsers/Electron/Office can take
  seconds. Limit depth, or query by control type/name via UIA conditions instead
  of walking everything, to make the fallback cheap enough to use freely.
- **Cache within a step.** `_invalidate_cache()` is called on every `find_element`
  / `get_ui_controls`. If several lookups happen against an unchanged screen,
  cache the descendant snapshot keyed by foreground hwnd + a screen hash.

## 3. Structured error recovery

Today a failed action returns `{ok: False, error: ...}` and the loop relies on the
model to react.

**Changes.**
- Make failures *actionable*: on a click that produced no screen change, return a
  hint like `{"ok": false, "reason": "no_visual_change", "suggest":
  "re-screenshot then retry with find_element"}`. The model recovers faster when
  the tool tells it what went wrong.
- Add a bounded retry-with-alternative inside the executor for the most common
  failure (click missed → try `find_element` on the same label → try keyboard
  shortcut), so trivial misses don't cost a full model turn.

## 4. Loop / stall detection

`run_agent()` already has `no_tool_streak` (stops after 3 text-only replies). Add
the action-level equivalent.

**Changes.**
- Track the last N executed actions; if the model repeats the same
  `(tool, coords)` 2–3 times with no screen change, break out and surface an
  honest "stuck" message rather than burning steps. This is the #1 way agents
  waste time and tokens.
- Keep `max_steps` (25) but make it config-driven; consider a wall-clock budget
  too so a pathological task can't run for minutes.

## 5. An honest `done()`

The prompt already forbids declaring done without verifying. Reinforce it.

**Changes.**
- Before accepting `done()`, optionally take one verification screenshot and ask
  the model (cheap, lite) "Given the task `<query>`, is this actually complete?"
  Only finalize on yes. This single guarded check is worth far more than
  verifying every intermediate step.
- Log the `done()` summary plus the final screenshot to `sessions.json` so
  failures are debuggable and feed the eval harness.

## 6. Robust typing

`tools/actions.py::type_text` pastes via clipboard (saving/restoring the user's
clipboard) and falls back to per-char typing. This is good. Watch for:
- Apps that intercept Ctrl+V (terminals, some IDEs) — detect via no-change and
  fall back to `pyautogui.write`.
- Unicode/IME edge cases — the clipboard path handles these better than
  `write()`, so keep clipboard as primary.

## Measuring accuracy

Every change here must be validated against the harness in `evaluation.md`. The
key metrics: **task success rate** and **wrong-click rate**. A grounding change
that adds 0.5 s per task but lifts success 70% → 88% is a great trade; show both
numbers so the speed/accuracy tradeoff is explicit.
