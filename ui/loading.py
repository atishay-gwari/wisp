# ui/loading.py — top-center HUD pill with spinner and step badge.
# Used by: main.py, executor/runner.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

from typing import Optional

from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QFont, QFontMetrics

from ui.overlay import Overlay
from ui.panel import (AcrylicPanel, TEXT, TEXT_DIM, ACCENT, R_PILL, font,
                      fit_width, elide, S3, S4)
from core.capture import monitor_rect

_MIN_W, _MAX_W, _H = 260, 520, 44
_SPIN_R = 10


class _SpinnerPanel(AcrylicPanel):
    def __init__(self):
        super().__init__(radius=R_PILL)
        self._status = "Analyzing screen…"
        self._step   = 0
        self._angle  = 0
        self._f_text = font(14, QFont.Medium)
        self._f_badge = font(12, QFont.DemiBold)
        self._timer  = QTimer(self)
        self._timer.timeout.connect(self._spin)
        self._fit()

    # ---- sizing ---------------------------------------------------------
    def _badge_text(self) -> str:
        return f"Step {self._step}" if self._step > 0 else ""

    def _badge_w(self) -> int:
        t = self._badge_text()
        return QFontMetrics(self._f_badge).horizontalAdvance(t) + 18 if t else 0

    def _text_x(self) -> int:
        return S4 + 2 * _SPIN_R + S3

    def _fit(self):
        fm = QFontMetrics(self._f_text)
        badge = self._badge_w()
        want = (self._text_x() + fm.horizontalAdvance(self._status) + S4
                + (badge + S3 if badge else 0))
        w = fit_width(want, _MIN_W, _MAX_W)
        old = self.width()
        self.set_card_size(w, _H)
        if self.isVisible() and old != self.width():          # keep it centred
            self.move(self.x() - (self.width() - old) // 2, self.y())

    def start(self):
        self._timer.start(33)

    def stop(self):
        self._timer.stop()

    def _spin(self):
        self._angle = (self._angle + 14) % 360
        self.update()

    def set_status(self, s: str):
        self._status = s
        self._fit()
        self.update()

    def set_step(self, n: int):
        self._step = n
        self._fit()
        self.update()

    def paint_content(self, p: QPainter):
        w, h = self.card_w, self.card_h
        cy = h / 2
        r = _SPIN_R
        rx = S4 + r

        # spinner track + arc
        p.setPen(QPen(QColor(255, 255, 255, 40), 2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(rx - r, cy - r, r * 2, r * 2))
        p.setPen(QPen(ACCENT, 2, Qt.SolidLine, Qt.RoundCap))
        # Qt angles are 1/16 degree, CCW; negate for CW feel
        p.drawArc(QRectF(rx - r, cy - r, r * 2, r * 2), -self._angle * 16, 110 * 16)

        # step badge (right)
        badge = self._badge_w()
        right = w - S4
        if badge:
            bh = 22
            br = QRectF(w - S3 - badge, cy - bh / 2, badge, bh)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 28))
            p.drawRoundedRect(br, bh / 2, bh / 2)
            p.setPen(QPen(TEXT_DIM))
            p.setFont(self._f_badge)
            p.drawText(br, Qt.AlignCenter, self._badge_text())
            right = br.left() - S3

        # status text, elided to what's left
        tx = self._text_x()
        fm = QFontMetrics(self._f_text)
        p.setPen(QPen(TEXT))
        p.setFont(self._f_text)
        p.drawText(QRectF(tx, 0, right - tx, h), Qt.AlignVCenter | Qt.AlignLeft,
                   elide(self._status, fm, right - tx))


class LoadingSpinner:
    def __init__(self, overlay: Overlay):
        self._overlay = overlay
        self._panel: Optional[_SpinnerPanel] = None
        self._pending_status = "Analyzing screen…"
        self._pending_step = 0

    def show(self, x: float, y: float):
        self._pending_step = 0
        self._overlay.run_on_main(self._on_show)

    def update(self, status: str):
        self._pending_status = status
        self._overlay.run_on_main(
            lambda: self._panel.set_status(status) if self._panel else None)

    def set_step(self, step: int):
        self._pending_step = step
        self._overlay.run_on_main(
            lambda: self._panel.set_step(step) if self._panel else None)

    def hide(self):
        self._overlay.run_on_main(self._on_hide)

    # ---- GUI thread ----

    def _on_show(self):
        if self._panel is None:
            self._panel = _SpinnerPanel()
        ml, mt, mw, _ = monitor_rect()
        self._panel.hide()                        # so _fit doesn't shift a stale position
        self._panel.set_status(self._pending_status)
        self._panel.set_step(self._pending_step)
        self._panel.move(ml + mw // 2 - self._panel.width() // 2, mt + 18 - 14)
        self._panel.show()
        self._panel.start()

    def _on_hide(self):
        if self._panel:
            self._panel.stop()
            self._panel.hide()
