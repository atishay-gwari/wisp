# ui/confirm_dialog.py — Safe Mode confirm-before-act card (Space / S / Esc).
# Used by: executor/runner.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

# The overlay is click-through, so key events are polled on the worker
# thread via the platform KeyWatcher (same approach as Esc cancellation):
#   Space / Enter → confirm    S → skip    Esc → cancel task

import threading
from typing import Literal, Optional

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QFontMetrics

from ui.overlay import Overlay
from ai import tools as registry
from ui.panel import (AcrylicPanel, TEXT, WARN, R_LG, S2, S4, font, elide, wrap_lines,
                      draw_hint_row, warning_icon_path)
from wisp_platform import plat
from core.capture import monitor_rect

ConfirmResult = Literal["confirm", "skip", "cancel"]

_RESULTS = {"space": "confirm", "enter": "confirm", "s": "skip", "esc": "cancel"}

DESTRUCTIVE = registry.destructive_names()


class _ConfirmPanel(AcrylicPanel):
    _KEYS = [("Space", "confirm"), ("S", "skip"), ("Esc", "cancel")]

    def __init__(self, action: str, detail: str):
        super().__init__(radius=R_LG)
        self._action = action
        self._f_title = font(14, QFont.DemiBold)
        self._f_body = font(13)
        self._f_hint = font(11)
        pad, w = S4 + 2, 380
        tw = w - pad * 2
        fm_t, fm_b = QFontMetrics(self._f_title), QFontMetrics(self._f_body)
        self._title = elide(action, fm_t, tw - 26)
        self._lines = wrap_lines(detail or "", fm_b, tw, 3)
        self._lh_b = fm_b.height() + 2
        h = (pad + fm_t.height() + 2 + (S2 + self._lh_b * len(self._lines) if self._lines else 0)
             + S4 + 22 + pad - 4)
        self._pad = pad
        self.set_card_size(w, h)

    def paint_content(self, p: QPainter):
        pad, w, h = self._pad, self.card_w, self.card_h
        # accent stripe — the base class clips this to the rounded card
        p.setPen(Qt.NoPen)
        p.setBrush(WARN)
        p.drawRect(QRectF(0, 0, w, 3))

        # warning triangle + title
        fm_t = QFontMetrics(self._f_title)
        ty = pad
        cy = ty + (fm_t.height() + 2) / 2
        tri = warning_icon_path(pad + 8, cy, 15)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setBrush(WARN)
        p.drawPath(tri)
        p.setBrush(QColor(24, 24, 27))
        p.drawRoundedRect(QRectF(pad + 7.2, cy - 3.6, 1.6, 5.2), .8, .8)
        p.drawEllipse(QRectF(pad + 7.1, cy + 2.2, 1.8, 1.8))
        p.setPen(QPen(WARN))
        p.setFont(self._f_title)
        p.drawText(QRectF(pad + 26, ty, w - pad * 2 - 26, fm_t.height() + 2),
                   Qt.AlignLeft | Qt.AlignVCenter, self._title)
        y = ty + fm_t.height() + 2 + S2

        # detail
        p.setPen(QPen(TEXT))
        p.setFont(self._f_body)
        for line in self._lines:
            p.drawText(QRectF(pad, y, w - pad * 2, self._lh_b), Qt.AlignLeft | Qt.AlignVCenter, line)
            y += self._lh_b

        # keycap hints
        draw_hint_row(p, pad, h - pad + 2 - 11, self._KEYS, self._f_hint)


class ConfirmDialog:
    def __init__(self, overlay: Overlay):
        self._overlay = overlay
        self._panel: Optional[_ConfirmPanel] = None

    def ask(self, x: float, y: float, action: str, detail: str) -> ConfirmResult:
        self._overlay.run_on_main(lambda: self._show(x, y, action, detail))
        result = self._poll()
        self._overlay.run_on_main(self._hide)
        return result

    # ---- GUI thread ----

    def _show(self, x, y, action, detail):
        self._panel = _ConfirmPanel(action, detail)
        ml, mt, mw, mh = monitor_rect(x, y)
        m = self._panel._m
        px = int(min(max(x + 30 - m, ml + 12 - m), ml + mw - self._panel.width() - 12 + m))
        py = int(min(max(y - self._panel.height() / 2, mt + 12 - m),
                     mt + mh - self._panel.height() - 12 + m))
        self._panel.move(px, py)
        self._panel.show()

    def _hide(self):
        if self._panel:
            self._panel.close()
            self._panel = None

    # ---- worker thread key polling ----

    def _poll(self) -> ConfirmResult:
        done = threading.Event()
        result: list = []

        def _on_key(name: str):
            if not result:
                result.append(_RESULTS[name])
                done.set()

        watcher = plat.KeyWatcher(set(_RESULTS), _on_key, interval=0.03)
        watcher.start()
        try:
            done.wait()
        finally:
            watcher.stop()
        return result[0]
