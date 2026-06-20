# core/input_dialog.py — macOS Spotlight-style frosted input (PySide6)

import ctypes
import threading
from typing import Optional

from PySide6.QtCore import Qt
from PySide6.QtGui import QFont
from PySide6.QtWidgets import QLineEdit, QLabel, QHBoxLayout

import config
from core.panel import AcrylicPanel


class _InputPanel(AcrylicPanel):
    def __init__(self, placeholder: str, on_submit, on_cancel):
        super().__init__(radius=16, activatable=True)
        self._on_submit = on_submit
        self._on_cancel = on_cancel
        self.resize(config.INPUT_WIDTH, 64)

        lay = QHBoxLayout(self)
        lay.setContentsMargins(20, 0, 18, 0)
        lay.setSpacing(12)

        icon = QLabel("✦")
        icon.setStyleSheet(f"color: {config.CURSOR_COLOR}; background: transparent;")
        icon.setFont(QFont("Segoe UI", 14))
        lay.addWidget(icon)

        self.edit = QLineEdit()
        self.edit.setPlaceholderText(placeholder)
        self.edit.setFont(QFont("Segoe UI", 13))
        self.edit.setStyleSheet("""
            QLineEdit {
                background: transparent;
                border: none;
                color: #FFFFFF;
                selection-background-color: #0A84FF;
            }
        """)
        self.edit.returnPressed.connect(self._submit)
        lay.addWidget(self.edit, 1)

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

    # ---- GUI thread ----

    def _show(self):
        self._panel = _InputPanel(self._placeholder, self._submit, self._cancel)
        u = ctypes.windll.user32
        sw, sh = u.GetSystemMetrics(0), u.GetSystemMetrics(1)
        self._panel.move(sw // 2 - self._panel.width() // 2, int(sh * 0.27))
        self._panel.show()
        self._panel.raise_()
        self._panel.activateWindow()
        try:
            u.SetForegroundWindow(int(self._panel.winId()))
        except Exception:
            pass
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
