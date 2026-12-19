# ui/panel.py — base class for the floating translucent rounded panels.
# Used by: ui/confirm_dialog.py, ui/input_dialog.py, ui/loading.py, ui/overlay.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

# A frameless, always-on-top window that paints its own semi-transparent
# rounded-rect background.  We deliberately do NOT use the Windows acrylic
# API: it composites blur over the full rectangular HWND and is not clipped
# by Qt's rounded mask, which leaves a black rectangle behind the rounded
# corners.  Painting our own fill on a transparent window gives clean,
# artifact-free rounded corners on every Windows build.

from PySide6.QtCore import Qt, QRectF
from PySide6.QtGui import QPainter, QPainterPath, QColor, QPen
from PySide6.QtWidgets import QWidget

# Shared dark theme palette
FILL        = QColor(24, 24, 27, 225)   # translucent near-black card
BORDER      = QColor(255, 255, 255, 30)
TEXT        = QColor(255, 255, 255, 235)
TEXT_DIM    = QColor(235, 235, 240, 140)
ACCENT      = QColor(10, 132, 255)      # macOS blue
WARN        = QColor(255, 159, 10)      # macOS orange


class AcrylicPanel(QWidget):
    """A frameless, always-on-top, translucent rounded floating panel."""

    def __init__(self, radius: int = 16, activatable: bool = False,
                 tint: int = 0):
        super().__init__(None)
        self._radius = radius

        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        if not activatable:
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        path = QPainterPath()
        path.addRoundedRect(rect, self._radius, self._radius)

        # translucent fill — corners stay fully transparent
        p.setPen(Qt.NoPen)
        p.setBrush(FILL)
        p.drawPath(path)

        # hairline border
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(BORDER, 1))
        p.drawPath(path)

        self.paint_content(p)

    def paint_content(self, p: QPainter):
        """Override to draw panel contents."""
        pass
