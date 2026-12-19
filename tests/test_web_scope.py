"""Offline tests: window-scoped snapshots, deep web reads, wheel scrolling, reason guard, graceful stop."""
import threading
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

import config
from a11y import client as C, provider as P
from a11y.client import A11yError
from a11y.tree import Element, Snapshot, to_rows
from core import control
from executor import dispatch as D, guards, observer as O
from wisp_platform import windows


def tree(n, app="brave.exe"):
    kids = [{"ref_id": f"@s:e{i}", "role": "link", "name": f"L{i}",
             "bounds": {"x": 0, "y": i * 20, "width": 50, "height": 10}} for i in range(n)]
    return {"app": app, "window": {"title": "T"}, "complete": True, "snapshot_id": "s",
            "tree": {"role": "window", "children": kids}}


class Fake:
    def __init__(self, script):
        self.script, self.calls = list(script), []

    def snapshot(self, app=None, include_bounds=True, **kw):
        self.calls.append((app, kw))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def close(self):
        pass


def prov(*items):
    f = Fake(items)
    return P.AgentDesktopProvider(lambda: f), f


# ---- A: window scoping ----

def test_window_id_used_alone_and_no_second_call():
    p, f = prov(tree(8))
    snap = p.snapshot("brave.exe", window_id="w-5")
    assert f.calls == [(None, {"window_id": "w-5"})] and len(snap.elements) == 8


def test_scoped_failure_falls_back_to_unscoped():
    p, f = prov(A11yError("WINDOW_NOT_FOUND", "gone"), tree(8))
    assert len(p.snapshot(None, window_id="w-5").elements) == 8
    assert f.calls[1] == (None, {})


def test_thin_scoped_snapshot_keeps_fuller_unscoped(monkeypatch):
    p, f = prov(tree(2), tree(9))
    assert len(p.snapshot(None, window_id="w-5").elements) == 9
    p, f = prov(tree(3), tree(1))      # unscoped is thinner: keep the scoped one
    assert len(p.snapshot(None, window_id="w-5").elements) == 3


def test_ambiguous_app_picks_foreground_candidate():
    err = A11yError("AMBIGUOUS_TARGET", "more than one", {"details": {"candidates": [
        {"id": "w-1"}, {"id": "w-7"}]}})
    nf = A11yError("WINDOW_NOT_FOUND", "x")
    p, f = prov(nf, nf, err, tree(8))      # scoped fails, unscoped fails, by-app is ambiguous
    snap = p.snapshot("brave.exe", window_id="w-7")
    assert len(snap.elements) == 8 and f.calls[-1] == (None, {"window_id": "w-7"})


def test_pick_candidate_variants():
    e = A11yError("AMBIGUOUS_TARGET", "", {"candidates": [{"id": "w-1"}, {"id": "w-2", "is_focused": True}]})
    assert P.pick_candidate(e, "w-1") == "w-1"
    assert P.pick_candidate(e, None) == "w-2"
    assert P.pick_candidate(A11yError("AMBIGUOUS_TARGET", ""), "w-1") is None


def test_mcp_snapshot_sends_window_id_not_app(monkeypatch):
    sent = {}
    c = C.McpClient.__new__(C.McpClient)
    c._timeout = 30.0
    c.call_tool = lambda name, args=None, timeout=None: sent.update(args=args, timeout=timeout) or {}
    c.snapshot(app="brave.exe", window_id="w-9", max_depth=30, timeout_ms=8000)
    assert sent["args"]["window_id"] == "w-9" and "app" not in sent["args"]
    assert sent["args"]["max_depth"] == 30 and sent["args"]["timeout_ms"] == 8000
    assert sent["timeout"] >= 13


def test_wipe_removes_bookkeeping_files(tmp_path):
    base = tmp_path / "a" / "wisp-a11y"
    (base / "snapshots").mkdir(parents=True)
    (base / "latest_snapshot_id").write_text("x")
    (base / "refstore.lock").write_text("")
    C.wipe_snapshots(str(base))
    assert not (base / "snapshots").exists() and not (base / "latest_snapshot_id").exists() \
        and not (base / "refstore.lock").exists()


# ---- B: deep web read ----

def test_deep_kwargs_use_web_depth_and_deadline(monkeypatch):
    monkeypatch.setattr(config, "A11Y_MAX_DEPTH", None)
    assert P.AgentDesktopProvider._snap_kwargs() == {}
    kw = P.AgentDesktopProvider._snap_kwargs(deep=True)
    assert kw["max_depth"] == config.A11Y_WEB_MAX_DEPTH == 30
    assert kw["timeout_ms"] == config.A11Y_WEB_OBSERVE_MS


def test_deep_flag_reaches_client():
    p, f = prov(tree(8))
    p.snapshot(None, deep=True)
    assert f.calls[0][1]["max_depth"] == 30


def test_browser_process_detection():
    assert windows.is_browser_process("brave.exe") and windows.is_browser_process("msedge")
    assert not windows.is_browser_process("Code.exe") and not windows.is_browser_process("searchhost.exe")


class RecProv:
    def __init__(self):
        self.calls = []

    def snapshot(self, app_hint=None, **kw):
        self.calls.append((app_hint, kw))
        return Snapshot(elements=[Element("e1", "r", "link", "x", None, [], (0, 0, 5, 5), 0)] * 1)


def _obs(monkeypatch, proc, handle=131298):
    monkeypatch.setattr(O.plat, "foreground_app", lambda: NS(process_name=proc, title="t", handle=handle))
    monkeypatch.setattr(O, "_capture", NS(needs_recapture=lambda: False,
                                          capture_screen=lambda: (None, "S", (1, 1)),
                                          coord_space=NS(img_w=1, img_h=1)))
    return O.Observer(RecProv())


def test_observer_scopes_to_foreground_browser(monkeypatch):
    ob = _obs(monkeypatch, "brave.exe")
    out = ob.observe("brave.exe")
    assert ob._provider.calls[0] == ("brave.exe", {"window_id": "w-131298", "deep": True})
    assert out["snapshot"].web and out["snapshot"].window_id == "w-131298"


def test_observer_default_depth_for_other_apps(monkeypatch):
    ob = _obs(monkeypatch, "code.exe")
    ob.observe("code.exe")
    assert ob._provider.calls[0][1] == {"window_id": "w-131298"}


def test_observer_does_not_scope_when_hint_differs_from_foreground(monkeypatch):
    ob = _obs(monkeypatch, "code.exe")
    ob.observe("calculatorapp.exe")
    assert ob._provider.calls[0][1] == {}


def test_stale_retry_reuses_scope():
    from a11y import act
    s = Snapshot(elements=[], app="brave.exe", window_id="w-3", web=True)
    assert act._rescope(s) == {"window_id": "w-3", "deep": True}
    assert act._rescope(Snapshot()) == {}


def _web_snap(n_links, n_groups=0):
    els = [Element("e1", "r", "document", "page", None, [], (0, 100, 1000, 800), 0),
           Element("e2", "r", "textfield", "Address", None, [], (100, 10, 500, 30), 1)]
    for i in range(n_groups):
        els.append(Element(f"e{len(els)+1}", "r", "group", f"G{i}", None, [], (10, 200, 50, 10), len(els)))
    for i in range(n_links):
        els.append(Element(f"e{len(els)+1}", "r", "link", f"Result {i}", None, [], (10, 300, 50, 10), len(els)))
    return Snapshot(elements=els, app="brave.exe", title="t", web=True)


def test_web_rows_prioritise_links_over_groups_and_keep_address_bar(monkeypatch):
    monkeypatch.setattr(config, "A11Y_WEB_MAX_ROWS", 20)
    out = to_rows(_web_snap(15, n_groups=40))
    assert '"Address"' in out and out.count(" link ") == 15 and "more list items not shown" in out
    assert len(out.splitlines()) <= 22


def test_web_rows_default_cap_is_higher_than_normal():
    assert config.A11Y_WEB_MAX_ROWS > config.A11Y_MAX_ROWS


# ---- C: scroll ----

def test_windows_wheel_notch_is_120():
    assert windows.wheel_delta(3) == 360


def test_scroll_sends_wheel_units(monkeypatch):
    from tools import actions
    calls = []
    monkeypatch.setattr(actions.pyautogui, "scroll", lambda n, x=None, y=None: calls.append((n, x, y)))
    monkeypatch.setattr(actions.plat, "wheel_delta", lambda n: n * 120)
    actions.scroll(10, 20, "down", 3)
    actions.scroll(10, 20, "up", 0)
    assert calls == [(-360, 10, 20), (120, 10, 20)]


def test_dispatch_scroll_at_element_centre(monkeypatch):
    sc = MagicMock(return_value={"ok": True})
    monkeypatch.setattr(D.t_actions, "scroll", sc)
    el = Element("e4", "r", "link", "x", None, [], (100, 200, 40, 20), 3)
    obs = NS(element=lambda i: el if i == "e4" else None)
    assert D.dispatch("scroll", {"id": "e4", "direction": "down", "amount": 5}, obs, "")["ok"]
    sc.assert_called_with(120, 210, "down", 5)
    assert D.dispatch("scroll", {"id": "e9"}, obs, "")["ok"] is False


def test_dispatch_scroll_without_coords_uses_window_centre(monkeypatch):
    sc = MagicMock(return_value={"ok": True})
    monkeypatch.setattr(D.t_actions, "scroll", sc)
    monkeypatch.setattr(D.plat, "foreground_app", lambda: NS(handle=7, process_name="brave.exe"))
    monkeypatch.setattr(D.plat, "window_rect", lambda h: (0, 100, 1000, 900))
    monkeypatch.setattr(D.plat, "is_elevated", lambda h: False)
    D.dispatch("scroll", {"direction": "down"}, None, "")
    sc.assert_called_with(500, 500, "down", 3)
    monkeypatch.setattr(D.plat, "window_rect", lambda h: None)
    assert D.dispatch("scroll", {}, None, "")["ok"] is False


def test_headless_scroll_first_when_enabled(monkeypatch):
    sc = MagicMock(return_value={"ok": True})
    monkeypatch.setattr(D.t_actions, "scroll", sc)
    monkeypatch.setattr(config, "A11Y_HEADLESS_SCROLL", True)
    el = Element("e1", "r", "link", "x", None, [], (0, 0, 10, 10), 0)
    obs = NS(element=lambda i: el, scroll=lambda *a: {"ok": True, "method": "headless"})
    assert D.dispatch("scroll", {"id": "e1"}, obs, "")["method"] == "headless"
    sc.assert_not_called()
    obs.scroll = lambda *a: {"ok": False}
    D.dispatch("scroll", {"id": "e1"}, obs, "")
    sc.assert_called_once()


# ---- D: reason / target consistency ----

def _el(name, role="link"):
    return Element("e7", "r", role, name, None, [], (0, 0, 5, 5), 6)


def test_reason_naming_other_element_is_refused():
    msg = guards.reason_mismatch(_el("Skip to main content"),
                                 "Click the link 'Attention Is All You Need'", "Skip to main content")
    assert msg == ('refused: your reason names "Attention Is All You Need" but e7 is link '
                   '"Skip to main content". Use the id whose name is "Attention Is All You Need" '
                   'or find_elements("Attention Is All You Need").')


@pytest.mark.parametrize("reason", [
    "Click 'Skip to main content'", 'Open "Skip to main"', "Open \u201cSkip to main content\u201d",
    "no quotes at all", "the 'ok' button", "it's the user's choice",
    "Click 'Foo bar' or 'Skip to main content'"])
def test_reason_ok_cases(reason):
    assert guards.reason_mismatch(_el("Skip to main content"), reason, "") is None


def test_reason_matching_declared_target_is_ok():
    assert guards.reason_mismatch(_el("Search"), "open 'Transformers explained'", "Transformers explained") is None


def test_reason_guard_ignores_unnamed_and_missing():
    assert guards.reason_mismatch(_el(""), "click 'Something else'", "") is None
    assert guards.reason_mismatch(None, "click 'Something else'") is None


# ---- E: graceful stop ----

def test_graceful_stop_orders_cancel_join_close_ui():
    order = []
    gate = threading.Event()

    def work():
        gate.wait(2)
        order.append("worker-done")

    t = threading.Thread(target=work)
    t.start()

    def cancel():
        order.append("cancel")
        gate.set()

    ok = control.graceful_stop(cancel, t, lambda: order.append("close"), lambda: order.append("ui"))
    assert ok and order == ["cancel", "worker-done", "close", "ui"]


def test_graceful_stop_bounded_wait_and_survives_errors():
    block = threading.Event()
    t = threading.Thread(target=lambda: block.wait(5), daemon=True)
    t.start()
    order = []

    def boom():
        raise RuntimeError("x")

    ok = control.graceful_stop(boom, t, lambda: order.append("close"), lambda: order.append("ui"),
                               wait_sec=0.05)
    block.set()
    assert ok is False and order == ["close", "ui"]
    assert control.graceful_stop(lambda: None, None, lambda: None, lambda: None) is True
