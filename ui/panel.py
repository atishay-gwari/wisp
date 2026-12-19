# ui/panel.py — design tokens, text helpers and the base class for floating cards.
# Used by: ui/confirm_dialog.py, ui/input_dialog.py, ui/loading.py, ui/overlay.py, ui/tooltip.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

# A frameless, always-on-top window that paints its own semi-transparent
# rounded-rect background.  We deliberately do NOT use the Windows acrylic
# API: it composites blur over the full rectangular HWND and is not clipped
# by Qt's rounded mask, which leaves a black rectangle behind the rounded
# corners.  Painting our own fill on a transparent window gives clean,
# artifact-free rounded corners on every Windows build.
#
# The window is SHADOW_MARGIN px larger than the visible card on every side;
# a soft drop shadow is painted into that transparent margin.  Subclasses
# size the card with set_card_size() and draw in card coordinates
# (paint_content is translated to the card's top-left, clipped to its shape).

import sys

from PySide6.QtCore import Qt, QRectF, QPointF
from PySide6.QtGui import (QPainter, QPainterPath, QColor, QPen, QFont,
                           QFontDatabase, QFontMetrics)
from PySide6.QtWidgets import QWidget

import config

# ---- colour tokens (dark glass card) ------------------------------------
FILL        = QColor(24, 24, 27, 232)   # translucent near-black card
BORDER      = QColor(255, 255, 255, 30)
TEXT        = QColor(255, 255, 255, 235)
TEXT_DIM    = QColor(235, 235, 240, 140)
TEXT_FAINT  = QColor(235, 235, 240, 95)
ACCENT      = QColor(10, 132, 255)      # macOS blue
WARN        = QColor(255, 159, 10)      # macOS orange
CHIP_FILL   = QColor(255, 255, 255, 26)
CHIP_BORDER = QColor(255, 255, 255, 40)

# ---- radius / spacing scales --------------------------------------------
R_SM, R_MD, R_LG, R_PILL = 6, 12, 16, 22
S1, S2, S3, S4, S5 = 4, 8, 12, 16, 20
SHADOW_MARGIN = 14

# ---- typography ----------------------------------------------------------
_family_cache: str | None = None


def ui_family() -> str:
    """Windows 11 system font ("Segoe UI Variable Text") when installed, else config.UI_FONT."""
    global _family_cache
    if _family_cache is None:
        fam = config.UI_FONT
        if sys.platform == "win32":
            try:
                have = set(QFontDatabase.families())
                for cand in ("Segoe UI Variable Text", "Segoe UI Variable Display"):
                    if cand in have:
                        fam = cand
                        break
            except Exception:
                pass
        _family_cache = fam
    return _family_cache


def font(size: int, weight=QFont.Normal) -> QFont:
    """Card font: `size` in logical pixels, weight a QFont.Weight."""
    f = QFont(ui_family())
    f.setPixelSize(size)
    f.setWeight(weight)
    return f


# ---- pure text-fitting helpers -------------------------------------------
def fit_width(content_w: float, lo: int, hi: int) -> int:
    """Clamp a measured content width into [lo, hi]."""
    return int(max(lo, min(hi, content_w)))


def elide(text: str, fm: QFontMetrics, width: float) -> str:
    return fm.elidedText(text, Qt.ElideRight, int(max(width, 1)))


def wrap_lines(text: str, fm: QFontMetrics, width: float, max_lines: int) -> list[str]:
    """Greedy word-wrap to `width`, at most `max_lines`; the last line is elided."""
    words = (text or "").split()
    if not words:
        return []
    lines: list[str] = []
    cur = ""
    for w in words:
        trial = w if not cur else cur + " " + w
        if fm.horizontalAdvance(trial) <= width:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines - 1] + [" ".join(lines[max_lines - 1:])]
    return [elide(l, fm, width) for l in lines]


# ---- shared painting helpers ---------------------------------------------
def rounded_path(rect: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(rect, radius, radius)
    return path


def paint_shadow(p: QPainter, rect: QRectF, radius: float, spread: int = SHADOW_MARGIN - 2):
    """Soft drop shadow outside `rect` (never under it, so translucent fills stay clean)."""
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    outer = QPainterPath()
    outer.addRect(rect.adjusted(-spread - 4, -spread - 4, spread + 4, spread + 8))
    p.setClipPath(outer.subtracted(rounded_path(rect, radius)))
    p.setPen(Qt.NoPen)
    for i in range(spread, 0, -1):
        a = int(12 * (1 - i / (spread + 1)) ** 2) + 1
        p.setBrush(QColor(0, 0, 0, a))
        r = rect.adjusted(-i, -i, i, i).translated(0, 3)
        p.drawRoundedRect(r, radius + i, radius + i)
    p.restore()


def keycap_width(text: str, fm: QFontMetrics) -> int:
    return fm.horizontalAdvance(text) + 12


def draw_keycap(p: QPainter, x: float, cy: float, text: str, f: QFont) -> float:
    """Draw a small keycap chip with its left edge at x, centred on cy; returns its width."""
    fm = QFontMetrics(f)
    w, h = keycap_width(text, fm), fm.height() + 4
    r = QRectF(x, cy - h / 2, w, h)
    p.save()
    p.setRenderHint(QPainter.Antialiasing, True)
    p.setPen(QPen(CHIP_BORDER, 1))
    p.setBrush(CHIP_FILL)
    p.drawRoundedRect(r.adjusted(.5, .5, -.5, -.5), R_SM - 1, R_SM - 1)
    p.setPen(TEXT_DIM)
    p.setFont(f)
    p.drawText(r, Qt.AlignCenter, text)
    p.restore()
    return w


def draw_hint_row(p: QPainter, x: float, cy: float, items: list[tuple[str, str]], f: QFont,
                  gap: int = S4) -> float:
    """[key] label  [key] label … ; returns the total width drawn."""
    fm = QFontMetrics(f)
    x0 = x
    for key, label in items:
        x += draw_keycap(p, x, cy, key, f) + 5
        p.setPen(TEXT_DIM)
        p.setFont(f)
        p.drawText(QRectF(x, cy - 10, fm.horizontalAdvance(label) + 2, 20),
                   Qt.AlignVCenter | Qt.AlignLeft, label)
        x += fm.horizontalAdvance(label) + gap
    return x - gap - x0


def hint_row_width(items: list[tuple[str, str]], f: QFont, gap: int = S4) -> int:
    fm = QFontMetrics(f)
    return sum(keycap_width(k, fm) + 5 + fm.horizontalAdvance(l) for k, l in items) + gap * (len(items) - 1)


def warning_icon_path(cx: float, cy: float, size: float) -> QPainterPath:
    """Rounded triangle with an exclamation cut-out look (outline + dot) — no font glyph."""
    h = size
    path = QPainterPath()
    path.moveTo(cx, cy - h / 2)
    path.lineTo(cx + h / 2, cy + h / 2 - 1)
    path.lineTo(cx - h / 2, cy + h / 2 - 1)
    path.closeSubpath()
    return path


def sparkle_path(cx: float, cy: float, r: float) -> QPainterPath:
    """Four-point sparkle star."""
    k = r * 0.28
    path = QPainterPath()
    path.moveTo(cx, cy - r)
    path.quadTo(cx + k, cy - k, cx + r, cy)
    path.quadTo(cx + k, cy + k, cx, cy + r)
    path.quadTo(cx - k, cy + k, cx - r, cy)
    path.quadTo(cx - k, cy - k, cx, cy - r)
    return path


class AcrylicPanel(QWidget):
    """A frameless, always-on-top, translucent rounded floating card with a soft shadow."""

    def __init__(self, radius: int = R_LG, activatable: bool = False,
                 tint: int = 0):
        super().__init__(None)
        self._radius = radius
        self._m = SHADOW_MARGIN
        self.border_color = BORDER

        flags = Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool
        self.setWindowFlags(flags)
        self.setAttribute(Qt.WA_TranslucentBackground, True)
        if not activatable:
            self.setAttribute(Qt.WA_ShowWithoutActivating, True)

    # ---- geometry -------------------------------------------------------
    def set_card_size(self, w: int, h: int):
        self.resize(int(w) + 2 * self._m, int(h) + 2 * self._m)

    @property
    def card_w(self) -> int:
        return self.width() - 2 * self._m

    @property
    def card_h(self) -> int:
        return self.height() - 2 * self._m

    def card_rect(self) -> QRectF:
        return QRectF(self._m, self._m, self.card_w, self.card_h)

    # ---- painting -------------------------------------------------------
    def paintEvent(self, e):
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing, True)
        p.setRenderHint(QPainter.TextAntialiasing, True)

        rect = self.card_rect()
        paint_shadow(p, rect, self._radius)

        path = rounded_path(rect.adjusted(0.5, 0.5, -0.5, -0.5), self._radius)
        p.setPen(Qt.NoPen)
        p.setBrush(FILL)
        p.drawPath(path)

        p.save()
        p.setClipPath(path)                       # decorations never poke past the corners
        p.translate(rect.topLeft())
        self.paint_content(p)
        p.restore()

        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(self.border_color, 1))
        p.drawPath(path)

    def paint_content(self, p: QPainter):
        """Override to draw card contents (origin = card top-left, clipped to the card)."""
        pass
