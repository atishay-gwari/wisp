# executor/runner.py — AgentRunner: per-step cursor animation, Safe Mode confirms, voice, Esc and F9 handling.
# Used by: main.py and bench/run_bench.py.
# Rule: Esc is the safety stop and must always cancel the running task.

import logging
import threading
import time
from typing import Callable, Optional

import config
from wisp_platform import plat
from ui.overlay       import Overlay
from ui.cursor        import AssistantCursor
from ui.loading       import LoadingSpinner
from ui.confirm_dialog import ConfirmDialog, DESTRUCTIVE
import core.tts          as tts
from executor.observer  import Observer, ELEMENT_ACTIONS
from executor import dispatch as dispatch_mod
from ui import tooltip
from ai import tools as registry
from executor import guards
from executor.progress import ProgressTracker

_TOOL_LABELS = registry.labels()
_TTS_TEMPLATES = registry.voice_templates()


class AgentRunner:
    """
    Drives the agent loop with cursor animation, safe mode confirms, and TTS.
    """

    _poller_started = False
    _watcher        = None
    _poller_lock    = threading.Lock()
    _cancelled_flag = threading.Event()
    _paused         = threading.Event()   # F9 toggles; agent waits while set

    def __init__(
        self,
        overlay:  Overlay,
        cursor:   AssistantCursor,
        spinner:  LoadingSpinner,
        screen_w: int,
        screen_h: int,
        on_finish: Optional[Callable] = None,
    ):
        self._overlay    = overlay
        self._cursor     = cursor
        self._spinner    = spinner
        self._sw         = screen_w
        self._sh         = screen_h
        self._on_finish  = on_finish
        self._steps      = 0
        self._confirm    = ConfirmDialog(overlay)
        self._last_screenshot_b64: str = ""   # for grounding verification
        self._observer: Optional[Observer] = None
        self._task: str = ""
        self._progress = ProgressTracker()

    # ------------------------------------------------------------------
    # Public
    # ------------------------------------------------------------------

    def run(self, b64_img: str, query: str, context, log,
            prev_query: Optional[str] = None) -> int:
        """Run the agent loop.  Returns the number of UI action steps taken."""
        AgentRunner._cancelled_flag.clear()
        AgentRunner._paused.clear()
        AgentRunner._ensure_poller()

        self._steps = 0
        self._task = query
        self._progress = ProgressTracker()
        self._last_screenshot_b64 = b64_img
        self._observer = self._make_observer()

        # Show the guide cursor at screen center right away so the user
        # always has a visible on-screen guide, even for keyboard-only steps.
        self._cursor.show(self._sw / 2, self._sh / 2)

        from ai.loop import run_agent
        from core.session_memory import build_prefix
        memory = build_prefix(context.app_name, context.domain)
        if prev_query:
            note = f"This is a follow-up; the previous task just completed: {prev_query}"
            memory = f"{memory}\n{note}" if memory else note

        try:
            run_agent(
                b64_img, query, context,
                self._sw, self._sh,
                on_tool_call    = lambda n, a: self._handle_tool(n, a, log),
                on_status       = lambda t: self._spinner.update(t),
                is_cancelled    = lambda: AgentRunner._cancelled_flag.is_set(),
                memory_prefix   = memory,
                on_step         = self._spinner.set_step,
                observer        = self._observer,
                on_error        = lambda m: (log(f"[stall] {m}"),
                                             self._overlay.show_toast(m, color="#FF9F0A")),
            )
        finally:
            self._cleanup()

        return self._steps

    @staticmethod
    def _make_observer() -> Optional[Observer]:
        try:
            from a11y.provider import get_provider
            provider = get_provider()
        except Exception as e:      # noqa: BLE001 - bad config/backend -> legacy mode
            logging.getLogger("assistant-cursor").warning("a11y disabled: %s", e)
            return None
        return Observer(provider) if provider is not None else None

    # ------------------------------------------------------------------
    # Tool dispatch
    # ------------------------------------------------------------------

    def _handle_tool(self, name: str, args: dict, log) -> dict:
        """Run one tool call: refuse a third identical failure, otherwise run it and remember the outcome."""
        err = self._progress.check(name, args)
        if err:
            log(f"[refused] {err}")
            return {"ok": False, "error": err}
        result = self._run_tool(name, args, log)
        self._progress.record(name, args, result)
        return result

    def _ask_user(self, args: dict, log) -> dict:
        """Show the existing input box with the model's question; the typed text is the answer."""
        question = str(args.get("question") or "").strip() or "Wisp needs your input"
        if not isinstance(self._overlay, Overlay):      # bench / headless: nobody to ask
            return {"answer": None, "note": "no user available"}
        from ui.input_dialog import InputDialog
        self._spinner.hide()
        self._overlay.show_toast(question, color="#0A84FF", duration_ms=6000)
        tts.speak(question)
        answer = InputDialog(self._overlay, placeholder=question).ask()
        if answer:
            log(f"  → user answered ({len(answer)} chars)")
            return {"answer": answer}
        time.sleep(0.15)           # let the Esc watcher flag a cancel before deciding which it was
        if AgentRunner._cancelled_flag.is_set():
            return {"ok": False, "error": "Cancelled by user"}
        return {"answer": None, "note": "user dismissed"}

    def _run_tool(self, name: str, args: dict, log) -> dict:
        if name == "ask_user":
            log(f"[ask_user] {args.get('question', '')}")
            return self._ask_user(args, log)
        if name == "press_keys":
            err = guards.closing_refusal(str(args.get("keys", "")), self._task)
            if err:
                log(f"[refused] {err}")
                logging.getLogger("assistant-cursor").warning(err)
                return {"ok": False, "error": err}

        if name == "type_text" and self._observer is not None:
            err = guards.sensitive_refusal(getattr(self._observer, "snapshot", None), self._task)
            if err:
                log(f"[refused] {err}")
                logging.getLogger("assistant-cursor").warning(err)
                return {"ok": False, "error": err}

        x, y = self._sw / 2, self._sh / 2
        tool = registry.get(name)

        if tool and tool.coords:
            x, y = float(args.get(tool.coords[0], x)), float(args.get(tool.coords[1], y))

        if name == "scroll" and args.get("id") and "x" not in args and self._observer is not None:
            pt = self._observer.target_point(args.get("id", ""))
            if pt is not None:
                x, y = float(pt[0]), float(pt[1])

        label  = _TOOL_LABELS.get(name, name)
        detail = self._tool_detail(name, args)
        is_element = name in ELEMENT_ACTIONS
        if is_element and self._observer is not None:
            el_label = self._observer.label(args.get("id", ""))
            if el_label:
                reason = args.get("reason")
                detail = f"{el_label} — {reason}" if reason else el_label
        log(f"[{name}] {detail}")

        # ---- Pause/resume: block here if the user pressed F9 ----
        self._wait_if_paused(log)
        if AgentRunner._cancelled_flag.is_set():
            return {"ok": False, "error": "Cancelled by user"}

        # ---- Element tools: resolve the target (SCREEN pixels) before anything is shown ----
        if is_element:
            pt = self._observer.target_point(args.get("id", "")) if self._observer else None
            if pt is None:
                return {"ok": False, "error": f"unknown element {args.get('id')!r} — "
                        "use the ids from the latest element list"}
            x, y = float(pt[0]), float(pt[1])
            target = str(args.get("target") or "").strip()
            if not target:
                err = ("missing required argument: target - the element's visible name as "
                       "listed (e.g. \"Night light\")")
            else:
                err = (guards.sensitive_refusal(getattr(self._observer, "snapshot", None), self._task)
                       or guards.target_mismatch(self._observer.element(args.get("id", "")), target)
                       or guards.reason_mismatch(self._observer.element(args.get("id", "")),
                                                 args.get("reason"), target)
                       or guards.editable_refusal(self._observer.element(args.get("id", "")),
                                                  ELEMENT_ACTIONS.get(name))
                       or guards.overwrite_refusal(self._observer.element(args.get("id", "")),
                                                   ELEMENT_ACTIONS.get(name), self._task))
            if err:                  # refusal: no animation, not a step
                log(f"[refused] {err}")
                logging.getLogger("assistant-cursor").warning(err)
                return {"ok": False, "error": err}

        # ---- Safe Mode: pause before destructive actions ----
        if config.SAFE_MODE and name in DESTRUCTIVE:
            tts.speak(f"About to {detail}. Press space to confirm.")
            result_choice = self._confirm.ask(x, y, label, detail)
            if result_choice == "cancel":
                AgentRunner._cancelled_flag.set()
                return {"ok": False, "error": "Cancelled by user"}
            if result_choice == "skip":
                log(f"  → skipped by user")
                return {"ok": True, "skipped": True}

        # ---- TTS readout ----
        tmpl = _TTS_TEMPLATES.get(name)
        if tmpl:
            tts.speak(tmpl(args))

        # ---- Cursor animation + tooltip ----
        if tool and tool.animates:
            self._spinner.hide()
            done_ev = threading.Event()
            if not self._cursor._visible:
                self._cursor.show(x, y); done_ev.set()
            else:
                self._cursor.move_to(x, y, on_done=done_ev.set)
            done_ev.wait(timeout=2.0)
            self._show_tooltip(x, y, label, detail)
            time.sleep(getattr(config, "CLICK_SETTLE_SEC", 0.35))
            if tool.burst:
                self._cursor.burst()

        elif name == "done":
            self._spinner.hide()
            self._show_tooltip(x, y, label, args.get("summary", ""))
            tts.speak(f"Task complete. {args.get('summary','')}")
            time.sleep(getattr(config, "DONE_DWELL_SEC", 2.5))
            return {"ok": True}

        elif tool and tool.keyboard:
            # Keyboard actions have no coordinate — keep the guide cursor
            # where it is and show a tooltip beside it explaining the step.
            self._spinner.hide()
            self._show_tooltip(self._cursor._x, self._cursor._y, label, detail)
            time.sleep(getattr(config, "KEY_SETTLE_SEC", 0.25))

        else:
            self._spinner.update(f"{label}  {detail}")
            self._hide_tooltip()

        # ---- Execute ----
        result = self._dispatch(name, args)
        log(f"  → {result}")

        # Cache latest screenshot for grounding use
        if name == "screenshot" and result.get("ok") and result.get("b64"):
            self._last_screenshot_b64 = result["b64"]

        if registry.counts_as_step(name):
            self._steps += 1

        return result

    def _dispatch(self, name: str, args: dict) -> dict:
        return dispatch_mod.dispatch(name, args, self._observer, self._last_screenshot_b64)

    # ------------------------------------------------------------------
    # Tooltip helpers
    # ------------------------------------------------------------------

    def _show_tooltip(self, x: float, y: float, label: str, detail: str):
        tooltip.show_tooltip(self._overlay, x, y, label, detail)

    def _hide_tooltip(self):
        tooltip.hide_tooltip(self._overlay)

    # ------------------------------------------------------------------
    # Cancel poller — single daemon thread
    # ------------------------------------------------------------------

    @classmethod
    def _ensure_poller(cls):
        with cls._poller_lock:
            if cls._poller_started:
                return
            cls._poller_started = True
            cls._watcher = plat.KeyWatcher({"esc", "f9"}, cls._on_key, interval=0.05)
            cls._watcher.start()

    @classmethod
    def _on_key(cls, name: str):
        if name == "esc":
            cls._cancelled_flag.set()
            cls._paused.clear()          # un-pause so the loop can exit
        elif name == "f9":               # toggle pause/resume
            if cls._paused.is_set():
                cls._paused.clear()
            else:
                cls._paused.set()

    def _wait_if_paused(self, log):
        """Block here while the user has paused (F9). Returns on resume/cancel."""
        if not AgentRunner._paused.is_set():
            return
        log("[paused] user took control — F9 to resume")
        self._cursor.hide()
        self._hide_tooltip()
        self._overlay.show_toast(
            "Paused — you have control. F9 to resume · Esc to cancel",
            color="#0A84FF", duration_ms=2500)
        while AgentRunner._paused.is_set() and not AgentRunner._cancelled_flag.is_set():
            time.sleep(0.1)
        if not AgentRunner._cancelled_flag.is_set():
            self._overlay.show_toast("Resuming…", color="#0A84FF", duration_ms=1200)
            self._cursor.show(self._cursor._x, self._cursor._y)

    # ------------------------------------------------------------------
    # Cleanup
    # ------------------------------------------------------------------

    def _cleanup(self):
        tts.stop()
        self._cursor.hide()
        self._hide_tooltip()
        self._spinner.hide()
        if self._on_finish:
            self._on_finish()

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _tool_detail(name: str, args: dict) -> str:
        return registry.describe(name, args)
