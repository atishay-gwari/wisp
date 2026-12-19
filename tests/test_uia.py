"""Offline tests for tools/uia.py — no real windows, no COM."""
import sys
from types import SimpleNamespace as NS

import pytest

if sys.platform != "win32":      # tools/uia.py imports pywin32 at module level
    pytest.skip("Windows-only: tools/uia.py needs pywin32", allow_module_level=True)

import config
import tools.uia as uia


def row(name="", type="Button", l=0, t=0, r=10, b=10, value="", offscreen=False):
    return {"name": name, "type": type, "left": l, "top": t,
            "right": r, "bottom": b, "value": value, "offscreen": offscreen}


@pytest.fixture
def rows(monkeypatch):
    holder = {"rows": []}
    monkeypatch.setattr(uia, "_focused_hwnd", lambda: 42)
    monkeypatch.setattr(uia, "_collect", lambda hwnd, want: holder["rows"])
    return holder


# ---- get_ui_controls ---------------------------------------------------

def test_controls_basic_centre_and_types(rows):
    rows["rows"] = [row("Save", "Button", 10, 20, 30, 60)]
    assert uia.get_ui_controls() == {
        "ok": True, "controls": [{"name": "Save", "type": "Button", "x": 20, "y": 40}]}


def test_controls_skip_zero_size_and_unwanted_and_unnamed(rows):
    rows["rows"] = [row("A", r=0), row("B", b=0), row("C", "Text"),
                    row("", "Button"), row("D")]
    assert [c["name"] for c in uia.get_ui_controls()["controls"]] == ["D"]


def test_controls_synth_names(rows):
    rows["rows"] = [row("", "Edit", value="hello"), row("", "ComboBox"),
                    row("", "Edit", value="")]
    names = [c["name"] for c in uia.get_ui_controls()["controls"]]
    assert names == ["(text field: hello)", "(text field)", "(text field)"]


def test_controls_filter_case_insensitive(rows):
    rows["rows"] = [row("Save As"), row("Cancel"), row("", "Edit", value="SAVEd")]
    got = [c["name"] for c in uia.get_ui_controls("save")["controls"]]
    assert got == ["Save As", "(text field: SAVEd)"]


def test_controls_cap_80(rows):
    rows["rows"] = [row(f"b{i}") for i in range(200)]
    assert len(uia.get_ui_controls()["controls"]) == 80


def test_controls_partial_flag_propagates(rows):
    r = uia._Rows([row("x")])
    r.partial = True
    rows["rows"] = r
    assert uia.get_ui_controls()["partial"] is True


def test_controls_error(monkeypatch):
    monkeypatch.setattr(uia, "_focused_hwnd", lambda: 1)
    def boom(h, w): raise RuntimeError("nope")
    monkeypatch.setattr(uia, "_collect", boom)
    assert uia.get_ui_controls() == {"ok": False, "error": "nope", "controls": []}


# ---- find_element ------------------------------------------------------

def test_find_first_substring_in_tree_order(rows):
    rows["rows"] = [row("Open"), row("File menu", l=0, r=20), row("Profile")]
    res = uia.find_element("FILE")
    assert res == {"found": True, "x": 10, "y": 5, "name": "File menu", "type": "Button"}


def test_find_skips_unnamed_and_zero_size(rows):
    rows["rows"] = [row("", "Edit"), row("File", r=0), row("Files", l=2, r=4)]
    assert uia.find_element("File")["name"] == "Files"


def test_find_grounding_skips_rejected(rows, monkeypatch):
    rows["rows"] = [row("Save", l=0, r=10), row("Save", l=100, r=110)]
    monkeypatch.setattr(config, "GROUNDING_VERIFY", True)
    monkeypatch.setattr(uia, "_verify_at", lambda x, y, t, s: x > 50)
    assert uia.find_element("Save", "SHOT")["x"] == 105


def test_find_no_grounding_without_screenshot(rows, monkeypatch):
    rows["rows"] = [row("Save")]
    monkeypatch.setattr(config, "GROUNDING_VERIFY", True)
    monkeypatch.setattr(uia, "_verify_at", lambda *a: pytest.fail("called"))
    assert uia.find_element("Save")["found"] is True


def test_find_fuzzy_fallback(rows):
    rows["rows"] = [row("Settings"), row("Zebra")]
    res = uia.find_element("Setings")
    assert res["found"] and res["fuzzy"] and res["name"] == "Settings"
    assert res["note"] == "No exact match for 'Setings'; closest is 'Settings'"


def test_find_not_found(rows):
    rows["rows"] = [row("Zebra")]
    assert uia.find_element("Qqqq") == {
        "found": False, "message": "No element matching 'Qqqq' found"}


def test_find_exception(monkeypatch):
    monkeypatch.setattr(uia, "_focused_hwnd", lambda: 1)
    def boom(h, w): raise ValueError("bad")
    monkeypatch.setattr(uia, "_collect", boom)
    assert uia.find_element("x") == {"found": False, "error": "bad"}


# ---- per-HWND handle caching ------------------------------------------

def test_root_reused_per_hwnd(monkeypatch):
    calls = []
    iuia = NS(ElementFromHandle=lambda h: calls.append(h) or NS(h=h))
    monkeypatch.setattr(uia, "_get_fast_ctx", lambda: (iuia, None, {}, {}))
    monkeypatch.setattr(uia, "_root_hwnd", 0)
    monkeypatch.setattr(uia, "_root_elem", None)
    a = uia._get_root(7)
    assert uia._get_root(7) is a
    b = uia._get_root(8)
    assert b is not a and calls == [7, 8]


def test_wrapper_reused_per_hwnd(monkeypatch):
    calls = []
    monkeypatch.setattr(uia, "_wrap", lambda h: calls.append(h) or NS(h=h))
    monkeypatch.setattr(uia, "_cached_hwnd", 0)
    monkeypatch.setattr(uia, "_cached_win", None)
    a = uia._focused_window(5)
    assert uia._focused_window(5) is a
    assert uia._focused_window(6) is not a
    assert calls == [5, 6]


def test_no_element_data_cached_between_calls(monkeypatch):
    seq = [[row("A", r=10)], [row("A", r=100)]]
    monkeypatch.setattr(uia, "_focused_hwnd", lambda: 1)
    monkeypatch.setattr(uia, "_collect", lambda h, w: seq.pop(0))
    assert uia.find_element("A")["x"] == 5
    assert uia.find_element("A")["x"] == 50


# ---- fast → slow fallback ---------------------------------------------

def test_stale_root_retried_on_fast_path(monkeypatch):
    calls = []
    class Arr:
        Length = 0
    def make(h):
        calls.append(h)
        n = len(calls)
        def find(*a):
            if n == 1:
                raise OSError("stale")
            return Arr()
        return NS(FindAllBuildCache=find)
    iuia = NS(ElementFromHandle=make, CreateTrueCondition=lambda: "c")
    monkeypatch.setattr(uia, "_get_fast_ctx", lambda: (iuia, None, {}, {}))
    monkeypatch.setattr(uia, "_root_hwnd", 0)
    monkeypatch.setattr(uia, "_root_elem", None)
    monkeypatch.setattr(uia, "_collect_slow", lambda h, w: pytest.fail("slow used"))
    assert uia._collect(9, None) == []
    assert calls == [9, 9]


def test_wrapper_build_failure_retried(monkeypatch):
    n = {"c": 0}
    def wrap(h):
        n["c"] += 1
        if n["c"] == 1:
            raise OSError("x")
        return NS(h=h)
    monkeypatch.setattr(uia, "_wrap", wrap)
    monkeypatch.setattr(uia, "_cached_hwnd", 0)
    monkeypatch.setattr(uia, "_cached_win", None)
    assert uia._focused_window(3).h == 3


def test_find_skips_offscreen_incl_fuzzy(rows):
    rows["rows"] = [row("File", l=-300, r=-290, offscreen=True), row("Files", l=0, r=20)]
    assert uia.find_element("File")["name"] == "Files"
    rows["rows"] = [row("Settings", offscreen=True)]
    assert uia.find_element("Setings")["found"] is False


def test_controls_skip_offscreen(rows):
    rows["rows"] = [row("A", offscreen=True), row("", "Edit", offscreen=True), row("B")]
    assert [c["name"] for c in uia.get_ui_controls()["controls"]] == ["B"]


def test_fast_failure_uses_slow(monkeypatch):
    def fast(h, w): raise OSError("com")
    slow_rows = uia._Rows([row("S")])
    monkeypatch.setattr(uia, "_collect_fast", fast)
    monkeypatch.setattr(uia, "_collect_slow", lambda h, w: slow_rows)
    assert uia._collect(1, None) is slow_rows


def test_fast_success_skips_slow(monkeypatch):
    monkeypatch.setattr(uia, "_collect_fast", lambda h, w: uia._Rows([row("F")]))
    monkeypatch.setattr(uia, "_collect_slow", lambda h, w: pytest.fail("slow used"))
    assert uia._collect(1, None)[0]["name"] == "F"


# ---- slow-path caps ----------------------------------------------------

def _info(name="n", ctype="Button"):
    return NS(name=name, control_type=ctype,
              rectangle=NS(left=0, top=0, right=4, bottom=4))


def test_slow_time_budget(monkeypatch):
    clock = {"t": 0.0}
    monkeypatch.setattr(uia.time, "perf_counter", lambda: clock["t"])
    monkeypatch.setattr(config, "UIA_TIME_BUDGET_SEC", 2.0, raising=False)
    monkeypatch.setattr(config, "UIA_MAX_NODES", 10**6, raising=False)

    def gen(h):
        for i in range(100):
            clock["t"] += 0.5
            yield _info(f"n{i}")
    monkeypatch.setattr(uia, "_iter_slow", gen)
    out = uia._collect_slow(1, None)
    assert out.partial is True and 0 < len(out) < 100


def test_slow_node_cap(monkeypatch):
    monkeypatch.setattr(uia.time, "perf_counter", lambda: 0.0)
    monkeypatch.setattr(config, "UIA_MAX_NODES", 5, raising=False)
    monkeypatch.setattr(uia, "_iter_slow", lambda h: (_info(f"n{i}") for i in range(50)))
    out = uia._collect_slow(1, None)
    assert out.partial is True and len(out) == 5


def test_slow_not_partial_when_under_caps(monkeypatch):
    monkeypatch.setattr(uia.time, "perf_counter", lambda: 0.0)
    monkeypatch.setattr(uia, "_iter_slow", lambda h: iter([_info("a"), _info("b", "Text")]))
    out = uia._collect_slow(1, {"Button"})
    assert out.partial is False and [r["name"] for r in out] == ["a"]


# ---- config ------------------------------------------------------------

def test_config_defaults():
    assert config.UIA_TIME_BUDGET_SEC == 2.0
    assert config.UIA_MAX_NODES == 3000


def test_key_settle_sec_present():
    assert config.KEY_SETTLE_SEC == 0.1
