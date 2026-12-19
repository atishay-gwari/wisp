# Offline tests for ui/panel.py text-fitting helpers and card sizing (offscreen Qt).
import os
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication
from PySide6.QtGui import QFontMetrics

from ui import panel

_app = QApplication.instance() or QApplication([])


def test_fit_width_clamps():
    assert panel.fit_width(10, 260, 520) == 260
    assert panel.fit_width(9999, 260, 520) == 520
    assert panel.fit_width(300.7, 260, 520) == 300


def test_wrap_lines_limits_and_elides():
    fm = QFontMetrics(panel.font(13))
    text = "word " * 80
    lines = panel.wrap_lines(text, fm, 200, 2)
    assert len(lines) == 2
    assert lines[-1].endswith("…")
    assert all(fm.horizontalAdvance(l) <= 200 for l in lines)
    assert panel.wrap_lines("", fm, 200, 2) == []
    assert panel.wrap_lines("short", fm, 200, 2) == ["short"]


def test_elide_single_long_word():
    fm = QFontMetrics(panel.font(13))
    out = panel.elide("x" * 200, fm, 100)
    assert out.endswith("…") and fm.horizontalAdvance(out) <= 100


def test_hud_width_adapts():
    from ui.loading import _SpinnerPanel
    s = _SpinnerPanel()
    s.set_status("Hi")
    assert s.card_w == 260
    s.set_status("long status " * 40)
    assert s.card_w == 520
    s.set_step(4)
    assert s.card_w == 520


def test_toast_width_fits():
    from ui.overlay import _ToastPanel
    short = _ToastPanel("Done", "#30D158")
    long = _ToastPanel("very long message " * 40, "#30D158")
    assert short.card_w == 220
    assert 500 < long.card_w <= 560


def test_confirm_height_grows_with_detail():
    from ui.confirm_dialog import _ConfirmPanel
    a = _ConfirmPanel("Click", "")
    b = _ConfirmPanel("Click", "some detail " * 30)
    assert b.card_h > a.card_h


def test_ui_family_has_fallback():
    assert panel.ui_family()
