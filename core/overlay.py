# core/overlay.py — fullscreen transparent click-through overlay (PySide6)
#
# One frameless, translucent, always-on-top, click-through window spanning
# the whole virtual desktop.  It paints a registry of "layers" (cursor,
# tooltip, hotkey flash) with antialiased QPainter — crisp at any DPI.
#
# Frosted panels (input box, HUD pill, confirm card, toast) are separate
# acrylic windows; see core/panel.py.
#
# Threading: the Qt event loop owns the main thread.  Worker threads must
# marshal work via run_on_main(fn, *args), which hops onto the GUI thread
# through a queued signal.

import ctypes
import functools
import threading
from typing import Callable, Optional

from PySide6.QtCore import Qt, QObject, QTimer, Signal
from PySide6.QtGui import QPainter, QColor, QFont, QPen, QBrush, QPainterPath
from PySide6.QtWidgets import QApplication, QWidget

import config
from core.panel import AcrylicPanel, TEXT, ACCENT

SM_XVIRTUALSCREEN  = 76
SM_YVIRTUALSCREEN  = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79


def _virtual_screen() -> tuple[int, int, int, int]:
    u = ctypes.windll.user32
    return (
        u.GetSystemMetrics(SM_XVIRTUALSCREEN),
        u.GetSystemMetrics(SM_YVIRTUALSCREEN),
        u.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        u.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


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
        super().__init__(radius=22)
        self._message = message
        self._color   = _qcolor(color)
        self.resize(480, 48)

    def paint_content(self, p: QPainter):
        h = self.height()
        # accent dot
        p.setBrush(QBrush(self._color))
        p.setPen(Qt.NoPen)
        p.drawEllipse(18, h // 2 - 5, 10, 10)
        # text
        p.setPen(QPen(TEXT))
        f = QFont("Segoe UI", 11)
        p.setFont(f)
        p.drawText(40, 0, self.width() - 52, h,
                   Qt.AlignVCenter | Qt.AlignLeft, self._message)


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
        u = ctypes.windll.user32
        sw = u.GetSystemMetrics(0)
        x  = sw - 40
        y  = 40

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
        u = ctypes.windll.user32
        sw = u.GetSystemMetrics(0)
        sh = u.GetSystemMetrics(1)
        t = _ToastPanel(message, color)
        t.move(sw // 2 - t.width() // 2, sh - 96)
        t.show()
        self._toast = t
        QTimer.singleShot(duration_ms, t.close)
