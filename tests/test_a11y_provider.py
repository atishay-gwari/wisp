"""Offline tests for a11y.provider — fake clients and providers only."""
import sys
import threading

import pytest

import config
from a11y import provider as P
from a11y.client import A11yError
from a11y.tree import Element, Snapshot


def data(app="Notepad.exe", name="OK"):
    return {"app": app, "window": {"title": "T"}, "complete": True, "snapshot_id": "s1",
            "tree": {"role": "window", "children": [
                {"ref_id": "@s1:e1", "role": "button", "name": name,
                 "bounds": {"x": 0, "y": 0, "width": 10, "height": 10}}]}}


class FakeClient:
    def __init__(self, script):
        self.script = list(script)       # items: dict -> returned, Exception -> raised
        self.calls = []
        self.acts = []
        self.closed = False

    def snapshot(self, app=None, include_bounds=True, **kw):
        self.calls.append((app, include_bounds))
        item = self.script.pop(0)
        if isinstance(item, Exception):
            raise item
        return item

    def act(self, ref, action, text=None, headed=False):
        self.acts.append((ref, action, text))
        return {"ok": True}

    def close(self):
        self.closed = True


def make(*clients):
    made = []
    it = iter(clients)

    def factory():
        c = next(it)
        made.append(c)
        return c
    return P.AgentDesktopProvider(factory), made


def test_client_created_lazily_once():
    prov, made = make(FakeClient([data(), data()]))
    assert made == []
    prov.snapshot(None)
    prov.snapshot(None)
    assert len(made) == 1 and made[0].calls == [(None, True), (None, True)]


def test_warm_runs_in_background_and_reuses_client():
    gate = threading.Event()
    c = FakeClient([data()])

    def factory():
        gate.wait(2)
        return c
    prov = P.AgentDesktopProvider(factory)
    prov.warm()                      # must not block on the gated factory
    assert prov._client is None
    gate.set()
    prov._warm_thread.join(2)
    assert prov._client is c


def test_own_process_snapshot_retried_with_hint():
    c = FakeClient([data(app="python.exe"), data(app="Notepad.exe")])
    prov, _ = make(c)
    snap = prov.snapshot("notepad.exe")
    assert snap.app == "Notepad.exe"
    assert [x[0] for x in c.calls] == [None, "notepad.exe"]


def test_packaged_exe_name_counts_as_own(monkeypatch):
    monkeypatch.setattr(sys, "executable", r"C:\Apps\Wisp.exe")
    c = FakeClient([data(app="Wisp.exe"), data(app="Other.exe")])
    prov, _ = make(c)
    assert prov.snapshot("other.exe").app == "Other.exe"
    assert P.is_own_app("pythonw.exe") and not P.is_own_app("Notepad.exe") and not P.is_own_app("")


def test_own_process_without_hint_returns_as_is():
    c = FakeClient([data(app="python.exe")])
    prov, _ = make(c)
    assert prov.snapshot(None).app == "python.exe" and len(c.calls) == 1


@pytest.mark.parametrize("code", ["WINDOW_NOT_FOUND", "AMBIGUOUS_TARGET"])
def test_window_not_found_retries_with_hint(code):
    c = FakeClient([A11yError(code, "x"), data()])
    prov, _ = make(c)
    assert prov.snapshot("notepad").app == "Notepad.exe"
    assert [x[0] for x in c.calls] == [None, "notepad"]


def test_window_not_found_without_hint_raises():
    prov, _ = make(FakeClient([A11yError("WINDOW_NOT_FOUND", "x")]))
    with pytest.raises(A11yError) as e:
        prov.snapshot(None)
    assert e.value.code == "WINDOW_NOT_FOUND"


def test_transport_closed_restarts_client_once():
    c1 = FakeClient([A11yError("TRANSPORT_CLOSED", "dead")])
    c2 = FakeClient([data()])
    prov, made = make(c1, c2)
    assert prov.snapshot(None).app == "Notepad.exe"
    assert made == [c1, c2] and c1.closed


def test_transport_closed_twice_raises():
    c1 = FakeClient([A11yError("TRANSPORT_CLOSED", "dead")])
    c2 = FakeClient([A11yError("TRANSPORT_CLOSED", "dead")])
    prov, _ = make(c1, c2)
    with pytest.raises(A11yError):
        prov.snapshot(None)


def test_snapshot_timeout(monkeypatch):
    monkeypatch.setattr(config, "A11Y_SNAPSHOT_TIMEOUT_SEC", 0.05)
    release = threading.Event()

    class Slow(FakeClient):
        def snapshot(self, **kw):
            release.wait(2)
            return data()
    prov, _ = make(Slow([]))
    with pytest.raises(A11yError) as e:
        prov.snapshot(None)
    release.set()
    assert e.value.code == "TIMEOUT"


def test_act_uses_ref_and_requires_one():
    c = FakeClient([])
    prov, _ = make(c)
    el = Element("e1", "@s1:e1", "button", "OK", None, [], (0, 0, 1, 1), 0)
    prov.act(el, "click")
    prov.act(el, "type", "hi")
    assert c.acts == [("@s1:e1", "click", None), ("@s1:e1", "type", "hi")]
    with pytest.raises(A11yError) as e:
        prov.act(Element("e2", None, "button", "x", None, [], (0, 0, 1, 1), 1), "click")
    assert e.value.code == "NOT_SUPPORTED"
    prov.close()
    assert c.closed


# ---------------------------------------------------------------- UIA provider

@pytest.mark.skipif(sys.platform != "win32", reason="tools/uia.py needs pywin32")
def test_uia_provider_uses_collect_with_extra_types(monkeypatch):
    from tools import uia
    seen = {}
    monkeypatch.setattr(uia, "_focused_hwnd", lambda: 42)
    monkeypatch.setattr(uia, "_collect", lambda hwnd, types: seen.update(h=hwnd, t=set(types)) or [
        {"name": "Text editor", "type": "Document", "left": 0, "top": 0, "right": 9,
         "bottom": 9, "value": "", "offscreen": False}])
    monkeypatch.setattr(P, "_window_info", lambda h: ("notepad.exe", "Untitled"))
    before = set(uia._WANTED)
    snap = P.UiaProvider().snapshot(None)
    assert seen["h"] == 42 and {"Document", "Slider", "SplitButton", "Spinner"} <= seen["t"]
    assert uia._WANTED == before and "Document" not in uia._WANTED
    assert snap.source == "uia" and snap.elements[0].role == "textfield"
    assert snap.app == "notepad.exe"
    with pytest.raises(A11yError) as e:
        P.UiaProvider().act(snap.elements[0], "click")
    assert e.value.code == "NOT_SUPPORTED"


@pytest.mark.skipif(sys.platform != "win32", reason="tools/uia.py needs pywin32")
def test_uia_provider_own_window_switches_to_hint(monkeypatch):
    from tools import uia
    monkeypatch.setattr(uia, "_focused_hwnd", lambda: 1)
    used = []
    monkeypatch.setattr(uia, "_collect", lambda h, t: used.append(h) or [])
    info = {1: ("python.exe", "Wisp"), 2: ("notepad.exe", "N")}
    monkeypatch.setattr(P, "_window_info", lambda h: info[h])
    monkeypatch.setattr(P, "_hwnd_for_app", lambda hint: 2)
    P.UiaProvider().snapshot("notepad.exe")
    assert used == [2]


# ---------------------------------------------------------------- fallback

class StubProv:
    def __init__(self, source, snap=None, exc=None):
        self.source, self.snap, self.exc = source, snap, exc
        self.snaps, self.acts = [], []
        self.closed = False
        self.warmed = False

    def snapshot(self, hint=None):
        self.snaps.append(hint)
        if self.exc:
            raise self.exc
        return self.snap

    def act(self, el, action, text=None):
        self.acts.append((el.id, action, text))
        return {"ok": True}

    def warm(self):
        self.warmed = True

    def close(self):
        self.closed = True


def snap_of(source, ref):
    el = Element("e1", ref, "button", "OK", None, [], (0, 0, 2, 2), 0)
    return Snapshot(elements=[el], source=source)


def test_fallback_uses_primary_then_secondary_on_error():
    p = StubProv("agent-desktop", snap_of("agent-desktop", "@s:e1"))
    s = StubProv("uia", snap_of("uia", None))
    fb = P.FallbackProvider(p, s)
    assert fb.snapshot("x").source == "agent-desktop" and s.snaps == []
    p.exc = A11yError("TIMEOUT", "slow")
    got = fb.snapshot("x")
    assert got.source == "uia" and s.snaps == ["x"]
    p.exc = RuntimeError("weird")
    assert fb.snapshot(None).source == "uia"


def test_fallback_routes_act_by_ref():
    p = StubProv("agent-desktop", snap_of("agent-desktop", "@s:e1"))
    s = StubProv("uia", snap_of("uia", None))
    fb = P.FallbackProvider(p, s)
    fb.act(p.snap.elements[0], "click")
    fb.act(s.snap.elements[0], "click")
    assert p.acts == [("e1", "click", None)] and s.acts == [("e1", "click", None)]


def test_fallback_without_secondary_reraises():
    p = StubProv("agent-desktop", exc=A11yError("EXE_NOT_FOUND", "no"))
    with pytest.raises(A11yError):
        P.FallbackProvider(p, None).snapshot(None)


def test_fallback_warm_and_close():
    p, s = StubProv("a"), StubProv("b")
    fb = P.FallbackProvider(p, s)
    fb.warm()
    fb.close()
    assert p.warmed and p.closed and s.closed


def test_get_provider_singleton_and_backend(monkeypatch):
    P.reset_provider()
    monkeypatch.setattr(config, "A11Y_BACKEND", "agent_desktop")
    monkeypatch.setattr(P.sys, "platform", "win32")
    a = P.get_provider()
    assert a is P.get_provider()
    assert isinstance(a, P.FallbackProvider) and isinstance(a.primary, P.AgentDesktopProvider)
    assert isinstance(a.secondary, P.UiaProvider)
    P.reset_provider()
    monkeypatch.setattr(P.sys, "platform", "darwin")
    assert P.get_provider().secondary is None
    P.reset_provider()
    monkeypatch.setattr(config, "A11Y_BACKEND", "uia")
    assert isinstance(P.get_provider(), P.UiaProvider)
    P.reset_provider()
    monkeypatch.setattr(config, "A11Y_BACKEND", "nope")
    with pytest.raises(ValueError):
        P.get_provider()
    P.reset_provider()


def test_snapshot_options_only_passed_when_non_default(monkeypatch):
    import config
    from a11y.provider import AgentDesktopProvider
    assert AgentDesktopProvider._snap_kwargs() == {}
    monkeypatch.setattr(config, "A11Y_MAX_DEPTH", 6)
    monkeypatch.setattr(config, "A11Y_INTERACTIVE_ONLY", False)
    monkeypatch.setattr(config, "A11Y_COMPACT", False)
    assert AgentDesktopProvider._snap_kwargs() == {"max_depth": 6, "interactive_only": False,
                                                   "compact": False}
