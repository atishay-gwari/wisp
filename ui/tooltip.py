# ui/tooltip.py — draws the tooltip card shown beside the cursor.
# Used by: executor/runner.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

import time

import config
from core.capture import monitor_rect

_HINT_EVERY_S = 45.0          # re-show the key hint after this long without a tooltip
_last_shown = 0.0


def _wants_hint(show_hint) -> bool:
    """None → auto: only on the first step of a run (no tooltip for a while)."""
    global _last_shown
    now = time.monotonic()
    first = (now - _last_shown) > _HINT_EVERY_S
    _last_shown = now
    return first if show_hint is None else bool(show_hint)


def show_tooltip(overlay, x: float, y: float, label: str, detail: str, show_hint=None):
    """Called from the worker thread: no Qt work here. Fonts are measured and the card is
    laid out inside the paint callback, which runs on the Qt main thread."""
    hint = _wants_hint(show_hint)
    cache: dict = {}

    def _paint(p):
        if not cache:
            cache.update(_layout(x, y, label, detail, hint))
        _draw(p, **cache)

    overlay.set_layer("agent_tip", _paint)


def _layout(x, y, label, detail, hint) -> dict:
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QFont, QFontMetrics
    from ui import panel as ui

    f_label = ui.font(14, QFont.DemiBold)
    f_detail = ui.font(12)
    f_hint = ui.font(11)
    fm_l, fm_d, fm_h = QFontMetrics(f_label), QFontMetrics(f_detail), QFontMetrics(f_hint)

    pad, stripe = ui.S4, 3
    min_w, max_w = 200, 340
    text_w_max = max_w - pad * 2 - stripe
    hint_txt = "F9 pause · Esc cancel" + (" · Safe Mode" if config.SAFE_MODE else "")

    widest = fm_l.horizontalAdvance(label)
    detail_lines = ui.wrap_lines(detail, fm_d, text_w_max, 2) if detail else []
    for l in detail_lines:
        widest = max(widest, fm_d.horizontalAdvance(l))
    if hint:
        widest = max(widest, fm_h.horizontalAdvance(hint_txt))
    bw = ui.fit_width(widest + pad * 2 + stripe, min_w, max_w)
    text_w = bw - pad * 2 - stripe

    lh_l, lh_d, lh_h = fm_l.height() + 2, fm_d.height() + 1, fm_h.height() + 1
    bh = pad * 2 + lh_l + lh_d * len(detail_lines) + (lh_h + 4 if hint else 0)

    # Position card near the cursor (absolute coords); flip left near edge.
    ml, mt, mw, mh = monitor_rect(x, y)          # the monitor the cursor is on
    bx = x + 28
    if bx + bw > ml + mw - 8:
        bx = x - bw - 28
    by = max(mt + 10, min(y - 24, mt + mh - bh - 10))
    return dict(
        rect=QRectF(bx, by, bw, bh), pad=pad, stripe=stripe, text_w=text_w,
        accent=QColor(config.CURSOR_COLOR),
        label_txt=ui.elide(label, fm_l, text_w), detail_lines=detail_lines,
        hint_txt=ui.elide(hint_txt, fm_h, text_w) if hint else "",
        fonts=(f_label, f_detail, f_hint), heights=(lh_l, lh_d, lh_h))


def _draw(p, rect, pad, stripe, text_w, accent, label_txt, detail_lines, hint_txt,
          fonts, heights):
    from PySide6.QtCore import Qt, QRectF
    from ui import panel as ui

    f_label, f_detail, f_hint = fonts
    lh_l, lh_d, lh_h = heights
    bx, by, bh = rect.x(), rect.y(), rect.height()
    ui.paint_shadow(p, rect, ui.R_MD)
    path = ui.rounded_path(rect.adjusted(.5, .5, -.5, -.5), ui.R_MD)
    p.setPen(Qt.NoPen)
    p.setBrush(ui.FILL)
    p.drawPath(path)
    p.save()
    p.setClipPath(path)                       # stripe follows the rounded corners
    p.setBrush(accent)
    p.drawRect(QRectF(bx, by, stripe, bh))
    p.restore()
    p.setBrush(Qt.NoBrush)
    p.setPen(ui.BORDER)
    p.drawPath(path)

    tx, ty = bx + pad + stripe, by + pad
    p.setPen(accent.lighter(125))
    p.setFont(f_label)
    p.drawText(QRectF(tx, ty, text_w, lh_l), Qt.AlignLeft | Qt.AlignVCenter, label_txt)
    ty += lh_l
    p.setPen(ui.TEXT)
    p.setFont(f_detail)
    for line in detail_lines:
        p.drawText(QRectF(tx, ty, text_w, lh_d), Qt.AlignLeft | Qt.AlignVCenter, line)
        ty += lh_d
    if hint_txt:
        p.setPen(ui.TEXT_FAINT)
        p.setFont(f_hint)
        p.drawText(QRectF(tx, ty + 4, text_w, lh_h), Qt.AlignLeft | Qt.AlignVCenter, hint_txt)


def hide_tooltip(overlay):
    overlay.remove_layer("agent_tip")
