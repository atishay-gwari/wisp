# executor/agent_runner.py — UI controller for the agentic loop
#
# New in Phase 2:
#   • Safe Mode: pauses before every destructive action for user confirmation
#   • TTS: speaks each action aloud when TTS_ENABLED is True
#   • Grounding: passes latest screenshot to find_element for verification
#   • Step counter exposed via run() return value

import ctypes
import logging
import threading
import time
from typing import Callable, Optional

import config
from core.overlay       import Overlay
from core.cursor        import AssistantCursor
from core.loading       import LoadingSpinner
from core.confirm_dialog import ConfirmDialog, DESTRUCTIVE
import core.tts          as tts
from executor.observer  import Observer, ELEMENT_ACTIONS
import tools.screen      as t_screen
import tools.uia         as t_uia
import tools.actions     as t_actions

_VK_ESC = 0x1B
_VK_F9  = 0x78   # pause/resume toggle

_TOOL_LABELS = {
    "screenshot":      "📷  Checking screen…",
    "find_element":    "🔍  Finding element…",
    "get_ui_controls": "🗂  Reading UI controls…",
    "click":           "👆  Clicking…",
    "double_click":    "👆  Double-clicking…",
    "right_click":     "👆  Right-clicking…",
    "type_text":       "⌨  Typing…",
    "press_keys":      "⌨  Pressing keys…",
    "scroll":          "↕  Scrolling…",
    "hover":           "→  Moving to…",
    "drag":            "↔  Dragging…",
    "click_element":        "👆  Clicking…",
    "double_click_element": "👆  Double-clicking…",
    "right_click_element":  "👆  Right-clicking…",
    "toggle_element":       "🔘  Toggling…",
    "type_into":            "⌨  Typing…",
    "set_value":            "⌨  Setting value…",
    "select_option":        "☰  Selecting…",
    "find_elements":        "🔍  Finding elements…",
    "refresh_elements":     "🗂  Reading elements…",
    "done":            "✓  Done",
}

# Human-friendly TTS descriptions
_TTS_TEMPLATES = {
    "click":        lambda a: f"Clicking {a.get('reason', 'target')}",
    "double_click": lambda a: f"Double-clicking {a.get('reason', 'target')}",
    "right_click":  lambda a: f"Right-clicking {a.get('reason', 'target')}",
    "type_text":    lambda a: f"Typing: {a.get('text','')[:40]}",
    "press_keys":   lambda a: f"Pressing {a.get('keys','')}",
    "scroll":       lambda a: f"Scrolling {a.get('direction','down')}",
    "drag":         lambda a: f"Dragging element",
    "click_element":        lambda a: f"Clicking {a.get('reason', 'target')}",
    "double_click_element": lambda a: f"Double-clicking {a.get('reason', 'target')}",
    "right_click_element":  lambda a: f"Right-clicking {a.get('reason', 'target')}",
    "toggle_element":       lambda a: f"Toggling {a.get('reason', 'target')}",
    "type_into":            lambda a: f"Typing: {a.get('text','')[:40]}",
    "set_value":            lambda a: f"Setting value: {a.get('text','')[:40]}",
    "select_option":        lambda a: f"Selecting {a.get('text','')[:40]}",
    "done":         lambda a: f"Done. {a.get('summary','')}",
}


class AgentRunner:
    """
    Drives the agent loop with cursor animation, safe mode confirms, and TTS.
    """

    _poller_started = False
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
        self._last_screenshot_b64 = b64_img
        self._observer = self._make_observer()

        # Show the guide cursor at screen center right away so the user
        # always has a visible on-screen guide, even for keyboard-only steps.
        self._cursor.show(self._sw / 2, self._sh / 2)

        from ai.agent import run_agent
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
        x, y = self._sw / 2, self._sh / 2

        if name in ("click", "double_click", "right_click", "hover", "scroll"):
            x, y = float(args.get("x", x)), float(args.get("y", y))
        elif name == "drag":
            x, y = float(args.get("x1", x)), float(args.get("y1", y))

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
        if name in ("click", "double_click", "right_click", "hover", "scroll", "drag") \
                or is_element:
            self._spinner.hide()
            done_ev = threading.Event()
            if not self._cursor._visible:
                self._cursor.show(x, y); done_ev.set()
            else:
                self._cursor.move_to(x, y, on_done=done_ev.set)
            done_ev.wait(timeout=2.0)
            self._show_tooltip(x, y, label, detail)
            time.sleep(getattr(config, "CLICK_SETTLE_SEC", 0.35))
            if name in ("click", "double_click", "right_click", "click_element",
                        "double_click_element", "right_click_element", "toggle_element",
                        "select_option"):
                self._cursor.burst()

        elif name == "done":
            self._spinner.hide()
            self._show_tooltip(x, y, label, args.get("summary", ""))
            tts.speak(f"Task complete. {args.get('summary','')}")
            time.sleep(getattr(config, "DONE_DWELL_SEC", 2.5))
            return {"ok": True}

        elif name in ("type_text", "press_keys"):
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

        if name not in ("screenshot", "get_ui_controls", "find_element", "done",
                        "find_elements", "refresh_elements"):
            self._steps += 1

        return result

    def _dispatch(self, name: str, args: dict) -> dict:
        if name == "screenshot":
            return t_screen.screenshot()
        if name == "find_element":
            # Pass latest screenshot so grounding verification can crop it
            return t_uia.find_element(
                args.get("text", ""),
                screenshot_b64=self._last_screenshot_b64 if config.GROUNDING_VERIFY else "",
            )
        if name == "get_ui_controls":
            return t_uia.get_ui_controls(filter_text=args.get("filter", ""))
        if name in ("click", "double_click", "right_click", "hover", "scroll"):
            missing = _missing(args, "x", "y")
            if missing:
                return missing
        elif name == "drag":
            missing = _missing(args, "x1", "y1", "x2", "y2")
            if missing:
                return missing
        if name == "click":
            return t_actions.click(args["x"], args["y"])
        if name == "double_click":
            return t_actions.double_click(args["x"], args["y"])
        if name == "right_click":
            return t_actions.right_click(args["x"], args["y"])
        if name == "type_text":
            return t_actions.type_text(args.get("text", ""))
        if name == "press_keys":
            return t_actions.press_keys(args.get("keys", ""))
        if name == "scroll":
            return t_actions.scroll(
                args["x"], args["y"],
                args.get("direction", "down"),
                args.get("amount", 3),
            )
        if name == "hover":
            return t_actions.hover(args["x"], args["y"])
        if name == "drag":
            return t_actions.drag(args["x1"], args["y1"], args["x2"], args["y2"])
        if name == "done":
            return {"ok": True}
        if name in ELEMENT_ACTIONS or name in ("find_elements", "refresh_elements"):
            return self._dispatch_element(name, args)
        return {"ok": False, "error": f"Unknown tool: {name}"}

    def _dispatch_element(self, name: str, args: dict) -> dict:
        if self._observer is None:
            return {"ok": False, "error": "element tools are unavailable — use screenshot()"}
        if name == "refresh_elements":
            return {"ok": True, "note": "a fresh element list follows"}
        if name == "find_elements":
            rows = self._observer.find(args.get("text", ""))
            return {"ok": True, "matches": rows} if rows else {"ok": True, "matches": [],
                    "note": "no match — try other wording or screenshot()"}
        if name in ("type_into", "set_value", "select_option") and "text" not in args:
            return {"ok": False, "error": f"{name} needs text"}
        return self._observer.perform(args.get("id", ""), ELEMENT_ACTIONS[name], args.get("text"))

    # ------------------------------------------------------------------
    # Tooltip helpers
    # ------------------------------------------------------------------

    def _show_tooltip(self, x: float, y: float, label: str, detail: str):
        from PySide6.QtCore import Qt, QRectF
        from PySide6.QtGui import QPainter, QColor, QPen, QFont

        lines = [("acc", label)]
        if detail:
            lines.append(("fg", detail))
        lines.append(("hint", "F9 pause · esc cancel" + ("  · safe mode" if config.SAFE_MODE else "")))

        bw = 280
        lh = {"acc": 22, "fg": 19, "hint": 15}
        pad = 14
        bh = pad * 2 + sum(lh[k] for k, _ in lines)

        # Position card near the cursor (absolute coords); flip left near edge.
        import ctypes
        sw = ctypes.windll.user32.GetSystemMetrics(0)
        sh = ctypes.windll.user32.GetSystemMetrics(1)
        bx = x + 28
        if bx + bw > sw:
            bx = x - bw - 28
        by = max(10, min(y - 24, sh - bh - 10))

        def _paint(p: QPainter):
            # shadow
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 120))
            p.drawRoundedRect(QRectF(bx + 2, by + 3, bw, bh), 12, 12)
            # card
            p.setBrush(QColor(20, 20, 22, 240))
            p.setPen(QPen(QColor(255, 255, 255, 36), 1))
            p.drawRoundedRect(QRectF(bx, by, bw, bh), 12, 12)
            # accent bar
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(config.CURSOR_COLOR))
            p.drawRoundedRect(QRectF(bx + 12, by, bw - 24, 3), 1.5, 1.5)

            ty = by + pad
            for kind, text in lines:
                if kind == "acc":
                    p.setPen(QPen(QColor(config.CURSOR_COLOR)))
                    p.setFont(QFont("Segoe UI", 11, QFont.Bold))
                elif kind == "fg":
                    p.setPen(QPen(QColor(255, 255, 255, 235)))
                    p.setFont(QFont("Segoe UI", 10))
                else:
                    p.setPen(QPen(QColor(160, 160, 168)))
                    p.setFont(QFont("Segoe UI", 9))
                p.drawText(QRectF(bx + pad, ty, bw - pad * 2, lh[kind]),
                           Qt.AlignLeft | Qt.AlignVCenter, text)
                ty += lh[kind]

        self._overlay.set_layer("agent_tip", _paint)

    def _hide_tooltip(self):
        self._overlay.remove_layer("agent_tip")

    # ------------------------------------------------------------------
    # Cancel poller — single daemon thread
    # ------------------------------------------------------------------

    @classmethod
    def _ensure_poller(cls):
        with cls._poller_lock:
            if cls._poller_started:
                return
            cls._poller_started = True
            threading.Thread(target=cls._poll_cancel, daemon=True).start()

    @classmethod
    def _poll_cancel(cls):
        user32 = ctypes.windll.user32
        prev_esc = prev_f9 = False
        while True:
            esc = bool(user32.GetAsyncKeyState(_VK_ESC) & 0x8000)
            f9  = bool(user32.GetAsyncKeyState(_VK_F9) & 0x8000)
            if esc and not prev_esc:
                cls._cancelled_flag.set()
                cls._paused.clear()          # un-pause so the loop can exit
            if f9 and not prev_f9:           # toggle pause/resume
                if cls._paused.is_set():
                    cls._paused.clear()
                else:
                    cls._paused.set()
            prev_esc, prev_f9 = esc, f9
            time.sleep(0.05)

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
        if name in ("click", "double_click", "right_click"):
            return args.get("reason", f"({int(args.get('x',0))}, {int(args.get('y',0))})")
        if name in ("find_element", "find_elements"):
            return f"'{args.get('text', '')}'"
        if name in ("click_element", "double_click_element", "right_click_element",
                    "toggle_element"):
            return args.get("reason") or str(args.get("id", ""))
        if name in ("type_into", "set_value", "select_option"):
            t = args.get("text", "")
            return f'{args.get("id", "")}: "{t[:40]}{"…" if len(t)>40 else ""}"'
        if name == "type_text":
            t = args.get("text", "")
            return f'"{t[:40]}{"…" if len(t)>40 else ""}"'
        if name == "press_keys":
            return args.get("keys", "")
        if name == "scroll":
            return f"{args.get('direction','down')} at ({int(args.get('x',0))},{int(args.get('y',0))})"
        if name == "drag":
            return (f"({int(args.get('x1',0))},{int(args.get('y1',0))}) → "
                    f"({int(args.get('x2',0))},{int(args.get('y2',0))})")
        if name == "done":
            return args.get("summary", "")
        return ""


def _missing(args: dict, *keys: str) -> Optional[dict]:
    absent = [k for k in keys if k not in args]
    if absent:
        return {"ok": False, "error": f"missing required argument(s): {', '.join(absent)}"}
    return None
