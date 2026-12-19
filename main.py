# main.py — entry point: hotkey listener, state machine and the capture -> input -> agent pipeline.
# Used by: entry point (python main.py).
# Rule: Qt runs on the main thread; each activation's pipeline runs on its own worker thread.

# Threading model:
#   Main thread   → Overlay (PySide6 / Qt event loop)
#   bg_thread     → HotkeyListener (always running)
#   worker_thread → one per activation: capture → input → agent loop
#
# State machine (AppFSM) replaces the bare threading.Lock() approach.
# Every phase of the pipeline is a named state; errors transition to
# ERROR → IDLE rather than leaving the app in an unknown lock state.

import atexit
import logging
import re
import signal
import sys
import threading
import traceback

for _stream in (sys.stdout, sys.stderr):      # arrows in logs must not crash a cp1252 console
    if hasattr(_stream, "reconfigure"):
        _stream.reconfigure(encoding="utf-8", errors="replace")

if __name__ == "__main__" and any(a in sys.argv for a in ("--status", "--stop")):
    from core import control as _control      # operator commands: no Qt, hotkey or overlay needed
    sys.exit(_control.cli(sys.argv[1:]))

# NOTE on DPI: PySide6/Qt6 makes the process per-monitor DPI aware
# (PER_MONITOR_AWARE_V2) automatically when QApplication is constructed in
# overlay.start(), which runs before any screen capture.  That keeps mss,
# screen metrics, pyautogui, and the overlay in one physical-pixel space.
# We deliberately do NOT call SetProcessDpiAwareness ourselves — doing so
# before Qt makes Qt's own call fail with "Access is denied".

from pynput import keyboard as kb

import config
from core.app_state      import AppFSM, AppState
from core import control
from core.capture        import capture_screen, coord_space
from ui.input_dialog   import InputDialog
from ui.overlay        import Overlay
from ui.cursor         import AssistantCursor
from ui.loading        import LoadingSpinner
from core.session_logger import log_session
from wisp_platform import plat
from context.detector    import detect as detect_context
from executor.runner import AgentRunner


# ---------------------------------------------------------------------------
# Globals
# ---------------------------------------------------------------------------

overlay: Overlay         = Overlay()
cursor:  AssistantCursor | None = None
spinner: LoadingSpinner  | None = None


def _on_fsm_change(old: AppState, new: AppState):
    control.write_status(new.name)         # `main.py --status` / `--stop` read this


fsm:     AppFSM          = AppFSM(on_change=_on_fsm_change)


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

from core.logging_setup import setup_logging
setup_logging()
_logger = logging.getLogger("assistant-cursor")


def _log(msg: str):
    _logger.info(msg)


# ---------------------------------------------------------------------------
# Hotkey handler
# ---------------------------------------------------------------------------

_worker = None        # the running activation's pipeline thread (graceful stop waits for it)
_followup = None      # the "Anything else?" InputDialog while it is waiting for the user


def on_hotkey():
    if cursor is None or spinner is None:
        return

    overlay.flash_hotkey()   # immediate visual ack — no blocking work yet

    if not fsm.transition(AppState.ACTIVATED):
        _log(f"Ignoring hotkey — state is {fsm.state.name}")
        followup = _followup
        if followup is not None:        # box is open but not focused: bring it back
            followup.focus()
            return
        overlay.show_toast(
            f"Already {fsm.state.name.lower()} — press Esc to cancel",
            color="#F9A825",
        )
        return

    global _worker
    _worker = threading.Thread(target=_pipeline, daemon=True, name="wisp-pipeline")
    _worker.start()


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def _pipeline():
    global _followup
    query    = None
    context  = None
    steps    = 0
    err      = False

    try:
        # ---- CAPTURE ----
        _log("Capturing screen…")
        _, b64_img, (iw, ih) = capture_screen()
        sw, sh = coord_space.screen_w, coord_space.screen_h
        _log(f"Screenshot captured ({iw}×{ih} image / {sw}×{sh} screen)")

        context = detect_context()
        _log(f"Context: {context.app_name!r}  domain={context.domain!r}")

        # ---- INPUT ----
        if not fsm.transition(AppState.INPUT):
            return
        dialog = InputDialog(overlay, placeholder=context.input_placeholder())
        query  = dialog.ask()

        if not query:
            _log("Cancelled at input")
            fsm.transition(AppState.CANCELLED)
            fsm.reset()
            return

        # ---- RUNNING ----
        if not fsm.transition(AppState.RUNNING):
            return

        runner = AgentRunner(
            overlay, cursor, spinner,
            sw, sh,
            on_finish=lambda: overlay.run_on_main(overlay.clear),
        )

        prev_query = None
        while query:
            _log(f"Query: {query!r}")
            spinner.show(sw / 2, sh / 2)
            spinner.update("Starting agent…")

            _log("Agent loop starting…")
            steps += runner.run(b64_img, query, context, log=_log,
                                prev_query=prev_query)
            _log(f"Agent loop finished ({steps} action steps so far).")

            if AgentRunner._cancelled_flag.is_set():
                break

            # ---- FOLLOW-UP ----
            _followup = InputDialog(overlay, placeholder="Anything else?  (Esc to finish)")
            try:
                follow = _followup.ask()
            finally:
                _followup = None
            if not follow:
                break
            prev_query = query
            query = follow
            _, b64_img, _ = capture_screen()   # fresh screen for next round

        fsm.transition(AppState.DONE)

    except Exception:
        traceback.print_exc()
        err = True
        spinner.hide()
        overlay.show_toast("Something went wrong — check the terminal for details")
        fsm.transition(AppState.ERROR)

    finally:
        fsm.reset()   # always land back in IDLE
        if query and context:
            log_session(
                query      = query,
                app_name   = context.app_name,
                domain     = context.domain,
                steps_taken= steps,
                cancelled  = (not err and AgentRunner._cancelled_flag.is_set()),
            )


# ---------------------------------------------------------------------------
# Hotkey listener
# ---------------------------------------------------------------------------

def start_hotkey_listener():
    plat.start_hotkey(config.HOTKEY, on_hotkey)


# ---------------------------------------------------------------------------
# Config validation
# ---------------------------------------------------------------------------

_HEX_RE = re.compile(r"^#[0-9A-Fa-f]{6}$")


def _validate_config():
    problems = []

    if not config.OPENROUTER_API_KEY:
        if getattr(sys, "frozen", False):
            problems.append(f"OPENROUTER_API_KEY is not set — add it to {config._ENV_PATH}")
        else:
            problems.append("OPENROUTER_API_KEY is not set — add it to a .env file "
                            "in the project root (OPENROUTER_API_KEY=sk-or-…)")

    try:
        kb.HotKey.parse(config.HOTKEY)
    except Exception as e:
        problems.append(f"HOTKEY {config.HOTKEY!r} is invalid: {e}")

    for name in ("CURSOR_COLOR", "CURSOR_BORDER_COLOR",
                 "TOOLTIP_BG", "TOOLTIP_FG", "TOOLTIP_ACCENT"):
        val = getattr(config, name, "")
        if not _HEX_RE.match(val):
            problems.append(f"{name} {val!r} is not a valid #RRGGBB colour")

    if not config.AI_MODEL:
        problems.append("AI_MODEL is empty")
    if any(not m for m in config.MODEL_FALLBACKS):
        problems.append("MODEL_FALLBACKS contains an empty model name")

    for p in problems:
        _logger.warning("Config: %s", p)
    return problems


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------

def main():
    print("Assistant Cursor — Phase 2   (python main.py --status | --stop [--force])")
    print(f"Hotkey       : {config.HOTKEY}")
    print(f"Model        : {config.AI_MODEL}")
    print(f"Safe Mode    : {'ON' if config.SAFE_MODE else 'off'}")
    print(f"TTS          : {'ON' if config.TTS_ENABLED else 'off'}")
    print(f"Grounding    : {'ON' if config.GROUNDING_VERIFY else 'off'}")
    print(f"Session mem  : {'ON' if config.SESSION_MEMORY_ENABLED else 'off'}")
    print()

    _validate_config()

    def _handle_sigint(sig, frame):
        print("\nShutting down…")
        overlay.stop()
        sys.exit(0)
    signal.signal(signal.SIGINT, _handle_sigint)

    start_hotkey_listener()
    control.write_status(fsm.state.name)
    control.start_stop_watcher(_on_stop_request)
    try:
        overlay.start()
    finally:
        _close_a11y()      # Qt loop ended (quit / Ctrl+C): wipe now, atexit is the backstop


_PERMISSION_PANES = {
    "accessibility": "Accessibility",
    "screen_recording": "Screen Recording",
}


def _missing_permission_message(perms: dict) -> str:
    """'' when everything is granted, else the exact System Settings pane(s) to open."""
    missing = [label for key, label in _PERMISSION_PANES.items() if not perms.get(key, True)]
    if not missing:
        return ""
    return ("Wisp needs permission: System Settings \u2192 Privacy & Security \u2192 "
            + " / ".join(missing) + " \u2192 enable it for this app (then restart Wisp)")


def _prepare_platform():
    """Runs on the Qt main thread once the overlay exists (no-op on Windows)."""
    prepare = getattr(plat, "prepare_app", None)
    if prepare:
        try:
            prepare(overlay.app, overlay.window)
        except Exception as e:      # noqa: BLE001 - cosmetic; never block startup
            _logger.warning("prepare_app failed: %s", e)


def _permission_problem() -> str:
    check = getattr(plat, "permissions", None)
    msg = _missing_permission_message(check()) if check else ""
    if msg:
        _logger.warning(msg)
    return msg


def _close_a11y():
    """Close the provider and wipe agent-desktop's snapshot dir. Idempotent."""
    try:
        from a11y.provider import reset_provider
        reset_provider()
    except Exception as e:      # noqa: BLE001
        _logger.warning("a11y close failed: %s", e)


atexit.register(_close_a11y)      # every exit path, including Ctrl+C and errors
atexit.register(control.clear_status)


def _on_stop_request(req: dict):
    """`main.py --stop`: quit the Qt loop so main() returns and the normal cleanup runs. A busy
    Wisp is only stopped when --force was given (the CLI refuses first; this re-checks)."""
    if fsm.is_busy() and not req.get("force"):
        _logger.info("stop request ignored: Wisp is %s", fsm.state.name)
        return
    _logger.info("stop request received (force=%s, state=%s)", bool(req.get("force")), fsm.state.name)
    # cancel -> wait for the pipeline thread -> close a11y (wipes state last) -> end the Qt loop
    control.graceful_stop(AgentRunner._cancelled_flag.set, _worker, _close_a11y, overlay.stop)


def _warm_a11y():
    try:
        from a11y.provider import get_provider
        provider = get_provider()
        if provider is None:
            return
        provider.warm()
    except Exception as e:      # noqa: BLE001 - never block or crash startup
        _logger.warning("a11y warm-up failed: %s", e)


if __name__ == "__main__":
    def _init():
        global cursor, spinner
        overlay.wait_ready()
        overlay.run_on_main(_prepare_platform)
        cursor  = AssistantCursor(overlay)
        spinner = LoadingSpinner(overlay)
        threading.Thread(target=_warm_a11y, daemon=True, name="a11y-init").start()

        perm_msg = _permission_problem()
        if perm_msg:
            overlay.show_toast(perm_msg, color="#F9A825", duration_ms=10000)
        elif not config.OPENROUTER_API_KEY:
            overlay.show_toast(
                "OPENROUTER_API_KEY not set — see terminal for details",
                color="#FF5555", duration_ms=6000,
            )
        else:
            overlay.show_toast(
                f"Assistant Cursor ready  ·  {config.HOTKEY}",
                color=config.CURSOR_COLOR, duration_ms=3000,
            )
        print("Overlay ready.")

    threading.Thread(target=_init, daemon=True).start()
    main()
