# ui/input_dialog.py — Spotlight-style frosted text input for the user's goal.
# Used by: main.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

import threading
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QPainter, QColor
from PySide6.QtWidgets import QLineEdit, QHBoxLayout, QWidget

import config
from ui.panel import (AcrylicPanel, ACCENT, R_LG, S3, S4, S5, font, sparkle_path,
                      draw_hint_row, hint_row_width)
from wisp_platform import plat
from core.capture import monitor_rect


class _Icon(QWidget):
    """Drawn sparkle (no font glyph, so it never renders as a missing-glyph box)."""

    def __init__(self):
        super().__init__()
        self.setFixedSize(24, 24)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setPen(Qt.NoPen)
        p.setBrush(ACCENT)
        p.drawPath(sparkle_path(11, 13, 9))
        p.drawPath(sparkle_path(19, 5, 4))


class _Hint(QWidget):
    """Right-aligned "Enter run  Esc close" keycap hint."""
    ITEMS = [("Enter", "run"), ("Esc", "close")]

    def __init__(self):
        super().__init__()
        self._f = font(11)
        self.setFixedSize(hint_row_width(self.ITEMS, self._f) + 2, 24)
        self.setAttribute(Qt.WA_TransparentForMouseEvents, True)

    def paintEvent(self, e):
        p = QPainter(self)
        draw_hint_row(p, 0, self.height() / 2, self.ITEMS, self._f, gap=S3)


class _InputPanel(AcrylicPanel):
    def __init__(self, placeholder: str, on_submit, on_cancel):
        super().__init__(radius=R_LG, activatable=True)
        self._on_submit = on_submit
        self._on_cancel = on_cancel
        self.border_color = QColor(ACCENT.red(), ACCENT.green(), ACCENT.blue(), 110)  # focus ring
        self.set_card_size(config.INPUT_WIDTH, config.INPUT_HEIGHT)

        m = self._m
        lay = QHBoxLayout(self)
        lay.setContentsMargins(m + S5, m, m + S4, m)
        lay.setSpacing(S3)

        lay.addWidget(_Icon())

        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setFont(font(16))
        self.edit.setTextMargins(4, 0, 0, 0)         # keep the caret off the placeholder start
        self.edit.setStyleSheet("""
            QLineEdit {
                background: transparent;
                border: none;
                color: #FFFFFF;
                selection-background-color: #0A84FF;
                padding: 0px;
            }
        """)
        self.edit.returnPressed.connect(self._submit)
        lay.addWidget(self.edit, 1)
        lay.addWidget(_Hint())

    def _submit(self):
        self._on_submit(self.edit.text().strip())

    def keyPressEvent(self, e):
        if e.key() == Qt.Key_Escape:
            self._on_cancel()
        else:
            super().keyPressEvent(e)


class InputDialog:
    def __init__(self, overlay, placeholder: str = ""):
        self._overlay = overlay
        self._placeholder = placeholder or config.INPUT_PLACEHOLDER
        self._result: Optional[str] = None
        self._done = threading.Event()
        self._panel: Optional[_InputPanel] = None

    def ask(self) -> Optional[str]:
        self._result = None
        self._done.clear()
        self._overlay.run_on_main(self._show)
        self._done.wait()
        return self._result

    def focus(self):
        """Bring the open box to the front (any thread); no-op if it is not showing."""
        self._overlay.run_on_main(self._raise)

    # ---- GUI thread ----

    def _raise(self):
        if self._panel:
            self._panel.show()
            self._panel.raise_()
            self._panel.activateWindow()
            plat.bring_to_front(self._panel)
            self._panel.edit.setFocus()

    def _show(self):
        self._panel = _InputPanel(self._placeholder, self._submit, self._cancel)
        ml, mt, mw, mh = monitor_rect()           # foreground window's monitor
        self._panel.move(ml + mw // 2 - self._panel.width() // 2, mt + int(mh * 0.27) - self._panel._m)
        self._panel.show()
        self._panel.raise_()
        self._panel.activateWindow()
        plat.bring_to_front(self._panel)
        self._panel.edit.setFocus()

    def _close(self):
        if self._panel:
            self._panel.close()
            self._panel = None

    def _submit(self, text: str):
        self._result = text or None
        self._close()
        self._done.set()

    def _cancel(self):
        self._result = None
        self._close()
        self._done.set()
