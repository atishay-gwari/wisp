# ui/tooltip.py — draws the tooltip card shown beside the cursor.
# Used by: executor/runner.py.
# Rule: touch Qt objects only on the main thread (overlay.run_on_main).

import config
from core.capture import monitor_rect


def show_tooltip(overlay, x: float, y: float, label: str, detail: str):
    from PySide6.QtCore import Qt, QRectF
    from PySide6.QtGui import QPainter, QColor, QPen, QFont

    lines = [("acc", label)]
    if detail:
        lines.append(("fg", detail))
    lines.append(("hint", "F9 pause · esc cancel" + ("  · safe mode" if config.SAFE_MODE else "")))

    bw = 280
    lh = {"acc": 22, "fg": 19, "hint": 15}
    pad = 14
    bh = pad * 2 + sum(lh[k] for k, _ in lines)

    # Position card near the cursor (absolute coords); flip left near edge.
    ml, mt, mw, mh = monitor_rect(x, y)          # the monitor the cursor is on
    bx = x + 28
    if bx + bw > ml + mw:
        bx = x - bw - 28
    by = max(mt + 10, min(y - 24, mt + mh - bh - 10))

    def _paint(p: QPainter):
        # shadow
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(0, 0, 0, 120))
        p.drawRoundedRect(QRectF(bx + 2, by + 3, bw, bh), 12, 12)
        # card
        p.setBrush(QColor(20, 20, 22, 240))
        p.setPen(QPen(QColor(255, 255, 255, 36), 1))
        p.drawRoundedRect(QRectF(bx, by, bw, bh), 12, 12)
        # accent bar
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(config.CURSOR_COLOR))
        p.drawRoundedRect(QRectF(bx + 12, by, bw - 24, 3), 1.5, 1.5)

        ty = by + pad
        for kind, text in lines:
            if kind == "acc":
                p.setPen(QPen(QColor(config.CURSOR_COLOR)))
                p.setFont(QFont(config.UI_FONT, 11, QFont.Bold))
            elif kind == "fg":
                p.setPen(QPen(QColor(255, 255, 255, 235)))
                p.setFont(QFont(config.UI_FONT, 10))
            else:
                p.setPen(QPen(QColor(160, 160, 168)))
                p.setFont(QFont(config.UI_FONT, 9))
            p.drawText(QRectF(bx + pad, ty, bw - pad * 2, lh[kind]),
                       Qt.AlignLeft | Qt.AlignVCenter, text)
            ty += lh[kind]

    overlay.set_layer("agent_tip", _paint)


def hide_tooltip(overlay):
    overlay.remove_layer("agent_tip")
