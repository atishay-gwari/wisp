# core/confirm_dialog.py — Safe Mode confirm-before-act panel (PySide6)
#
# The overlay is click-through, so key events are polled on the worker
# thread via GetAsyncKeyState (same approach as Esc cancellation):
#   Space / Enter → confirm    S → skip    Esc → cancel task

import ctypes
import time
from typing import Literal, Optional

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QColor, QPen, QFont

from core.overlay import Overlay
from core.panel import AcrylicPanel, TEXT, TEXT_DIM, WARN

ConfirmResult = Literal["confirm", "skip", "cancel"]

_VK_SPACE = 0x20
_VK_RETURN = 0x0D
_VK_S      = 0x53
_VK_ESC    = 0x1B

DESTRUCTIVE = {"click", "double_click", "right_click", "type_text",
               "press_keys", "drag", "scroll",
               "click_element", "double_click_element", "right_click_element",
               "toggle_element", "type_into", "set_value", "select_option"}


class _ConfirmPanel(AcrylicPanel):
    def __init__(self, action: str, detail: str):
        super().__init__(radius=14)
        self._action = action
        self._detail = detail
        self.resize(360, 112)

    def paint_content(self, p: QPainter):
        pad = 16
        # accent top bar
        p.setPen(Qt.NoPen)
        p.setBrush(WARN)
        p.drawRoundedRect(QRectF(pad, 0, self.width() - pad * 2, 3), 1.5, 1.5)

        # action label
        p.setPen(QPen(WARN))
        p.setFont(QFont("Segoe UI", 12, QFont.Bold))
        p.drawText(QRectF(pad, pad, self.width() - pad * 2, 22),
                   Qt.AlignLeft | Qt.AlignVCenter, f"⚠  {self._action}")

        # detail
        if self._detail:
            short = self._detail if len(self._detail) <= 90 else self._detail[:87] + "…"
            p.setPen(QPen(TEXT))
            p.setFont(QFont("Segoe UI", 10))
            p.drawText(QRectF(pad, pad + 26, self.width() - pad * 2, 36),
                       Qt.AlignLeft | Qt.TextWordWrap, short)

        # hints
        p.setPen(QPen(TEXT_DIM))
        p.setFont(QFont("Segoe UI", 9))
        p.drawText(QRectF(pad, self.height() - 26, self.width() - pad * 2, 18),
                   Qt.AlignLeft | Qt.AlignVCenter,
                   "space confirm   ·   s skip   ·   esc cancel")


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
        u = ctypes.windll.user32
        sw, sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        px = int(min(max(x + 30, 12), sw - self._panel.width() - 12))
        py = int(min(max(y - self._panel.height() / 2, 12),
                     sh - self._panel.height() - 12))
        self._panel.move(px, py)
        self._panel.show()

    def _hide(self):
        if self._panel:
            self._panel.close()
            self._panel = None

    # ---- worker thread key polling ----

    def _poll(self) -> ConfirmResult:
        user32 = ctypes.windll.user32
        prev = {_VK_SPACE: False, _VK_RETURN: False, _VK_S: False, _VK_ESC: False}
        while True:
            cur = {k: bool(user32.GetAsyncKeyState(k) & 0x8000) for k in prev}
            if (cur[_VK_SPACE] and not prev[_VK_SPACE]) or \
               (cur[_VK_RETURN] and not prev[_VK_RETURN]):
                return "confirm"
            if cur[_VK_S] and not prev[_VK_S]:
                return "skip"
            if cur[_VK_ESC] and not prev[_VK_ESC]:
                return "cancel"
            prev = cur
            time.sleep(0.03)
