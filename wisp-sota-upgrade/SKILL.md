---
name: wisp-sota-upgrade
description: >-
  Playbook for evolving Wisp (a.k.a. "Assistant Cursor" / the assistant-cursor
  Python codebase) — the Windows hotkey-summoned computer-use agent that
  screenshots the screen and drives the mouse/keyboard via an LLM tool-use loop —
  into a state-of-the-art product. Use this skill WHENEVER the user is working in
  the Wisp / assistant-cursor repo and wants to make it faster, cut latency,
  reduce model round-trips, improve click accuracy or reliability, recover from
  failures better, add an evaluation/benchmark harness to measure task success
  rate and speed, or polish the follow-along UX. Trigger even if the user only
  says "make this quicker", "it's too slow", "improve the agent", "why does it
  take so many steps", "measure how good it is", or names files like agent.py,
  agent_runner.py, capture.py, uia.py, or actions.py. This skill knows Wisp's
  exact architecture and tells you which files to change and why.
---

# Wisp → State-of-the-Art Upgrade Playbook

Wisp summons an AI agent with a hotkey, screenshots the active monitor, sends it
to a vision LLM (Gemini 2.5 Flash via OpenRouter) with a tool schema, and the
model drives the mouse/keyboard through an agentic loop while a glowing cursor
shows the user each action. Your job with this skill is to push it toward
state-of-the-art on four axes — **speed, accuracy, measurability, and polish** —
without breaking the two invariants that hold the whole thing together
(coordinate spaces and the threading model).

## The one mental model that matters

Almost all wall-clock time is **LLM round-trips**, not Python. Each step is a
network call to OpenRouter carrying a ~150 KB screenshot plus a full inference
pass. So the single most important SOTA lever is: **do more real work per model
call, and make fewer calls.** Everything in the latency section flows from this.
"State-of-the-art" is not vibes — pair every change with a measurement (see the
evaluation section), because speedups and accuracy often trade against each
other and you need to see the curve.

## Repo map (so you change the right file)

- `ai/agent.py` — the agentic loop: `SYSTEM_PROMPT`, `TOOLS` schema,
  `run_agent()`, history compression, coord-space conversion, retry/fallback.
  **This is where most latency and accuracy wins live.**
- `executor/agent_runner.py` — UI controller: cursor animation, tooltips, Safe
  Mode, TTS, fixed `time.sleep()` delays, the F9/Esc poller. **UX + perceived
  speed live here.**
- `core/capture.py` — `mss` capture, downscale to `_MAX_WIDTH`, JPEG quality,
  and the `coord_space` (image↔screen mapping). **Image size lives here.**
- `tools/uia.py` — `find_element` / `get_ui_controls` via pywinauto (slow UIA
  tree walks), fuzzy match, grounding verify.
- `tools/actions.py` — pyautogui click/type/scroll/drag; `PASTE_DELAY`.
- `config.py` — `AI_MODEL`, `MODEL_FALLBACKS`, `SAFE_MODE`, `GROUNDING_VERIFY`,
  animation timings, all tunables.
- `main.py` — FSM, hotkey → pipeline, follow-up loop.

## Two invariants you must never break

1. **Coordinate spaces.** The model reasons in *image* pixels (downscaled
   screenshot). Conversion to absolute *screen* pixels happens only at the tool
   boundary in `ai/agent.py` (`_args_to_screen` on the way in, `_result_to_image`
   on the way out, via `core/capture.py`'s `coord_space`). If you add a tool that
   takes or returns coordinates, route it through the same conversion. A mix-up
   makes every click land in the wrong place and is hard to debug.
2. **Threading.** Qt/overlay work runs on the main thread; the agent loop runs on
   a worker thread; cross-thread UI goes through `overlay.run_on_main()`. Never
   touch Qt objects directly from the worker thread.

## How to use this playbook

Work in the order below — it front-loads the cheapest, highest-impact changes
and makes everything else measurable. For each workstream, read the matching
reference file before editing; it has the concrete diffs, rationale, and
pitfalls.

### Step 0 — Establish a baseline (do this first, always)

You cannot claim "state-of-the-art" without a number. Before touching anything,
stand up the measurement harness so every later change has a before/after.

→ Read `references/evaluation.md`. Use `scripts/wisp_bench.py` as the starting
point. Capture, for a fixed set of ~10–15 tasks: **task success rate**, **model
calls per task**, **wall-clock seconds per task**, and **wrong-click rate**.

### Step 1 — Latency (usually the user's top complaint)

The prompt currently forces a serial `get_ui_controls → find_element → click →
screenshot-verify` dance — ~4 model calls to do one click. The biggest wins are
a prompt rewrite (click directly from the screenshot the model already has),
making the post-action verify screenshot opt-in instead of automatic, and
encouraging multi-tool batching per turn. Then trim image size and the fixed
animation sleeps.

→ Read `references/latency.md` for the exact changes to `ai/agent.py`,
`core/capture.py`, `executor/agent_runner.py`, and `config.py`, ranked by impact.

### Step 2 — Accuracy & reliability

Speed is worthless if clicks miss or the agent stalls. Strengthen vision
grounding, smarter element resolution, structured error-recovery, loop-detection
(repeated identical actions), and a trustworthy `done()` verification so the
agent doesn't declare victory prematurely.

→ Read `references/accuracy.md`.

### Step 3 — Evaluation harness (make SOTA provable)

Turn Step 0's baseline into a repeatable harness: a task suite, a runner that
records traces, success assertions, and a regression report so you know whether
a change helped or hurt. This is what separates a demo from a product.

→ Read `references/evaluation.md` and extend `scripts/wisp_bench.py`.

### Step 4 — UX & product polish

The glowing-cursor follow-along is the product's signature. Make perceived speed
high (act immediately, animate concurrently), tighten onboarding and failure
messaging, make Safe Mode feel safe without being naggy, and prep for
distribution (code signing, settings UI).

→ Read `references/ux-polish.md`.

## Guardrails while editing

- **Measure before and after every change.** If a change can't be measured,
  scope it so it can.
- **Keep changes reversible via `config.py`.** Prefer a flag (e.g.
  `AUTO_VERIFY_SCREENSHOT`, `MAX_IMAGE_WIDTH`) over hard-coded behavior so the
  user can A/B and so accuracy regressions are one toggle away from rollback.
- **Don't regress accuracy for speed silently.** A 3× speedup that drops success
  rate from 85% → 60% is usually a bad trade. Show both numbers.
- **Respect the existing safety affordances** (Safe Mode, F9 pause, Esc cancel).
  They are product features, not obstacles — speed them up, don't remove them.

## Reference files

- `references/latency.md` — cut model round-trips, prompt rewrite, image sizing,
  animation timing. Start here for "it's too slow".
- `references/accuracy.md` — grounding, element resolution, error recovery,
  loop/stall detection, honest `done()`.
- `references/evaluation.md` — task suite, metrics, the harness, regression
  reporting.
- `references/ux-polish.md` — perceived speed, onboarding, messaging, packaging.
- `scripts/wisp_bench.py` — starter offline benchmark harness; extend it.
