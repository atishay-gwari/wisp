# ui/loading.py — top-center HUD pill with spinner and step badge.
# Used by: main.py, executor/runner.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

from typing import Optional

from PySide6.QtCore import Qt, QTimer, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QFont

from ui.overlay import Overlay
import config
from ui.panel import AcrylicPanel, TEXT, TEXT_DIM, ACCENT
from core.capture import monitor_rect


class _SpinnerPanel(AcrylicPanel):
    def __init__(self):
        super().__init__(radius=22)
        self.resize(340, 46)
        self._status = "Analyzing screen…"
        self._step   = 0
        self._angle  = 0
        self._timer  = QTimer(self)
        self._timer.timeout.connect(self._spin)

    def start(self):
        self._timer.start(33)

    def stop(self):
        self._timer.stop()

    def _spin(self):
        self._angle = (self._angle + 14) % 360
        self.update()

    def set_status(self, s: str):
        self._status = s
        self.update()

    def set_step(self, n: int):
        self._step = n
        self.update()

    def paint_content(self, p: QPainter):
        h = self.height()
        cy = h / 2
        r = 11
        rx = 26

        # spinner track + arc
        track = QColor(255, 255, 255, 40)
        p.setPen(QPen(track, 2))
        p.setBrush(Qt.NoBrush)
        p.drawEllipse(QRectF(rx - r, cy - r, r * 2, r * 2))
        p.setPen(QPen(ACCENT, 2, Qt.SolidLine, Qt.RoundCap))
        # Qt angles are 1/16 degree, CCW; negate for CW feel
        p.drawArc(QRectF(rx - r, cy - r, r * 2, r * 2),
                  -self._angle * 16, 110 * 16)

        # status text
        text_x = rx + r + 14
        badge_w = 46 if self._step > 0 else 0
        p.setPen(QPen(TEXT))
        p.setFont(QFont(config.UI_FONT, 10))
        p.drawText(QRectF(text_x, 0, self.width() - text_x - 12 - badge_w, h),
                   Qt.AlignVCenter | Qt.AlignLeft, self._status)

        # step badge
        if self._step > 0:
            bw, bh = 38, 20
            bx = self.width() - bw - 12
            by = cy - bh / 2
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(255, 255, 255, 28))
            p.drawRoundedRect(QRectF(bx, by, bw, bh), 10, 10)
            p.setPen(QPen(TEXT_DIM))
            p.setFont(QFont(config.UI_FONT, 9, QFont.Bold))
            p.drawText(QRectF(bx, by, bw, bh), Qt.AlignCenter, f"#{self._step}")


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
        self._panel.set_status(self._pending_status)
        self._panel.set_step(self._pending_step)
        self._panel.move(ml + mw // 2 - self._panel.width() // 2, mt + 18)
        self._panel.show()
        self._panel.start()

    def _on_hide(self):
        if self._panel:
            self._panel.stop()
            self._panel.hide()
