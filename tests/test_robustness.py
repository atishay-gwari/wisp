# tests/test_robustness.py — guard layers: smart open_app, open_url, coordinate/editable/repeat guards, ask_user,
# elevation, no-progress nudge and the operator control (status/stop) module.
# Used by: pytest.
# Rule: offline only; every OS call and all input is mocked.

import json
import threading
import time
from types import SimpleNamespace as NS
from unittest.mock import MagicMock

import pytest

import config
from a11y.tree import Element
from ai import coords, tools as registry
from core import control
from executor import dispatch as dispatch_mod, guards, observer as obs_mod, runner as runner_mod
from executor.progress import ProgressTracker
from executor.runner import AgentRunner
from tests.test_agent_loop import Rec, ctx, reply, setup, tc  # noqa: F401  (fixtures)
from wisp_platform import mac, windows


_REAL_FIND = windows._find_existing_window       # conftest stubs the module attribute per test


def app(proc, title="", handle=1):
    return NS(process_name=proc, title=title, handle=handle)


def el(role, id="e1", name="Display is 0"):
    return Element(id=id, ref="r", role=role, name=name, value=None, states=[],
                   bounds=(0, 0, 10, 10), index=0)


# ---- 1. smart open_app (Windows) ----

@pytest.fixture
def clock(monkeypatch):
    t = [0.0]
    monkeypatch.setattr(windows, "time", NS(monotonic=lambda: t[0],
                                            sleep=lambda s: t.__setitem__(0, t[0] + s)))
    return t


def test_open_app_switches_to_existing_window(clock, monkeypatch):
    hit = app("brave.exe", "Brave", 42)
    monkeypatch.setattr(windows, "_find_existing_window", lambda want: hit)
    monkeypatch.setattr(windows, "focus_window", lambda h: h == 42)
    monkeypatch.setattr(windows, "foreground_app", lambda: hit)
    monkeypatch.setattr(windows, "_press", lambda k: pytest.fail("must not use the Start menu"))
    r = windows.open_app("Brave")
    assert r["ok"] and r["how"] == "switched" and r["app"] == "brave.exe" and r["title"] == "Brave"


def test_open_app_launches_when_focus_is_refused(clock, monkeypatch):
    monkeypatch.setattr(windows, "_find_existing_window", lambda want: app("brave.exe", "Brave", 42))
    monkeypatch.setattr(windows, "focus_window", lambda h: False)
    state = {"fg": app("Code.exe", "VS", 1)}
    monkeypatch.setattr(windows, "foreground_app", lambda: state["fg"])
    pressed = []

    def press(k):
        pressed.append(k)
        if k == "win":
            state["fg"] = app("SearchHost.exe", "Search", 5)
        if k == "enter":
            state["fg"] = app("brave.exe", "Brave", 7)
    monkeypatch.setattr(windows, "_press", press)
    monkeypatch.setattr(windows, "_write", lambda t: None)
    r = windows.open_app("Brave")
    assert r["ok"] and r["how"] == "launched" and pressed == ["win", "enter"]


def test_open_app_failure_suggests_alternatives(clock, monkeypatch):
    monkeypatch.setattr(windows, "foreground_app", lambda: app("Code.exe", "VS", 1))
    monkeypatch.setattr(windows, "_press", lambda k: None)
    monkeypatch.setattr(windows, "_write", lambda t: None)
    r = windows.open_app("Nonexistent", timeout=1)
    assert not r["ok"] and "open_url" in r["error"] and "ask_user" in r["error"]


def test_browser_alias_resolves_to_default_browser(monkeypatch):
    monkeypatch.setattr(windows, "default_browser", lambda: ("brave", "Brave"))
    assert windows.resolve_app_name("Web Browser") == ("brave", "Brave")
    assert windows.resolve_app_name("File Explorer") == ("explorer", "File Explorer")
    assert windows.resolve_app_name("Notepad") == ("Notepad", "Notepad")


def test_find_existing_window_matches_process_then_title(monkeypatch):
    wins = {1: app("Code.exe", "main.py - Visual Studio Code", 1),
            2: app("CalculatorApp.exe", "Calculator", 2),
            3: app("explorer.exe", "Program Manager", 3),
            4: app("notepad.exe", "notes - Notepad", 4)}
    monkeypatch.setattr(windows, "list_windows", lambda: [1, 2, 3, 4])
    monkeypatch.setattr(windows, "window_info", lambda h: wins[h])
    monkeypatch.setattr(windows, "_window_pid", lambda h: 999)
    assert _REAL_FIND("calculator").handle == 2
    assert _REAL_FIND("notepad").handle == 4
    assert _REAL_FIND("visual studio code").handle == 1   # stem "code" in the name
    assert _REAL_FIND("explorer") is None                # desktop shell is skipped
    assert _REAL_FIND("brave") is None


def test_find_existing_window_skips_own_process(monkeypatch):
    import os
    monkeypatch.setattr(windows, "list_windows", lambda: [1])
    monkeypatch.setattr(windows, "window_info", lambda h: app("python.exe", "Wisp", 1))
    monkeypatch.setattr(windows, "_window_pid", lambda h: os.getpid())
    assert _REAL_FIND("python") is None


def test_focus_window_escalates_until_foreground(monkeypatch):
    log = []
    monkeypatch.setattr(windows, "time", NS(sleep=lambda s: None))
    monkeypatch.setattr(windows, "_show_restored", lambda h: log.append("restore"))
    monkeypatch.setattr(windows, "_set_foreground", lambda h: log.append("set"))
    monkeypatch.setattr(windows, "_attach_and_focus", lambda h: log.append("attach"))
    monkeypatch.setattr(windows, "_alt_tap", lambda: log.append("alt"))
    monkeypatch.setattr(windows, "_is_foreground", lambda h: log.count("set") >= 2 and "alt" in log)
    assert windows.focus_window(5) is True
    assert log == ["restore", "set", "attach", "alt", "set"]


def test_focus_window_reports_failure(monkeypatch):
    monkeypatch.setattr(windows, "time", NS(sleep=lambda s: None))
    for n in ("_show_restored", "_set_foreground", "_attach_and_focus"):
        monkeypatch.setattr(windows, n, lambda h: None)
    monkeypatch.setattr(windows, "_alt_tap", lambda: None)
    monkeypatch.setattr(windows, "_is_foreground", lambda h: False)
    assert windows.focus_window(5) is False


# ---- macOS open_app / open_url ----

def test_mac_open_app_reports_how(monkeypatch):
    monkeypatch.setattr(mac, "subprocess", NS(run=lambda *a, **k: None))
    monkeypatch.setattr(mac, "time", NS(monotonic=lambda: 0.0, sleep=lambda s: None))
    monkeypatch.setattr(mac, "foreground_app", lambda: app("Safari", "x", 1))
    assert mac.open_app("Safari")["how"] == "switched"
    seq = iter([app("Code", "x", 1)] + [app("Safari", "x", 2)] * 5)
    monkeypatch.setattr(mac, "foreground_app", lambda: next(seq))
    assert mac.open_app("Safari")["how"] == "launched"


def test_mac_open_url(monkeypatch):
    ran = []
    monkeypatch.setattr(mac, "subprocess", NS(run=lambda cmd, **k: ran.append(cmd)))
    monkeypatch.setattr(mac, "time", NS(monotonic=lambda: 0.0, sleep=lambda s: None))
    seq = iter([app("Code", "x", 1)] + [app("Safari", "Apple", 2)] * 5)
    monkeypatch.setattr(mac, "foreground_app", lambda: next(seq))
    r = mac.open_url("https://apple.com")
    assert ran == [["open", "https://apple.com"]] and r["ok"] and r["how"] == "opened_url"
    assert mac.is_elevated(1) is False and mac.self_elevated() is False


# ---- 2. open_url ----

def test_build_url_variants():
    assert guards.build_url({"url": "https://a.com/x"}) == ("https://a.com/x", None)
    assert guards.build_url({"url": "example.com/p"}) == ("https://example.com/p", None)
    url, err = guards.build_url({"query": "how transformers work"})
    assert url == "https://www.google.com/search?q=how+transformers+work" and err is None
    url, _ = guards.build_url({"url": "transformers explained"})        # not a URL -> search
    assert url.startswith("https://www.google.com/search?q=transformers+explained")
    assert guards.build_url({"url": "file:///C:/x"})[1]
    assert guards.build_url({"url": "javascript:alert(1)"})[1]
    assert guards.build_url({})[1]


def test_windows_open_url_waits_for_browser(clock, monkeypatch):
    opened = []
    monkeypatch.setattr(windows, "_shell_open", opened.append)
    seq = iter([app("Code.exe", "VS", 1), app("Code.exe", "VS", 1), app("brave.exe", "Search - Brave", 9)])
    last = [None]

    def fg():
        try:
            last[0] = next(seq)
        except StopIteration:
            pass
        return last[0]
    monkeypatch.setattr(windows, "foreground_app", fg)
    r = windows.open_url("https://x.com")
    assert opened == ["https://x.com"] and r["ok"] and r["app"] == "brave.exe" and r["how"] == "opened_url"


def test_windows_open_url_fails_without_browser(clock, monkeypatch):
    monkeypatch.setattr(windows, "_shell_open", lambda u: None)
    monkeypatch.setattr(windows, "foreground_app", lambda: app("Code.exe", "VS", 1))
    r = windows.open_url("https://x.com", timeout=1)
    assert not r["ok"] and "browser" in r["error"]


def test_windows_open_url_oserror(monkeypatch):
    def boom(u):
        raise OSError("no handler")
    monkeypatch.setattr(windows, "_shell_open", boom)
    monkeypatch.setattr(windows, "foreground_app", lambda: None)
    assert not windows.open_url("https://x.com")["ok"]


def test_dispatch_open_url_routes_to_platform(monkeypatch):
    calls = []
    monkeypatch.setattr(dispatch_mod.plat, "open_url",
                        lambda url, timeout=6.0: calls.append((url, timeout)) or {"ok": True, "app": "b.exe"})
    monkeypatch.setattr(dispatch_mod, "_elevation_error", lambda: None)
    r = dispatch_mod.dispatch("open_url", {"query": "cats"}, None, "")
    assert r["ok"] and calls == [("https://www.google.com/search?q=cats", config.OPEN_URL_WAIT_SEC)]
    assert dispatch_mod.dispatch("open_url", {}, None, "")["ok"] is False
    assert dispatch_mod.dispatch("open_url", {"url": "ftp://x"}, None, "")["ok"] is False


def test_loop_uses_open_url_result_as_hint(setup, ctx):
    from tests.test_agent_elements import FakeObserver
    setup([reply([tc("open_url", {"query": "x"})]), reply([tc("done", {"summary": "s"})])])
    obs = FakeObserver()
    Rec(lambda n, a: {"ok": True, "app": "brave.exe"} if n == "open_url" else {"ok": True}).run(
        ctx, observer=obs)
    assert obs.calls[1][0] == "brave.exe" and obs.kwargs[1]["opened_app"] is True


# ---- 3. coordinate guard ----

def test_out_of_image_refusal_1024x576():
    f = coords.out_of_image_refusal
    assert f("click", {"x": 10, "y": 575}, 1024, 576) is None
    assert f("click", {"x": 1023, "y": 0}, 1024, 576) is None
    msg = f("click", {"x": 500, "y": 900}, 1024, 576)
    assert "y=900" in msg and "1024x576" in msg and "0-1000" in msg and "click_element" in msg
    assert f("click", {"x": 1024, "y": 5}, 1024, 576)
    assert f("click", {"x": -1, "y": 5}, 1024, 576)
    assert f("drag", {"x1": 1, "y1": 1, "x2": 5, "y2": 700}, 1024, 576)
    assert f("type_text", {"x": 9999}, 1024, 576) is None          # not a pixel tool
    assert f("click_element", {"id": "e1"}, 1024, 576) is None


def test_loop_never_dispatches_off_image_click(setup, ctx):
    client = setup([reply([tc("click", {"x": 500, "y": 900, "reason": "r"})]),
                    reply([tc("done", {"summary": "s"})])])
    rec = Rec()
    rec.run(ctx)
    assert [n for n, _ in rec.tools] == ["done"]
    tool_msg = [m for m in client.calls[1]["messages"] if isinstance(m, dict) and m.get("role") == "tool"][0]
    assert "outside the 1024x576 image" in json.loads(tool_msg["content"])["error"]


# ---- 4. editable role guard ----

@pytest.mark.parametrize("role", ["statictext", "text", "label", "image", "button", "group"])
def test_editable_refusal_blocks_non_editable(role):
    msg = guards.editable_refusal(el(role), "type")
    assert msg and "not editable" in msg and "type_text" in msg and role in msg
    assert guards.editable_refusal(el(role), "set_value")


@pytest.mark.parametrize("role", ["textfield", "textarea", "combobox", "searchfield", "document", "edit"])
def test_editable_refusal_allows_editable(role):
    assert guards.editable_refusal(el(role), "type") is None


def test_editable_refusal_ignores_other_actions():
    assert guards.editable_refusal(el("button"), "click") is None
    assert guards.editable_refusal(None, "type") is None


class _Obs:
    def __init__(self, role):
        self.role = role
        self.performed = []

    def element(self, i):
        return el(self.role, i, "OK")

    def target_point(self, i):
        return (5, 5)

    def label(self, i):
        return "lbl"

    def perform(self, i, a, t=None):
        self.performed.append((i, a, t))
        return {"ok": True}

    def find(self, t):
        return []


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.setattr(runner_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "SAFE_MODE", False)
    monkeypatch.setattr(runner_mod.tts, "speak", lambda *a, **k: None)
    cursor = MagicMock()
    cursor._visible = True
    cursor.move_to.side_effect = lambda x, y, on_done=None: on_done and on_done()
    r = AgentRunner(MagicMock(), cursor, MagicMock(), 1920, 1080)
    r._show_tooltip = MagicMock()
    AgentRunner._cancelled_flag.clear()
    AgentRunner._paused.clear()
    return r


def test_runner_refuses_type_into_label_without_pointer_fallback(runner):
    runner._observer = _Obs("statictext")
    res = runner._handle_tool("type_into", {"id": "e1", "target": "OK", "text": "7"}, lambda m: None)
    assert res["ok"] is False and "not editable" in res["error"]
    assert runner._observer.performed == [] and runner._steps == 0


def test_runner_allows_type_into_textfield(runner):
    runner._observer = _Obs("textfield")
    res = runner._handle_tool("type_into", {"id": "e1", "target": "OK", "text": "7"}, lambda m: None)
    assert res["ok"] is True and runner._observer.performed == [("e1", "type", "7")]


# ---- 5. repetition / no-progress ----

def test_progress_tracker_refuses_third_identical_failure():
    t = ProgressTracker()
    args = {"text": "Brave", "reason": "first"}
    for _ in range(config.REPEAT_FAIL_LIMIT):
        assert t.check("find_elements", args) is None
        t.record("find_elements", args, {"ok": True, "matches": []})
    msg = t.check("find_elements", {"text": "Brave", "reason": "different reason"})
    assert msg and "already failed 2 times" in msg and "open_url" in msg and "ask_user" in msg
    assert t.check("find_elements", {"text": "other"}) is None


def test_progress_tracker_success_resets_and_exemptions():
    t = ProgressTracker()
    for res in ({"ok": False}, {"ok": True}, {"ok": False}):
        t.record("click_element", {"id": "e1"}, res)
    assert t.check("click_element", {"id": "e1"}) is None
    for _ in range(5):
        t.record("screenshot", {}, {"ok": False})
        t.record("done", {}, {"ok": False})
    assert t.check("screenshot", {}) is None
    t.record("find_element", {"text": "x"}, {"ok": True, "found": False})
    t.record("find_element", {"text": "x"}, {"ok": True, "found": False})
    assert t.check("find_element", {"text": "x"})
    t.record("click", {"x": 1}, {"ok": True, "skipped": True})
    t.record("click", {"x": 1}, {"ok": True, "skipped": True})
    assert t.check("click", {"x": 1}) is None


def test_runner_blocks_third_identical_failure(runner):
    runner._observer = _Obs("button")
    runner._dispatch = MagicMock(return_value={"ok": False, "error": "nope"})
    args = {"keys": "ctrl+l"}
    for _ in range(2):
        assert runner._handle_tool("press_keys", args, lambda m: None)["error"] == "nope"
    res = runner._handle_tool("press_keys", args, lambda m: None)
    assert res["ok"] is False and "different approach" in res["error"]
    assert runner._dispatch.call_count == 2


def _snap(names):
    from a11y.tree import Snapshot
    return Snapshot(elements=[Element(id=f"e{i}", ref=f"r{i}", role="button", name=n, value=None, states=[],
                                      bounds=(0, 0, 5, 5), index=i) for i, n in enumerate(names)],
                    app="a", title="t", complete=True)


class _Prov:
    def __init__(self, snaps):
        self.snaps = list(snaps)

    def snapshot(self, hint=None):
        return self.snaps.pop(0) if len(self.snaps) > 1 else self.snaps[0]


def test_observer_nudges_after_unchanged_acting_turns(monkeypatch):
    monkeypatch.setattr(obs_mod, "_capture", NS(needs_recapture=lambda: False,
                                                capture_screen=lambda: (None, "S", (1, 1)),
                                                coord_space=NS(img_w=1, img_h=1)))
    monkeypatch.setattr(config, "A11Y_SETTLE_MAX_SEC", 0)
    ob = obs_mod.Observer(_Prov([_snap(list("abcdef"))]))
    assert "nudge" not in ob.observe()                                  # first look
    for i in range(config.NO_PROGRESS_STREAK - 1):
        assert "nudge" not in ob.observe(acted=True), i
    out = ob.observe(acted=True)
    assert "did not change the screen" in out["nudge"] and "ask_user" in out["nudge"]


def test_observer_streak_resets_when_list_changes(monkeypatch):
    monkeypatch.setattr(config, "A11Y_SETTLE_MAX_SEC", 0)
    same, other = _snap(list("abcdef")), _snap(list("abcdeg"))
    ob = obs_mod.Observer(_Prov([same]))
    ob.observe()
    for _ in range(config.NO_PROGRESS_STREAK - 1):
        ob.observe(acted=True)
    ob._provider = _Prov([other])
    assert "nudge" not in ob.observe(acted=True)
    ob._provider = _Prov([other])
    assert "nudge" not in ob.observe(acted=True)        # streak restarted at 1


def test_loop_appends_nudge_to_next_observation(setup, ctx):
    from tests.test_agent_elements import FakeObserver
    client = setup([reply([tc("click_element", {"id": "e1", "reason": "r"})]),
                    reply([tc("done", {"summary": "s"})])])

    class Nudging(FakeObserver):
        def observe(self, *a, **k):
            out = super().observe(*a, **k)
            if len(self.calls) > 1:
                out["nudge"] = "note: stuck"
            return out
    Rec().run(ctx, observer=Nudging())
    last_users = [m for m in client.calls[1]["messages"] if isinstance(m, dict) and m.get("role") == "user"]
    assert "note: stuck" in json.dumps(last_users[-1]["content"])


# ---- 6. ask_user ----

def test_ask_user_registry_flags():
    t = registry.get("ask_user")
    assert not t.changes_screen and not t.counts_as_step and not t.destructive
    u = registry.get("open_url")
    assert u.changes_screen and u.counts_as_step and u.keyboard


def test_ask_user_headless_has_no_user(runner):
    res = runner._handle_tool("ask_user", {"question": "Which profile?"}, lambda m: None)
    assert res == {"answer": None, "note": "no user available"} and runner._steps == 0


def test_dispatch_ask_user_fallback():
    assert dispatch_mod.dispatch("ask_user", {"question": "q"}, None, "") == {
        "answer": None, "note": "no user available"}


class _FakeDialog:
    answers = []
    placeholders = []

    def __init__(self, overlay, placeholder=""):
        _FakeDialog.placeholders.append(placeholder)

    def ask(self):
        return _FakeDialog.answers.pop(0)


@pytest.fixture
def ui_runner(runner, monkeypatch):
    import ui.input_dialog
    monkeypatch.setattr(ui.input_dialog, "InputDialog", _FakeDialog)
    monkeypatch.setattr(runner_mod, "Overlay", MagicMock)       # the MagicMock overlay counts as a real one
    _FakeDialog.placeholders = []
    return runner


def test_ask_user_returns_typed_answer(ui_runner):
    _FakeDialog.answers = ["Work profile"]
    res = ui_runner._handle_tool("ask_user", {"question": "Which profile?"}, lambda m: None)
    assert res == {"answer": "Work profile"} and _FakeDialog.placeholders == ["Which profile?"]
    assert ui_runner._steps == 0


def test_ask_user_dismissed_and_cancelled(ui_runner):
    _FakeDialog.answers = [None]
    assert ui_runner._handle_tool("ask_user", {"question": "q"}, lambda m: None) == {
        "answer": None, "note": "user dismissed"}
    _FakeDialog.answers = [None]
    AgentRunner._cancelled_flag.set()
    res = ui_runner._handle_tool("ask_user", {"question": "q2"}, lambda m: None)
    assert res["ok"] is False and "Cancelled" in res["error"]
    AgentRunner._cancelled_flag.clear()


# ---- 7. elevation ----

def _patch_fg(monkeypatch, elevated, self_elev=False, fg=True):
    monkeypatch.setattr(dispatch_mod.plat, "foreground_app",
                        lambda: app("Taskmgr.exe", "Task Manager", 3) if fg else None)
    monkeypatch.setattr(dispatch_mod.plat, "is_elevated", lambda h: elevated)
    monkeypatch.setattr(dispatch_mod.plat, "self_elevated", lambda: self_elev)


def test_elevation_error_blocks_input_tools(monkeypatch):
    _patch_fg(monkeypatch, elevated=True)
    calls = []
    monkeypatch.setattr(dispatch_mod.t_actions, "click", lambda *a: calls.append(a) or {"ok": True})
    r = dispatch_mod.dispatch("click", {"x": 1, "y": 2}, None, "")
    assert r["ok"] is False and r["elevated"] is True and "administrator" in r["error"]
    assert "Taskmgr.exe" in r["error"] and "done()" in r["error"] and not calls


def test_elevation_error_not_raised_when_not_needed(monkeypatch):
    monkeypatch.setattr(dispatch_mod.t_actions, "click", lambda *a: {"ok": True})
    _patch_fg(monkeypatch, elevated=False)
    assert dispatch_mod.dispatch("click", {"x": 1, "y": 2}, None, "")["ok"] is True
    _patch_fg(monkeypatch, elevated=True, self_elev=True)       # Wisp is admin too
    assert dispatch_mod.dispatch("click", {"x": 1, "y": 2}, None, "")["ok"] is True
    _patch_fg(monkeypatch, elevated=True, fg=False)
    assert dispatch_mod.dispatch("click", {"x": 1, "y": 2}, None, "")["ok"] is True


def test_open_app_into_elevated_window_is_an_error(monkeypatch):
    monkeypatch.setattr(dispatch_mod.plat, "open_app", lambda n: {"ok": True, "app": "Taskmgr.exe"})
    _patch_fg(monkeypatch, elevated=True)
    r = dispatch_mod.dispatch("open_app", {"name": "Task Manager"}, None, "")
    assert r["ok"] is False and "administrator" in r["error"]


def test_windows_is_elevated_uses_pid_token(monkeypatch):
    monkeypatch.setattr(windows, "_window_pid", lambda h: 77)
    monkeypatch.setattr(windows, "_pid_elevated", lambda pid: pid == 77)
    assert windows.is_elevated(5) is True
    monkeypatch.setattr(windows, "_pid_elevated", lambda pid: None)       # unknown -> not elevated
    assert windows.is_elevated(5) is False
    assert windows.self_elevated() is False


def test_windows_is_elevated_never_raises(monkeypatch):
    def boom(h):
        raise OSError
    monkeypatch.setattr(windows, "_window_pid", boom)
    assert windows.is_elevated(5) is False


# ---- 8. operator control ----

@pytest.fixture
def ctl(tmp_path, monkeypatch):
    monkeypatch.setattr(control, "_dir", lambda: str(tmp_path))
    alive = {"pids": set()}
    from wisp_platform import plat
    monkeypatch.setattr(plat, "pid_alive", lambda pid: pid in alive["pids"])
    return alive


def _status(pid, state, since=None):
    control._write_json(control.status_path(), {"pid": pid, "state": state, "since": since or time.time()})


def test_status_roundtrip_and_clear(ctl):
    import os
    control.write_status("RUNNING")
    data = json.loads(open(control.status_path(), encoding="utf-8").read())
    assert data["pid"] == os.getpid() and data["state"] == "RUNNING" and data["since"] > 0
    control.clear_status()
    assert not os.path.exists(control.status_path())


def test_clear_status_leaves_other_instances_file(ctl):
    _status(123456, "IDLE")
    control.clear_status()
    assert control._read_json(control.status_path())["pid"] == 123456


def test_read_status_drops_stale_pid(ctl):
    _status(111, "IDLE")
    assert control.read_status() is None
    assert control._read_json(control.status_path()) is None


def test_describe():
    assert control.describe(None) == "Wisp is not running."
    assert "RUNNING for 5s" in control.describe({"pid": 1, "state": "RUNNING", "since": 95}, now=100)


def test_stop_refuses_when_busy_without_force(ctl):
    ctl["pids"].add(5)
    _status(5, "RUNNING")
    out = []
    assert control.stop(force=False, wait_sec=0.2, say=out.append) == 2
    assert "busy" in out[0] and "RUNNING" in out[0]
    assert control._read_json(control.stop_path()) is None


def test_stop_idle_requests_and_waits_for_exit(ctl):
    ctl["pids"].add(5)
    _status(5, "IDLE")
    out = []

    def exit_soon():
        for _ in range(100):
            if control._read_json(control.stop_path()):
                ctl["pids"].discard(5)
                return
            time.sleep(0.01)
    th = threading.Thread(target=exit_soon)
    th.start()
    assert control.stop(wait_sec=3, say=out.append) == 0
    th.join()
    assert out == ["Wisp stopped."]


def test_stop_force_when_busy_and_timeout(ctl):
    ctl["pids"].add(5)
    _status(5, "RUNNING")
    out = []
    assert control.stop(force=True, wait_sec=0.3, say=out.append) == 3
    assert control._read_json(control.stop_path()) is None          # stale request cleaned up
    assert "did not exit" in out[0]


def test_stop_when_not_running(ctl):
    out = []
    assert control.stop(say=out.append) == 0 and out == ["Wisp is not running."]


def test_cli_dispatch(ctl):
    out = []
    assert control.cli(["--status"], say=out.append) == 1 and out == ["Wisp is not running."]
    assert control.cli(["--stop", "--force"], say=out.append) == 0
    assert control.cli([], say=out.append) is None


def test_stop_watcher_calls_back_once_and_ignores_other_pid(ctl):
    import os
    got = []
    control._write_json(control.stop_path(), {"pid": os.getpid(), "force": False})   # stale: removed at start
    control.start_stop_watcher(got.append, poll_sec=0.01)
    control._write_json(control.stop_path(), {"pid": os.getpid() + 1, "force": True})
    time.sleep(0.1)
    assert got == []
    control.request_stop(os.getpid(), True)
    for _ in range(100):
        if got:
            break
        time.sleep(0.01)
    assert len(got) == 1 and got[0]["force"] is True
    assert control._read_json(control.stop_path()) is None


def test_fsm_change_writes_status(ctl, monkeypatch):
    from core.app_state import AppFSM, AppState
    fsm = AppFSM(on_change=lambda old, new: control.write_status(new.name))
    fsm.transition(AppState.ACTIVATED)
    assert control._read_json(control.status_path())["state"] == "ACTIVATED"


# ---- prompts ----

def test_prompts_cover_new_failure_classes():
    from ai import prompts
    for p in (prompts.SYSTEM_PROMPT, prompts.SYSTEM_PROMPT_ELEMENTS):
        assert "open_url" in p and "ask_user" in p and "Guest" in p and "0-1000" in p
        assert "NEVER repeat a call that failed twice" in p and "administrator" in p
    assert "type_into/set_value only work on editable" in prompts.SYSTEM_PROMPT_ELEMENTS
