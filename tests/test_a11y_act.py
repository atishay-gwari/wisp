"""Offline tests for a11y.act.perform — fake provider and pointer record every call."""
import pytest

import config
from a11y import act as A
from a11y.client import A11yError
from a11y.tree import Element, Snapshot


def el(i, role="button", name="OK", x=100, y=200, w=20, h=10, ref="auto"):
    ref = f"@s1:e{i}" if ref == "auto" else ref
    return Element(f"e{i}", ref, role, name, None, [], (x, y, w, h), i - 1)


def snap(*els, app="Notepad.exe", source="agent-desktop"):
    return Snapshot(elements=list(els), app=app, source=source)


class FakeProvider:
    def __init__(self, errors=None, new_snaps=None):
        self.errors = list(errors or [])      # consumed one per act() call; None = success
        self.new_snaps = list(new_snaps or [])
        self.acts, self.snap_calls = [], []

    def act(self, element, action, text=None):
        self.acts.append((element.id, element.ref, action, text))
        err = self.errors.pop(0) if self.errors else None
        if err:
            raise err
        return {"ok": True}

    def snapshot(self, hint=None):
        self.snap_calls.append(hint)
        n = self.new_snaps.pop(0)
        if isinstance(n, Exception):
            raise n
        return n


class FakePointer:
    def __init__(self, fail=None):
        self.calls = []
        self.fail = fail or set()

    def _r(self, name):
        return {"ok": False, "error": f"{name} boom"} if name in self.fail else {"ok": True}

    def click(self, x, y):
        self.calls.append(("click", x, y)); return self._r("click")

    def double_click(self, x, y):
        self.calls.append(("double_click", x, y)); return self._r("double_click")

    def right_click(self, x, y):
        self.calls.append(("right_click", x, y)); return self._r("right_click")

    def type_text(self, t):
        self.calls.append(("type_text", t)); return self._r("type_text")

    def press_keys(self, k):
        self.calls.append(("press_keys", k)); return self._r("press_keys")


def A11(code):
    return A11yError(code, "x")


def test_target_point_and_unknown_id():
    s = snap(el(1))
    assert A.target_point(s, "e1") == (110, 205)
    assert A.target_point(s, "e9") is None
    prov, ptr = FakeProvider(), FakePointer()
    res, out = A.perform(prov, s, "e9", "click", pointer=ptr)
    assert res == {"ok": False, "error": "unknown element e9 — use the ids from the latest element list"}
    assert out is s and prov.acts == [] and ptr.calls == []


def test_click_headless_success():
    s = snap(el(1, "switch", "Night light"))
    prov, ptr = FakeProvider(), FakePointer()
    res, out = A.perform(prov, s, "e1", "click", pointer=ptr)
    assert res == {"ok": True, "method": "headless", "element": 'e1 switch "Night light"'}
    assert prov.acts == [("e1", "@s1:e1", "click", None)] and ptr.calls == [] and out is s


def test_click_falls_back_to_pointer_on_action_failed():
    s = snap(el(1))
    prov, ptr = FakeProvider([A11("POLICY_DENIED")]), FakePointer()
    res, out = A.perform(prov, s, "e1", "click", pointer=ptr)
    assert res["ok"] and res["method"] == "pointer"
    assert ptr.calls == [("click", 110, 205)] and prov.snap_calls == []


def test_timeout_on_headless_toggle_is_uncertain_no_pointer():
    s = snap(el(1, "switch", "Night light"))
    prov, ptr = FakeProvider([A11("TIMEOUT")]), FakePointer()
    res, _ = A.perform(prov, s, "e1", "toggle", pointer=ptr)
    assert res["ok"] is False and res["uncertain"] is True and ptr.calls == []
    assert len(prov.acts) == 1


@pytest.mark.parametrize("code", ["TRANSPORT_CLOSED", "ACTION_FAILED", "TEXT_DROPPED"])
def test_ambiguous_codes_never_fall_back(code):
    for action, txt in (("click", None), ("type", "hi"), ("set_value", "hi")):
        ptr = FakePointer()
        res, _ = A.perform(FakeProvider([A11(code)]), snap(el(1)), "e1", action, txt, pointer=ptr)
        assert res.get("uncertain") and ptr.calls == []


def test_delivery_not_delivered_disposition_allows_fallback():
    err = A11yError("ACTION_FAILED", "x", {"disposition": {"delivery": "not_delivered"}})
    ptr = FakePointer()
    res, _ = A.perform(FakeProvider([err]), snap(el(1)), "e1", "click", pointer=ptr)
    assert res["method"] == "pointer" and ptr.calls == [("click", 110, 205)]


def test_click_no_ref_goes_to_pointer():
    s = snap(el(1, ref=None), source="uia")
    prov, ptr = FakeProvider(), FakePointer()
    res, _ = A.perform(prov, s, "e1", "click", pointer=ptr)
    assert res["method"] == "pointer" and prov.acts == [] and ptr.calls == [("click", 110, 205)]


def test_prefer_headless_false_uses_pointer(monkeypatch):
    monkeypatch.setattr(config, "A11Y_PREFER_HEADLESS", False)
    s = snap(el(1))
    prov, ptr = FakeProvider(), FakePointer()
    for action in ("click", "toggle"):
        res, _ = A.perform(prov, s, "e1", action, pointer=ptr)
        assert res["method"] == "pointer"
    assert prov.acts == [] and ptr.calls == [("click", 110, 205)] * 2


def test_toggle_headless_then_pointer_fallback():
    s = snap(el(1, "switch", "Night light"))
    prov, ptr = FakeProvider([None, A11("POLICY_DENIED")]), FakePointer()
    r1, _ = A.perform(prov, s, "e1", "toggle", pointer=ptr)
    r2, _ = A.perform(prov, s, "e1", "toggle", pointer=ptr)
    assert (r1["method"], r2["method"]) == ("headless", "pointer")
    assert [a[2] for a in prov.acts] == ["toggle", "toggle"] and ptr.calls == [("click", 110, 205)]


def test_double_and_right_click_are_pointer_only():
    s = snap(el(1))
    prov, ptr = FakeProvider(), FakePointer()
    r1, _ = A.perform(prov, s, "e1", "double_click", pointer=ptr)
    r2, _ = A.perform(prov, s, "e1", "right_click", pointer=ptr)
    assert r1["method"] == r2["method"] == "pointer" and r1["ok"] and r2["ok"]
    assert ptr.calls == [("double_click", 110, 205), ("right_click", 110, 205)] and prov.acts == []


def test_pointer_failure_reported():
    s = snap(el(1))
    ptr = FakePointer(fail={"right_click"})
    res, _ = A.perform(FakeProvider(), s, "e1", "right_click", pointer=ptr)
    assert res["ok"] is False and res["method"] == "pointer" and "boom" in res["error"]


def test_type_headless_and_fallback():
    s = snap(el(1, "textfield", "Search"))
    prov, ptr = FakeProvider([None, A11("POLICY_DENIED")]), FakePointer()
    r1, _ = A.perform(prov, s, "e1", "type", "hello", pointer=ptr)
    assert r1["ok"] and r1["method"] == "headless" and prov.acts[0][2:] == ("type", "hello")
    r2, _ = A.perform(prov, s, "e1", "type", "hello", pointer=ptr)
    assert r2["ok"] and r2["method"] == "pointer"
    assert ptr.calls == [("click", 110, 205), ("type_text", "hello")]


def test_set_value_headless_and_fallback_selects_all_first():
    s = snap(el(1, "textfield", "Name"))
    prov, ptr = FakeProvider([None, A11("POLICY_DENIED")]), FakePointer()
    r1, _ = A.perform(prov, s, "e1", "set_value", "abc", pointer=ptr)
    assert r1["method"] == "headless" and prov.acts[0][2:] == ("set_value", "abc")
    r2, _ = A.perform(prov, s, "e1", "set_value", "abc", pointer=ptr)
    assert r2["ok"] and r2["method"] == "pointer"
    assert ptr.calls == [("click", 110, 205), ("press_keys", "ctrl+a"), ("type_text", "abc")]


def test_type_pointer_fallback_stops_if_click_fails():
    s = snap(el(1, "textfield", "Q"))
    prov, ptr = FakeProvider([A11("POLICY_DENIED")]), FakePointer(fail={"click"})
    res, _ = A.perform(prov, s, "e1", "type", "x", pointer=ptr)
    assert not res["ok"] and ptr.calls == [("click", 110, 205)]


def test_type_requires_text():
    res, _ = A.perform(FakeProvider(), snap(el(1)), "e1", "type", None, pointer=FakePointer())
    assert not res["ok"] and "needs text" in res["error"]


@pytest.mark.parametrize("action", ["select", "focus"])
def test_select_focus_headless_only(action):
    s = snap(el(1, "option", "Two"))
    prov, ptr = FakeProvider([None, A11("POLICY_DENIED")]), FakePointer()
    ok, _ = A.perform(prov, s, "e1", action, "Two", pointer=ptr)
    bad, _ = A.perform(prov, s, "e1", action, "Two", pointer=ptr)
    assert ok["ok"] and ok["method"] == "headless"
    assert not bad["ok"] and "POLICY_DENIED" in bad["error"] and ptr.calls == []


def test_select_without_ref_returns_error_not_pointer():
    s = snap(el(1, ref=None), source="uia")
    ptr = FakePointer()
    res, _ = A.perform(FakeProvider(), s, "e1", "focus", pointer=ptr)
    assert not res["ok"] and ptr.calls == []


def test_stale_ref_retries_on_nearest_same_role_and_name():
    old = snap(el(1, "button", "Save", x=100, y=200))
    new = snap(el(1, "button", "Other", x=0, y=0),
               el(2, "button", "Save", x=500, y=500),
               el(3, "button", "Save", x=110, y=205),
               el(4, "link", "Save", x=100, y=200), app="Notepad.exe")
    prov, ptr = FakeProvider([A11("STALE_REF"), None], [new]), FakePointer()
    res, out = A.perform(prov, old, "e1", "click", pointer=ptr)
    assert res["ok"] and res["method"] == "headless" and res["element"] == 'e3 button "Save"'
    assert out is new and prov.snap_calls == ["Notepad.exe"]
    assert prov.acts[1][:3] == ("e3", "@s1:e3", "click") and ptr.calls == []


def test_stale_ref_give_up_when_no_replacement():
    old = snap(el(1, "button", "Save"))
    new = snap(el(1, "button", "Cancel"))
    prov, ptr = FakeProvider([A11("STALE_REF")], [new]), FakePointer()
    res, out = A.perform(prov, old, "e1", "click", pointer=ptr)
    assert res["ok"] is False and res["stale"] is True
    assert res["error"] == "element changed; use the new element list"
    assert out is new and len(prov.acts) == 1 and ptr.calls == []


def test_stale_ref_twice_gives_up_after_one_retry():
    old = snap(el(1, "button", "Save"))
    new = snap(el(1, "button", "Save"))
    prov, ptr = FakeProvider([A11("STALE_REF"), A11("STALE_REF")], [new, new]), FakePointer()
    res, out = A.perform(prov, old, "e1", "click", pointer=ptr)
    assert res["stale"] and len(prov.acts) == 2 and len(prov.snap_calls) == 1 and ptr.calls == []


def test_stale_then_other_failure_falls_back_to_pointer_on_new_centre():
    old = snap(el(1, "button", "Save", x=100, y=200))
    new = snap(el(7, "button", "Save", x=300, y=400, w=40, h=20))
    prov, ptr = FakeProvider([A11("STALE_REF"), A11("POLICY_DENIED")], [new]), FakePointer()
    res, out = A.perform(prov, old, "e1", "click", pointer=ptr)
    assert res["ok"] and res["method"] == "pointer" and out is new
    assert ptr.calls == [("click", 320, 410)]


def test_stale_resnapshot_failure_gives_up():
    old = snap(el(1))
    prov = FakeProvider([A11("STALE_REF")], [A11("TIMEOUT")])
    res, out = A.perform(prov, old, "e1", "click", pointer=FakePointer())
    assert res["stale"] and out is old


def test_unnamed_replacement_must_be_close():
    old = snap(el(1, "textfield", "", x=100, y=200))
    far = snap(el(1, "textfield", "", x=900, y=900))
    prov = FakeProvider([A11("STALE_REF")], [far])
    res, _ = A.perform(prov, old, "e1", "type", "hi", pointer=FakePointer())
    assert res["stale"]
    near = snap(el(1, "textfield", "", x=102, y=201))
    prov = FakeProvider([A11("STALE_REF"), None], [near])
    res, _ = A.perform(prov, old, "e1", "type", "hi", pointer=FakePointer())
    assert res["ok"]


def test_unexpected_exception_is_uncertain():
    class Boom(FakeProvider):
        def act(self, *a, **k):
            raise RuntimeError("pipe")
    ptr = FakePointer()
    res, _ = A.perform(Boom(), snap(el(1)), "e1", "click", pointer=ptr)
    assert res["uncertain"] and ptr.calls == []


def test_default_pointer_is_tools_actions():
    from tools import actions
    import inspect
    assert inspect.signature(A.perform).parameters["pointer"].default is actions
