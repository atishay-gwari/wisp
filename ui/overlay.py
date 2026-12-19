# ui/overlay.py — fullscreen click-through window that paints the cursor, bursts and tooltips.
# Used by: main.py, executor/runner.py, ui/confirm_dialog.py, ui/cursor.py, ui/loading.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

# One frameless, translucent, always-on-top, click-through window spanning
# the whole virtual desktop.  It paints a registry of "layers" (cursor,
# tooltip, hotkey flash) with antialiased QPainter — crisp at any DPI.
#
# Frosted panels (input box, HUD pill, confirm card, toast) are separate
# acrylic windows; see ui/panel.py.
#
# Threading: the Qt event loop owns the main thread.  Worker threads must
# marshal work via run_on_main(fn, *args), which hops onto the GUI thread
# through a queued signal.

import functools
import threading
from typing import Callable, Optional

from PySide6.QtCore import Qt, QObject, QTimer, Signal, QRectF
from PySide6.QtGui import QPainter, QColor, QFont, QFontMetrics, QPen, QBrush, QPainterPath
from PySide6.QtWidgets import QApplication, QWidget

import config
from ui.panel import (AcrylicPanel, TEXT, ACCENT, R_PILL, R_LG, S4, S5, font, fit_width,
                      wrap_lines)
from wisp_platform import plat
from core.capture import monitor_rect

def _virtual_screen() -> tuple[int, int, int, int]:
    return plat.virtual_screen()


def _qcolor(hex_color: str, alpha: int = 255) -> QColor:
    c = QColor(hex_color)
    c.setAlpha(alpha)
    return c


class _Invoker(QObject):
    """Marshals arbitrary callables onto the GUI thread."""
    sig = Signal(object)

    def __init__(self):
        super().__init__()
        self.sig.connect(self._run, Qt.QueuedConnection)

    @staticmethod
    def _run(fn):
        try:
            fn()
        except Exception:
            import traceback
            traceback.print_exc()


class _OverlayWindow(QWidget):
    """Fullscreen transparent click-through canvas that paints layers."""

    def __init__(self, vx, vy, vw, vh):
        super().__init__(None)
        self._vx, self._vy = vx, vy
        self.setWindowFlags(
            Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint
            | Qt.Tool | Qt.WindowTransparentForInput
        )
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WA_ShowWithoutActivating, True)
        self.setGeometry(vx, vy, vw, vh)
        # ordered registry of paint callables: key -> fn(painter)
        self._layers: dict[str, Callable[[QPainter], None]] = {}

    def set_layer(self, key: str, fn: Callable[[QPainter], None]):
        self._layers[key] = fn
        self.update()

    def remove_layer(self, key: str):
        if self._layers.pop(key, None) is not None:
            self.update()

    def clear_layers(self):
        self._layers.clear()
        self.update()

    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)
        # translate so layers can paint in absolute screen coordinates
        p.translate(-self._vx, -self._vy)
        for fn in list(self._layers.values()):
            try:
                fn(p)
            except Exception:
                import traceback
                traceback.print_exc()


class _ToastPanel(AcrylicPanel):
    def __init__(self, message: str, color: str):
        super().__init__(radius=R_PILL)
        self._color = _qcolor(color)
        self._font = font(14)
        fm = QFontMetrics(self._font)
        left, right, max_w, min_w = 38, S5, 560, 220
        text_max = max_w - left - right
        # single line when it fits; otherwise wrap to at most 2 lines
        self._lines = wrap_lines(message, fm, text_max, 2) or [""]
        widest = max(fm.horizontalAdvance(l) for l in self._lines)
        w = fit_width(widest + left + right, min_w, max_w)
        self._lh = fm.height() + 2
        h = max(44, self._lh * len(self._lines) + 24)
        self._left, self._right = left, right
        self.set_card_size(w, h)
        if len(self._lines) > 1:
            self._radius = R_LG

    def paint_content(self, p: QPainter):
        h, w = self.card_h, self.card_w
        # accent dot with a soft halo
        c = self._color
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(c.red(), c.green(), c.blue(), 55))
        p.drawEllipse(QRectF(S4 - 4, h / 2 - 9, 18, 18))
        p.setBrush(QBrush(c))
        p.drawEllipse(QRectF(S4, h / 2 - 5, 10, 10))
        # text
        p.setPen(QPen(TEXT))
        p.setFont(self._font)
        y = (h - self._lh * len(self._lines)) / 2
        for line in self._lines:
            p.drawText(QRectF(self._left, y, w - self._left - self._right, self._lh),
                       Qt.AlignVCenter | Qt.AlignLeft, line)
            y += self._lh


class Overlay:
    """Public facade — same surface the rest of the app already uses."""

    def __init__(self):
        self.app:    Optional[QApplication] = None
        self.window: Optional[_OverlayWindow] = None
        self._invoker: Optional[_Invoker] = None
        self._ready = threading.Event()
        self.vx = self.vy = self.vw = self.vh = 0
        self._toast: Optional[_ToastPanel] = None

    # ---- lifecycle ----------------------------------------------------

    def start(self):
        self.vx, self.vy, self.vw, self.vh = _virtual_screen()
        QApplication.setAttribute(Qt.AA_EnableHighDpiScaling, True)
        self.app = QApplication.instance() or QApplication([])
        self._invoker = _Invoker()
        self.window = _OverlayWindow(self.vx, self.vy, self.vw, self.vh)
        self.window.show()
        self._ready.set()
        self.app.exec()

    def stop(self):
        self.run_on_main(lambda: self.app.quit() if self.app else None)

    def wait_ready(self):
        self._ready.wait()

    # ---- thread-safe scheduling --------------------------------------

    def run_on_main(self, fn, *args):
        if self._invoker:
            self._invoker.sig.emit(functools.partial(fn, *args))

    # ---- layer registry (used by cursor / tooltip) -------------------

    def set_layer(self, key, fn):
        self.run_on_main(lambda: self.window.set_layer(key, fn) if self.window else None)

    def remove_layer(self, key):
        self.run_on_main(lambda: self.window.remove_layer(key) if self.window else None)

    def request_paint(self):
        self.run_on_main(lambda: self.window.update() if self.window else None)

    def clear(self):
        self.run_on_main(lambda: self.window.clear_layers() if self.window else None)

    # ---- coordinate helper -------------------------------------------

    def abs_to_canvas(self, ax: float, ay: float) -> tuple[float, float]:
        # layers already paint in absolute coords (window translates),
        # so this is now an identity — kept for API compatibility.
        return ax, ay

    # ---- hotkey flash -------------------------------------------------

    def flash_hotkey(self):
        self.run_on_main(self._do_flash)

    def _do_flash(self):
        if not self.window:
            return
        ml, mt, mw, _ = monitor_rect()
        x  = ml + mw - 40
        y  = mt + 40

        def _paint(p: QPainter):
            pen = QPen(ACCENT, 2)
            p.setPen(pen)
            p.setBrush(Qt.NoBrush)
            p.drawEllipse(x - 16, y - 16, 32, 32)
            p.drawEllipse(x - 8, y - 8, 16, 16)

        self.window.set_layer("hk_flash", _paint)
        QTimer.singleShot(350, lambda: self.window.remove_layer("hk_flash"))

    # ---- toast --------------------------------------------------------

    def show_toast(self, message: str, color: str = "#FF5555", duration_ms: int = 3500):
        self.run_on_main(self._show_toast, message, color, duration_ms)

    def _show_toast(self, message: str, color: str, duration_ms: int):
        if self._toast:
            self._toast.close()
        ml, mt, mw, mh = monitor_rect()
        t = _ToastPanel(message, color)
        t.move(ml + mw // 2 - t.width() // 2, mt + mh - 96 - t._m)
        t.show()
        self._toast = t
        QTimer.singleShot(duration_ms, t.close)
