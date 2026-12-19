# tests/test_reliability.py — UWP app resolution, global hotkey, 5xx fallback, thin list after open_app, follow-up focus, calculator bench task.
# Used by: pytest.
# Rule: offline only; win32/psutil/user32 are faked, no input is ever sent.

import sys
from types import SimpleNamespace as NS

import pytest

import config
from a11y.tree import Element, Snapshot
from ai import llm, prompts
from bench import tasks as T
from executor import observer as O
from wisp_platform import windows


# ---- UWP: ApplicationFrameHost -> the hosted app ----

def _fake_win32(monkeypatch, pids, children, names):
    """pids: hwnd -> pid; children: frame hwnd -> [child hwnd]; names: pid -> process name."""
    gui = NS(GetWindowText=lambda h: "Calculator")

    def enum_children(frame, cb, extra):
        for c in children.get(frame, []):
            if cb(c, extra) is False:
                raise RuntimeError("enumeration stopped")      # what pywin32 does
    gui.EnumChildWindows = enum_children
    proc = NS(GetWindowThreadProcessId=lambda h: (0, pids[h]))
    psutil = NS(Process=lambda pid: NS(name=lambda: names[pid]))
    for name, mod in (("win32gui", gui), ("win32process", proc), ("psutil", psutil)):
        monkeypatch.setitem(sys.modules, name, mod)


def test_uwp_frame_resolves_to_hosted_app(monkeypatch):
    _fake_win32(monkeypatch, {1: 100, 2: 100, 3: 200},
                {1: [2, 3]}, {100: "ApplicationFrameHost.exe", 200: "CalculatorApp.exe"})
    info = windows.window_info(1)
    assert (info.process_name, info.title, info.handle) == ("CalculatorApp.exe", "Calculator", 1)


def test_uwp_frame_without_foreign_child_keeps_frame(monkeypatch):
    _fake_win32(monkeypatch, {1: 100, 2: 100}, {1: [2]}, {100: "ApplicationFrameHost.exe"})
    assert windows.window_info(1).process_name == "ApplicationFrameHost.exe"


def test_normal_window_does_not_enumerate_children(monkeypatch):
    _fake_win32(monkeypatch, {1: 5}, {}, {5: "notepad.exe"})
    assert windows.window_info(1).process_name == "notepad.exe"


# ---- hotkey parsing and registration ----

@pytest.mark.parametrize("text,mods,vk", [
    ("<alt>+<space>", 0x1 | 0x4000, 0x20),
    ("<ctrl>+<shift>+k", 0x2 | 0x4 | 0x4000, ord("K")),
    ("<cmd>+<shift>+<space>", 0x8 | 0x4 | 0x4000, 0x20),
    ("<alt>+<f12>", 0x1 | 0x4000, 0x7B),
    ("<ctrl>+5", 0x2 | 0x4000, ord("5")),
    ("<alt>+<tab>", 0x1 | 0x4000, 0x09),
    ("<ctrl>+<enter>", 0x2 | 0x4000, 0x0D),
    ("<ctrl>+<esc>", 0x2 | 0x4000, 0x1B),
])
def test_parse_hotkey(text, mods, vk):
    assert windows.parse_hotkey(text) == (mods, vk)


@pytest.mark.parametrize("bad", ["", "<alt>", "<alt>+<space>+k", "<alt>+<bogus>", "<alt>+<f25>", "<alt>++k"])
def test_parse_hotkey_rejects(bad):
    with pytest.raises(ValueError):
        windows.parse_hotkey(bad)


class FakeUser32:
    def __init__(self, register_ok=True):
        self.register_ok, self.registered, self.unregistered = register_ok, [], []

    def RegisterHotKey(self, hwnd, id_, mods, vk):
        self.registered.append((id_, mods, vk))
        return 1 if self.register_ok else 0

    def UnregisterHotKey(self, hwnd, id_):
        self.unregistered.append(id_)


def test_hotkey_registered_and_callback_runs_on_wm_hotkey(monkeypatch):
    u = FakeUser32()
    msgs = iter([0x0113, windows._WM_HOTKEY, windows._WM_HOTKEY, None])
    monkeypatch.setattr(windows, "_user32", lambda: u)
    monkeypatch.setattr(windows, "_wait_message", lambda user32: next(msgs))
    calls = []

    def cb():
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("boom")          # must not kill the loop
    windows._hotkey_thread("<alt>+<space>", cb)
    assert u.registered == [(windows._HOTKEY_ID, 0x1 | 0x4000, 0x20)]
    assert len(calls) == 2 and u.unregistered == [windows._HOTKEY_ID]


def test_hotkey_falls_back_to_pynput_when_taken(monkeypatch):
    u = FakeUser32(register_ok=False)
    monkeypatch.setattr(windows, "_user32", lambda: u)
    used = []
    monkeypatch.setattr(windows, "_pynput_hotkey", lambda hk, cb: used.append(hk))
    windows._hotkey_thread("<alt>+<space>", lambda: None)
    assert used == ["<alt>+<space>"]


def test_start_hotkey_uses_daemon_thread(monkeypatch):
    started = []

    class FakeThread:
        def __init__(self, target, args, daemon, name):
            started.append((target, args, daemon))

        def start(self):
            started.append("start")
    monkeypatch.setattr(windows.threading, "Thread", FakeThread)
    cb = lambda: None
    windows.start_hotkey("<alt>+<space>", cb)
    assert started == [(windows._hotkey_thread, ("<alt>+<space>", cb), True), "start"]


def test_platform_api_lists_start_hotkey():
    from wisp_platform import base
    assert "start_hotkey" in base.API_NAMES and hasattr(windows, "start_hotkey")


# ---- 5xx: straight to the next model, no sleep ----

def _status_err(cls, code, msg="x"):
    import httpx
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    return cls(msg, response=httpx.Response(code, request=req), body=None)


def _client(handler):
    return NS(chat=NS(completions=NS(create=handler)))


def test_502_goes_to_next_model_without_sleep(monkeypatch):
    sleeps = []
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    models = []

    def create(**kw):
        models.append(kw["model"])
        if kw["model"] == config.AI_MODEL:
            raise _status_err(llm.InternalServerError, 502)
        return "OK"
    statuses = []
    assert llm._call_with_retry(_client(create), [], statuses.append) == "OK"
    assert models == [config.AI_MODEL, config.MODEL_FALLBACKS[0]]
    assert sleeps == [] and statuses[0].startswith("Server error — switching to")
    assert config.AI_MODEL not in llm._UNAVAILABLE_MODELS      # not a permanent failure


def test_generic_5xx_status_error_also_switches(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: pytest.fail("slept"))
    models = []

    def create(**kw):
        models.append(kw["model"])
        if len(models) == 1:
            raise _status_err(llm.APIStatusError, 503)
        return "OK"
    assert llm._call_with_retry(_client(create), [], lambda s: None) == "OK"
    assert models[1] == config.MODEL_FALLBACKS[0]


def test_5xx_everywhere_returns_none(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: pytest.fail("slept"))
    n = []

    def create(**kw):
        n.append(kw["model"])
        raise _status_err(llm.InternalServerError, 500)
    assert llm._call_with_retry(_client(create), [], lambda s: None) is None
    assert n == [config.AI_MODEL] + list(config.MODEL_FALLBACKS)     # each model tried once


def test_rate_limit_still_retries_primary(monkeypatch):
    sleeps = []
    monkeypatch.setattr(llm.time, "sleep", sleeps.append)
    models = []

    def create(**kw):
        models.append(kw["model"])
        if len(models) == 1:
            raise _status_err(llm.RateLimitError, 429)
        return "OK"
    assert llm._call_with_retry(_client(create), [], lambda s: None) == "OK"
    assert models == [config.AI_MODEL, config.AI_MODEL] and sleeps == [2.0]


def test_client_uses_single_sdk_retry(monkeypatch):
    seen = {}
    monkeypatch.setattr(llm, "OpenAI", lambda **kw: seen.update(kw) or object())
    monkeypatch.setattr(llm, "_client", None)
    llm._get_client()
    assert seen["max_retries"] == 1


# ---- prompts ----

def test_prompts_have_do_the_work_rules():
    for p in (prompts.SYSTEM_PROMPT, prompts.SYSTEM_PROMPT_ELEMENTS):
        assert "Never\nwork out the answer yourself" in p
        assert "type_text(\"128*9=\")" in p and "quote it in the summary" in p


# ---- observer: thin list right after open_app ----

def _snap(n):
    els = [Element(id=f"e{i + 1}", ref=f"r{i}", role="button", name=f"B{i}", value=None,
                   states=[], bounds=(10, 10 * i, 20, 10), index=i) for i in range(n)]
    return Snapshot(elements=els, app="a.exe", title="T")


class HintProv:
    def __init__(self, hinted, after):
        self.hinted, self.after, self.hints = hinted, list(after), []

    def snapshot(self, app_hint=None, window_id=None, deep=False):
        self.hints.append(app_hint)
        if app_hint is not None:
            return self.hinted
        return self.after[min(len(self.hints) - 2, len(self.after) - 1)]


@pytest.fixture
def fast(monkeypatch):
    t = [0.0]

    def sleep(s):
        t[0] += s
    monkeypatch.setattr(O, "time", NS(monotonic=lambda: t[0], sleep=sleep))
    monkeypatch.setattr(O._capture, "capture_screen", lambda: (None, "SHOT", (1, 1)))
    monkeypatch.setattr(O.Observer, "_foreground", staticmethod(lambda: None))


def test_thin_list_after_open_app_is_reread(fast):
    prov = HintProv(_snap(3), [_snap(3), _snap(38)])
    r = O.Observer(prov).observe("ApplicationFrameHost.exe", opened_app=True)
    assert len(r["snapshot"].elements) == 38
    assert prov.hints[0] == "ApplicationFrameHost.exe" and prov.hints[1:] == [None, None]
    assert r["image_b64"] is None


def test_thin_reread_is_bounded_and_keeps_fuller_list(fast, monkeypatch):
    monkeypatch.setattr(config, "A11Y_SETTLE_MAX_SEC", 1.0)
    prov = HintProv(_snap(4), [_snap(2)])
    r = O.Observer(prov).observe("x.exe", opened_app=True)
    assert len(r["snapshot"].elements) == 4
    assert 2 <= len(prov.hints) <= 6


def test_full_list_after_open_app_not_reread(fast):
    prov = HintProv(_snap(config.A11Y_THIN_LIST), [_snap(50)])
    r = O.Observer(prov).observe("x.exe", opened_app=True)
    assert len(r["snapshot"].elements) == config.A11Y_THIN_LIST and len(prov.hints) == 1


def test_thin_list_without_open_app_not_reread(fast):
    prov = HintProv(_snap(2), [_snap(50)])
    O.Observer(prov).observe("x.exe")
    assert len(prov.hints) == 1


# ---- follow-up box focus ----

def test_followup_focus_raises_open_panel(monkeypatch):
    from ui import input_dialog as D
    calls = []
    overlay = NS(run_on_main=lambda fn, *a: fn(*a))
    d = D.InputDialog(overlay)
    d.focus()                                       # nothing showing: no-op
    d._panel = NS(show=lambda: calls.append("show"), raise_=lambda: calls.append("raise"),
                  activateWindow=lambda: calls.append("activate"),
                  edit=NS(setFocus=lambda: calls.append("focus")))
    monkeypatch.setattr(D.plat, "bring_to_front", lambda w: calls.append("front"))
    d.focus()
    assert calls == ["show", "raise", "activate", "front", "focus"]


# ---- calculator bench task ----

def test_digits_of():
    assert T.digits_of("Display is 1,152") == "1152" and T.digits_of(None) == ""


def test_calculator_task_check_and_cleanup():
    wins = {10: "Calculator"}
    shown = ["Display is 0"]
    closed = []
    t = T.CalculatorTask(windows_fn=lambda: dict(wins), display_fn=lambda: shown[0],
                         close_fn=closed.append)
    t.precheck()
    assert t.check()[0] is False
    shown[0] = "Display is 1,152"
    assert t.check()[0] is True
    t.cleanup()
    assert closed == []                              # was already open: left alone
    wins[11] = "Calculator"
    t.precheck()
    wins[12] = "Calculator"
    t.cleanup()
    assert closed == [12]


def test_calculator_task_unreadable_display_is_not_success():
    t = T.CalculatorTask(windows_fn=dict, display_fn=lambda: None, close_fn=lambda h: None)
    ok, note = t.check()
    assert ok is False and note.startswith("could not verify")
    assert "calculator" in T.ALL_TASKS
