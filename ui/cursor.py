# ui/cursor.py — the assistant's animated glowing cursor.
# Used by: main.py, executor/runner.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

# A brand-new synthetic cursor (not the OS pointer) that glides to each
# target and pulses while idle.  Drawn as an antialiased layer on the
# fullscreen overlay.  The real OS click is still issued by tools/actions.py
# at the same coordinates — this glow just leads it visually.

import math
from typing import Callable, Optional

from PySide6.QtCore import Qt, QTimer, QPointF
from PySide6.QtGui import (QPainter, QColor, QPen, QRadialGradient, QBrush,
                           QPolygonF)

import config
from ui.overlay import Overlay


def _ease_in_out(t: float) -> float:
    if t < 0.5:
        return 4 * t * t * t
    p = 2 * t - 2
    return 1 - (p * p * p) / 2


def _accent() -> QColor:
    return QColor(config.CURSOR_COLOR)


class AssistantCursor:
    def __init__(self, overlay: Overlay):
        self._overlay = overlay
        self._x = 100.0
        self._y = 100.0
        self._visible = False
        self._phase = 0.0
        self._burst_r = 0.0
        self._burst_on = False

        self._pulse_timer: Optional[QTimer] = None
        self._move_timer:  Optional[QTimer] = None
        self._burst_timer: Optional[QTimer] = None
        # move animation state (reset per move; timers connected once)
        self._mv = {"x0": 0.0, "y0": 0.0, "x1": 0.0, "y1": 0.0,
                    "steps": 1, "i": 0, "on_done": None}

    # ---- public API (called from worker threads) ---------------------

    def show(self, x: float, y: float):
        self._x, self._y = x, y
        self._visible = True
        self._overlay.run_on_main(self._on_show)

    def hide(self):
        self._visible = False
        self._overlay.run_on_main(self._on_hide)

    def move_to(self, x: float, y: float, on_done: Optional[Callable] = None):
        self._overlay.run_on_main(lambda: self._on_move(x, y, on_done))

    def burst(self):
        self._overlay.run_on_main(self._on_burst)

    # ---- GUI-thread handlers -----------------------------------------

    def _on_show(self):
        self._overlay.window.set_layer("cursor", self._paint)
        if self._pulse_timer is None:
            self._pulse_timer = QTimer()
            self._pulse_timer.timeout.connect(self._tick_pulse)
        self._pulse_timer.start(33)

    def _on_hide(self):
        for t in (self._pulse_timer, self._move_timer, self._burst_timer):
            if t:
                t.stop()
        self._burst_on = False
        self._overlay.window.remove_layer("cursor")
        self._overlay.window.remove_layer("cursor_burst")

    def _tick_pulse(self):
        self._phase += 0.12
        self._overlay.window.update()

    def _on_move(self, x1: float, y1: float, on_done):
        x0, y0 = self._x, self._y
        steps = max(1, int(config.ANIMATION_DURATION_MS / 16))
        # Long cross-screen hops: jump instantly rather than crawl.
        diag = math.hypot(self._overlay.vw or 1920, self._overlay.vh or 1080)
        if math.hypot(x1 - x0, y1 - y0) > 0.6 * diag:
            self._x, self._y = x1, y1
            self._overlay.window.update()
            if on_done:
                on_done()
            return

        self._mv.update(x0=x0, y0=y0, x1=x1, y1=y1,
                        steps=steps, i=0, on_done=on_done)
        if self._move_timer is None:           # connect once, reuse forever
            self._move_timer = QTimer()
            self._move_timer.timeout.connect(self._move_step)
        self._move_timer.start(16)

    def _move_step(self):
        mv = self._mv
        mv["i"] += 1
        e = _ease_in_out(min(mv["i"] / mv["steps"], 1.0))
        self._x = mv["x0"] + (mv["x1"] - mv["x0"]) * e
        self._y = mv["y0"] + (mv["y1"] - mv["y0"]) * e
        self._overlay.window.update()
        if mv["i"] >= mv["steps"]:
            self._move_timer.stop()
            if mv["on_done"]:
                mv["on_done"]()
            mv["on_done"] = None

    def _on_burst(self):
        self._burst_r = config.CURSOR_RADIUS + 8
        self._burst_on = True
        self._overlay.window.set_layer("cursor_burst", self._paint_burst)
        if self._burst_timer is None:          # connect once, reuse forever
            self._burst_timer = QTimer()
            self._burst_timer.timeout.connect(self._burst_step)
        self._burst_timer.start(24)

    def _burst_step(self):
        self._burst_r += 6
        if self._burst_r > config.CURSOR_RADIUS + 44:
            self._burst_timer.stop()
            self._burst_on = False
            self._overlay.window.remove_layer("cursor_burst")
        else:
            self._overlay.window.update()

    # ---- painting -----------------------------------------------------

    # Classic arrow-pointer outline, tip at (0,0), pointing down-right.
    _ARROW = [
        (0, 0), (0, 16.8), (4.0, 12.9), (6.8, 19.4),
        (9.6, 18.2), (6.9, 11.9), (12.0, 11.6),
    ]
    _ARROW_SCALE = 1.05

    def _paint(self, p: QPainter):
        if not self._visible:
            return
        x, y = self._x, self._y
        pulse = (math.sin(self._phase) * 0.5 + 0.5)
        glow_r = 13 + pulse * 5

        # subtle radial glow halo so the pointer is easy to spot
        grad = QRadialGradient(x + 5, y + 6, glow_r)
        c = _accent()
        c.setAlpha(int(45 + pulse * 45))
        grad.setColorAt(0.0, c)
        edge = _accent(); edge.setAlpha(0)
        grad.setColorAt(1.0, edge)
        p.setBrush(QBrush(grad))
        p.setPen(Qt.NoPen)
        p.drawEllipse(QPointF(x + 5, y + 6), glow_r, glow_r)

        s = self._ARROW_SCALE
        # soft drop shadow (offset copy) for definition on any background
        shadow = QPolygonF([QPointF(x + px * s + 1.4, y + py * s + 1.6)
                            for px, py in self._ARROW])
        p.setPen(Qt.NoPen)
        p.setBrush(QBrush(QColor(0, 0, 0, 110)))
        p.drawPolygon(shadow)

        # arrow pointer — BOLD solid accent fill with a white outline so it's
        # clearly the "AI cursor", distinct from the white system pointer.
        poly = QPolygonF([QPointF(x + px * s, y + py * s)
                          for px, py in self._ARROW])
        p.setPen(QPen(QColor(255, 255, 255, 255), 1.6))
        p.setBrush(QBrush(_accent()))
        p.drawPolygon(poly)

    def _paint_burst(self, p: QPainter):
        if not self._burst_on:
            return
        frac = (self._burst_r - config.CURSOR_RADIUS) / 44.0
        c = _accent()
        c.setAlpha(max(0, int(200 * (1 - frac))))
        p.setPen(QPen(c, max(1, int(3 * (1 - frac)))))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(int(self._x - self._burst_r), int(self._y - self._burst_r),
                      int(self._burst_r * 2), int(self._burst_r * 2))
