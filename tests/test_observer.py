from types import SimpleNamespace as NS

import pytest

import config
from a11y.tree import Element, Snapshot
from executor import observer as O


def snap(n, complete=True):
    els = [Element(id=f"e{i + 1}", ref=f"r{i}", role="button", name=f"B{i}", value=None,
                   states=[], bounds=(10, 10 * i, 20, 10), index=i) for i in range(n)]
    return Snapshot(elements=els, app="a.exe", title="T", complete=complete)


class Prov:
    def __init__(self, s=None, err=None):
        self.s, self.err, self.hints, self.acts = s, err, [], []

    def snapshot(self, app_hint=None):
        self.hints.append(app_hint)
        if self.err:
            raise self.err
        return self.s

    def act(self, element, action, text=None):
        self.acts.append((element.id, action, text))
        return {"ok": True}


@pytest.fixture
def shots(monkeypatch):
    calls = []

    def fake():
        calls.append(1)
        return None, "SHOT", (640, 360)
    monkeypatch.setattr(O._capture, "capture_screen", fake)
    return calls


def test_complete_tree_no_image(shots):
    r = O.Observer(Prov(snap(8))).observe("a.exe")
    assert r["image_b64"] is None and not shots
    assert "e1 button" in r["text"] and r["snapshot"] is not None


def test_thin_tree_gets_image(shots):
    r = O.Observer(Prov(snap(config.A11Y_THIN_TREE - 1))).observe()
    assert r["image_b64"] == "SHOT" and r["image_size"] == (640, 360)


def test_failed_snapshot_gets_image_and_clears_current(shots):
    ob = O.Observer(Prov(snap(8)))
    ob.observe()
    ob._provider = Prov(err=RuntimeError("boom"))
    r = ob.observe()
    assert r["image_b64"] == "SHOT" and r["snapshot"] is None
    assert "unavailable" in r["text"]
    assert ob.target_point("e1") is None


def test_partial_tree_under_20_gets_image(shots):
    assert O.Observer(Prov(snap(10, complete=False))).observe()["image_b64"] == "SHOT"
    assert O.Observer(Prov(snap(25, complete=False))).observe()["image_b64"] is None


def test_passed_image_not_recaptured(shots, restore_coord_space):
    restore_coord_space.img_w, restore_coord_space.img_h = 800, 450
    r = O.Observer(Prov(snap(1))).observe(None, "GIVEN")
    assert r["image_b64"] == "GIVEN" and r["image_size"] == (800, 450) and not shots


def test_perform_stores_new_snapshot(monkeypatch):
    ob = O.Observer(Prov(snap(8)))
    ob.observe()
    new = snap(3)
    seen = {}

    def fake_perform(provider, snapshot, eid, action, text=None, **kw):
        seen["args"] = (eid, action, text)
        return {"ok": True}, new
    monkeypatch.setattr("a11y.act.perform", fake_perform)
    assert ob.perform("e2", "type", "hi") == {"ok": True}
    assert seen["args"] == ("e2", "type", "hi") and ob.snapshot is new


def test_perform_real_act_headless():
    p = Prov(snap(8))
    ob = O.Observer(p)
    ob.observe()
    res = ob.perform("e2", "click")
    assert res["ok"] and p.acts == [("e2", "click", None)]


def test_target_point_find_and_label():
    ob = O.Observer(Prov(snap(8)))
    ob.observe()
    assert ob.target_point("e2") == (20, 15)
    assert ob.target_point("e99") is None
    assert ob.label("e1") == 'e1 button "B0"'
    assert len(ob.find("B")) == 8
    assert ob.find("B3") == ['e4 button "B3"']


# ---- settle ----

class SeqProv:
    """Returns the given snapshots in order, repeating the last one."""
    def __init__(self, snaps):
        self.snaps, self.n = list(snaps), 0

    def snapshot(self, app_hint=None):
        s = self.snaps[min(self.n, len(self.snaps) - 1)]
        self.n += 1
        return s


@pytest.fixture
def clock(monkeypatch):
    t = [0.0]
    sleeps = []

    def sleep(s):
        sleeps.append(s)
        t[0] += s
    monkeypatch.setattr(O, "time", NS(monotonic=lambda: t[0], sleep=sleep))
    return sleeps


def named(app, title, n=8):
    s = snap(n)
    s.app, s.title = app, title
    return s


def test_signature_ignores_bounds_and_rows_past_30():
    a, b = snap(40), snap(40)
    for e in b.elements:
        e.bounds = (1, 2, 3, 4)
    b.elements[35].name = "different"            # beyond the first 30 rows
    assert O.snapshot_signature(a) == O.snapshot_signature(b)
    b.elements[5].name = "different"
    assert O.snapshot_signature(a) != O.snapshot_signature(b)
    assert O.snapshot_signature(snap(8)) != O.snapshot_signature(snap(9))
    assert O.snapshot_signature(None) is None
    assert O.snapshot_signature(named("a", "x")) != O.snapshot_signature(named("a", "y"))


def test_settle_polls_until_changed(shots, clock):
    old, new = named("a.exe", "Start"), named("notepad.exe", "Untitled")
    ob = O.Observer(Prov(old))
    ob.observe()
    ob._provider = SeqProv([old, old, new])
    r = ob.observe(settle=True)
    assert r["snapshot"] is new and len(clock) == 2
    assert clock == [config.A11Y_SETTLE_POLL_SEC] * 2


def test_settle_stops_at_max(shots, clock):
    old = named("a.exe", "Start")
    ob = O.Observer(Prov(old))
    ob.observe()
    r = ob.observe(settle=True)
    assert r["snapshot"] is old
    assert sum(clock) == pytest.approx(config.A11Y_SETTLE_MAX_SEC)


def test_settle_stops_when_cancelled(shots, clock):
    old = named("a.exe", "Start")
    ob = O.Observer(Prov(old))
    ob.observe()
    ob.observe(settle=True, is_cancelled=lambda: True)
    assert clock == []


def test_no_polling_without_settle(shots, clock):
    old = named("a.exe", "Start")
    ob = O.Observer(Prov(old))
    ob.observe()
    ob.observe()
    assert clock == []


def test_no_polling_when_first_observe_even_if_settle(shots, clock):
    ob = O.Observer(Prov(named("a.exe", "Start")))
    ob.observe(settle=True)
    assert clock == []
