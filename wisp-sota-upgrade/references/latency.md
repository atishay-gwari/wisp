# Latency — cut the model round-trips

Wall-clock time in Wisp is dominated by LLM round-trips. Each step = a network
call to OpenRouter + a ~150 KB image upload + a full vision inference pass,
typically 2–5 s. Reduce the *number* of those calls and you win. The changes
below are ordered by impact-to-effort.

## 1. Rewrite `SYSTEM_PROMPT` to click directly (biggest win)

**Problem.** The current STRATEGY in `ai/agent.py` mandates, for every action:
`get_ui_controls()` → `find_element()` → `click()` → `screenshot()` to verify.
That is ~4 sequential model calls to perform one click. The model is a *vision*
model — it can already see the Save button in the screenshot it was given.

**Change.** Reframe the strategy so vision-first clicking is the default and the
UIA tools are the fallback for ambiguity:

- Default path: look at the current screenshot, click the target's pixel coords
  directly.
- Use `get_ui_controls()` / `find_element()` only when the target is ambiguous,
  tiny, unlabeled, or off-screen, or when a direct click just failed.
- Do **not** instruct the model to screenshot-verify after every action; verify
  only when the outcome is uncertain or at the end before `done()`.

**Why it works.** It collapses the common case from ~4 calls to 1. Keep the
coordinate rules block (integers, pixel range, no fractions) — that's still
correct and prevents the 0.4-clicks-pixel-0 failure mode.

**Pitfall.** Direct clicking raises wrong-click rate slightly. That's exactly
why Step 0's baseline exists — measure success rate before/after. Pair this with
the grounding improvements in `accuracy.md` to claw back precision.

## 2. Make the auto-screenshot opt-in

**Problem.** In `run_agent()`, after any screen-changing action a fresh
screenshot is captured and appended to the conversation. Every appended image is
another ~150 KB the next inference pass must process. Combined with #1's chatty
loop, this is the core slowness.

**Change.** Gate the auto-screenshot behind a config flag and default it off:

```python
# config.py
AUTO_VERIFY_SCREENSHOT = False   # when False, model must call screenshot() itself
```

In `ai/agent.py`, only auto-append when the flag is on, or only every Nth action,
or only after actions the model marks as needing verification. Let the model call
`screenshot()` explicitly when it actually needs to re-orient.

**Why.** Halves the per-action payload and inference cost in the common case.
The model is good at deciding when it needs to look again — trust it, and measure.

## 3. Encourage multi-tool batching per turn

**Problem.** The loop in `run_agent()` already iterates `msg.tool_calls` as a
list, so multiple tool calls in one response already execute. But the prompt
never tells the model to do it, so it emits one tool per turn.

**Change.** Add to `SYSTEM_PROMPT`: "When you are confident about a sequence,
issue multiple tool calls in a single response — e.g. click the field, type the
text, press Enter — instead of one call per turn." Verify the executor handles a
batch cleanly (it does: `agent_runner._handle_tool` is called per tool in order).

**Why.** A login or search goes from ~6 turns to 1–2. This is free latency —
the plumbing already supports it.

**Pitfall.** Batched actions assume the screen doesn't change unexpectedly
mid-batch. Keep batches short (2–3 actions) and have the model re-screenshot if a
batched step returns `ok: false`.

## 4. Shrink the image

**Problem.** `core/capture.py` downscales to `_MAX_WIDTH = 1280` and saves JPEG
at `_JPEG_QUALITY = 85` (~150 KB). Vision token count and upload time both scale
with image size.

**Change.** Make these config-driven and lower the defaults:

```python
# config.py
MAX_IMAGE_WIDTH = 1024     # was 1280
JPEG_QUALITY    = 70       # was 85
```

Wire `capture.py` to read them. 1024 px at quality 70 is still legible to the
model for most desktop UIs and meaningfully cheaper per call.

**Why.** Smaller upload + fewer vision tokens = faster inference on *every* call,
compounding across a multi-step task.

**Pitfall.** Very small text (e.g. dense IDEs, spreadsheets) can become
unreadable. If success rate drops on text-heavy tasks, raise the width back or
make it adaptive (downscale less when the task involves reading).

## 5. Cut the OpenRouter hop and pick faster routes

**Problem.** OpenRouter adds a routing layer over the underlying Gemini API.

**Change.** Option A: call the Gemini API directly (drop a network hop). Option
B: keep OpenRouter but route obviously-simple steps to `gemini-2.5-flash-lite`
(already in `MODEL_FALLBACKS`) and reserve full `flash` for hard reasoning. A
simple heuristic: use lite for the first "what's on screen" pass and for typing
steps, flash when planning a multi-step action.

**Why.** Removes fixed per-call overhead; lite is materially faster than flash.

**Pitfall.** Direct Gemini changes the client setup (`_get_client()` uses the
OpenAI-compatible client pointed at OpenRouter). Keep the OpenRouter path behind
a flag so you can fall back.

## 6. Prompt/context caching

**Problem.** The ~2 KB system prompt and accumulating history are resent every
call.

**Change.** If you move to the Gemini API directly, use its context caching for
the system prompt and stable prefix. On OpenRouter, check current support.

**Why.** Marginal next to image cost, but free once set up.

## 7. Trim the fixed UX delays

These are local (not network) but add up across a task. In
`executor/agent_runner.py` and `config.py`:

- `done()` sleeps **2.5 s** before returning — drop to ~1 s.
- Each click adds `time.sleep(0.35)` + a `ANIMATION_DURATION_MS = 450` cursor
  move + burst. Halve `ANIMATION_DURATION_MS` to ~200.
- `type_text` does two `PASTE_DELAY` (0.1 s) sleeps around the clipboard paste —
  fine, but tunable on fast machines.
- The cursor `move_to` waits up to 2.0 s for the animation `done_ev`.

**Why.** Roughly ~1 s of pure animation per action; across 10 actions that's
~10 s. See `ux-polish.md` for doing the animation *concurrently* with the next
model call so it costs ~0 perceived time.

## Expected outcome

A typical task today is ~5–6 model calls. Steps 1–3 alone can bring it to 1–2 —
a 3–4× reduction — and most of it is a prompt rewrite plus one flag, which is low
risk and easy to revert. Always confirm success rate held via the harness.
