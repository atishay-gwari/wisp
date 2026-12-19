# UX & product polish — the signature experience

Wisp's differentiator is the glowing cursor that *shows* the user what the agent
is doing. That's the product. These changes make it feel fast, trustworthy, and
shippable — the difference between an impressive demo and something people keep
open all day.

## 1. Perceived speed: act now, animate concurrently

Real latency is the model call; the cursor animation should overlap it, not add
to it.

- **Acknowledge instantly.** `overlay.flash_hotkey()` already fires immediately on
  hotkey — good. Keep every user action sub-100 ms to first feedback.
- **Animate during the next model call, not before the action.** In
  `executor/agent_runner.py`, the cursor `move_to` + `time.sleep(0.35)` + burst
  happen around each action serially. Restructure so the glide to the *next*
  target starts while the next model request is in flight. The animation then
  costs ~0 perceived time because the user is waiting on the network anyway.
- **Stream status.** The HUD pill already shows step text via `on_status`. Make it
  specific ("Clicking Save…", "Reading the screen…") so waiting feels like
  progress, not a hang.

## 2. Onboarding and first-run

- First launch should detect a missing `OPENROUTER_API_KEY` (it already toasts)
  and offer a one-click way to paste a key into the AppData `.env`, rather than
  sending the user to edit files.
- A 15-second interactive tutorial on first run ("Press Ctrl+Shift+Space, type
  'open settings', watch") teaches the model better than any docs.
- Surface the controls (Esc cancel, F9 pause/resume, Safe Mode) in the input
  panel's placeholder or a subtle hint line.

## 3. Failure and stall messaging

- When the agent stalls (the `no_tool_streak` / loop-detection paths), the toast
  should be honest and useful: what it tried, why it stopped, and a suggested
  rephrase — not a generic "something went wrong."
- Distinguish *cancelled by user* from *failed* from *completed* in the toast and
  in `sessions.json`. Users trust a tool that knows the difference.
- On `max_steps`, offer a "keep going?" follow-up rather than silently stopping.

## 4. Safe Mode that's safe without nagging

`SAFE_MODE` currently confirms before every destructive action (off by default;
F9-pause is the default safety model). Make safety feel light:

- Default to the F9-pause model (already the case) and make Safe Mode *targeted*:
  confirm only genuinely irreversible actions (delete, send, purchase, overwrite),
  not every click classified as destructive.
- The confirm card already supports Space/S/Esc — keep it keyboard-fast and show
  exactly what will happen ("About to click 'Delete' — confirm?").
- Never auto-confirm; never execute trades/purchases/sends without explicit human
  confirmation regardless of mode.

## 5. Trust and transparency

- A lightweight history view of past sessions (`sessions.json` already exists) so
  users can see what the agent did. Trust compounds when actions are auditable.
- Consider an "explain what you're about to do" preview for multi-step tasks the
  first few times, then fade it as the user gains trust.

## 6. Distribution readiness

- **Code signing.** Listed in "What's Next." Unsigned exes trip SmartScreen and
  kill first-run conversion. Sign the PyInstaller output (`build/build.py`).
- **Settings UI.** Move the most-used `config.py` knobs (model, Safe Mode,
  animation speed, image quality, hotkey) into a small settings panel so users
  don't edit Python. Keep the file as the source of truth.
- **Auto-update** and crash reporting (opt-in) so you can improve the model/prompt
  centrally without asking users to reinstall.
- **Telemetry, opt-in and privacy-first.** Aggregate success rate and latency
  (never screenshots/content without explicit consent) so you can measure
  real-world SOTA, not just the bench.

## 7. Accessibility & breadth

- TTS exists (`core/tts.py`, off by default) — make it a real accessibility
  feature with a voice/speed setting.
- The planned domain modules (browser URL-aware prompting, chess) are good
  breadth bets; URL-aware prompting especially can boost accuracy on the most
  common surface (the browser) by giving the model page context.

## Principle

Every polish item should either reduce *perceived* latency, increase *trust*, or
remove a *first-run* drop-off. If it does none of those, it's probably not what
makes this state-of-the-art — spend the effort on the latency/accuracy core
instead.
