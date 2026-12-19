# tests/test_bench_mac.py — offline tests for the macOS bench tasks and the mac probe (osascript and agent-desktop faked).
# Rule: never calls real osascript, agent-desktop or pyobjc; runs on every OS.
import pytest

from bench import mac_probe, run_bench as rb, tasks as T, tasks_mac as M
from bench.fakes import FakeMacWorld


# ----------------------------------------------------------------- TextEdit

def test_textedit_happy_path_and_cleanup_only_closes_token_docs():
    w = FakeMacWorld(textedit_docs=["user notes"], textedit_running=True)
    t = M.TextEditTask(run=w.run, force=True)
    prompt = t.prompt("t1r1")
    assert prompt.endswith("Wisp benchmark t1r1") and prompt.startswith("Open TextEdit")
    t.precheck()
    assert t.check()[0] is False                      # token not typed yet
    w.agent_does("textedit", "t1r1")
    assert t.check() == (True, "token line found")
    t.cleanup()
    assert w.docs == ["user notes"]                   # user's document untouched
    assert any('contains "t1r1") saving no' in s for s in w.scripts)
    t.finalize()
    assert w.textedit_running                         # user had it open: never quit


def test_textedit_precheck_refuses_existing_documents_unless_force():
    w = FakeMacWorld(textedit_docs=["precious"])
    with pytest.raises(T.PrecheckFailed):
        M.TextEditTask(run=w.run).precheck()
    t = M.TextEditTask(run=w.run)
    with pytest.raises(T.PrecheckFailed):
        t.precheck()
    t.cleanup()                                       # precheck incomplete -> touches nothing
    assert w.docs == ["precious"]
    assert not any("saving no" in s for s in w.scripts)
    M.TextEditTask(run=w.run, force=True).precheck()  # --force accepted


def test_textedit_quits_only_if_wisp_launched_it_and_no_docs_left():
    w = FakeMacWorld()                                # TextEdit not running
    t = M.TextEditTask(run=w.run)
    t.prompt("t2r1"); t.precheck()
    assert t.was_running is False
    w.agent_does("textedit", "t2r1")
    t.cleanup()
    t.precheck()                                      # 2nd run: running with 0 docs is fine
    assert t.was_running is False                     # recorded at the first precheck only
    w.docs.append("something the user typed meanwhile")
    t.finalize()
    assert w.textedit_running                         # a document is open -> do not quit
    w.docs.clear()
    t.finalize()
    assert not w.textedit_running


def test_textedit_check_fails_loudly_and_rejects_near_miss_token():
    w = FakeMacWorld()
    t = M.TextEditTask(run=w.run)
    t.prompt("t3r1"); t.precheck()
    ok, note = t.check()                              # not running
    assert not ok and "could not verify" in note
    w.textedit_running = True
    assert "could not verify" in t.check()[1]         # running, no documents
    w.docs.append("Wisp benchmark t3r12")
    assert t.check()[0] is False
    w.docs.append("Wisp benchmark t3r1\nmore")
    assert t.check()[0] is True

    def boom(script): raise M.OsascriptError("not authorised")
    t._run = boom
    assert "could not verify" in t.check()[1]


def test_textedit_rejects_unsafe_token():
    with pytest.raises(ValueError):
        M.TextEditTask(run=lambda s: "").prompt('x" & (do shell script "id") & "')


# ----------------------------------------------------------------- Finder

def test_finder_only_closes_new_windows():
    w = FakeMacWorld(finder={10: "Downloads", 11: "Pictures"})
    t = M.FinderDocumentsTask(run=w.run)
    t.precheck()
    assert t.check()[0] is False
    w.agent_does("finder", "")
    assert t.check()[0] is True
    t.cleanup()
    assert w.finder == {10: "Downloads", 11: "Pictures"}
    assert not any("id 10" in s or "id 11" in s for s in w.scripts)


def test_finder_precheck_and_unverifiable():
    with pytest.raises(T.PrecheckFailed):
        M.FinderDocumentsTask(run=FakeMacWorld(finder={1: "Documents"}).run).precheck()
    ok, note = M.FinderDocumentsTask(run=FakeMacWorld(finder={}).run).check()
    assert not ok and note.startswith("could not verify")
    t = M.FinderDocumentsTask(run=FakeMacWorld().run)
    t.cleanup()                                       # no precheck -> nothing closed


# ----------------------------------------------------------------- Night Shift

def test_find_night_shift_toggle():
    w = FakeMacWorld(night_on=True)
    assert M.find_night_shift_toggle(w.snapshot()) == ("@s:e1", True)
    w.night_on = False
    assert M.find_night_shift_toggle(w.snapshot()) == ("@s:e1", False)
    assert M.find_night_shift_toggle({"tree": {"role": "window", "children": []}}) is None


def test_nightshift_restores_original_and_announces_once():
    w = FakeMacWorld(night_on=True)                   # the user's original: ON
    said = []
    t = M.NightShiftTask(w.snapshot, w.toggle, close_fn=lambda: said.append("closed"),
                         say=said.append)
    t.precheck()                                      # turns it off for the run
    assert w.night_on is False and t.original is True
    w.agent_does("nightshift", "")
    assert t.check() == (True, "night shift on")
    t.cleanup()
    assert w.night_on is False
    t.precheck(); t.cleanup()
    t.finalize()
    assert w.night_on is True                         # restored
    assert sum("will toggle" in s for s in said) == 1 and said[-1] == "closed"


def test_nightshift_unreadable_skips_and_changes_nothing():
    w = FakeMacWorld()
    toggles = []
    t = M.NightShiftTask(lambda: {"tree": {"role": "window"}}, toggles.append,
                         close_fn=lambda: None, say=lambda m: None)
    with pytest.raises(T.PrecheckFailed):
        t.precheck()
    t.cleanup(); t.finalize()
    assert toggles == []
    assert "could not verify" in t.check()[1]


# ----------------------------------------------------------------- default osascript + tables

def test_default_osascript_goes_through_subprocess_run(monkeypatch):
    w = FakeMacWorld(textedit_docs=["a"])
    calls = []
    monkeypatch.setattr(M.subprocess, "run",
                        lambda argv, **kw: calls.append(argv) or w.subprocess_run(argv, **kw))
    t = M.TextEditTask(force=True)
    t.prompt("t4r1"); t.precheck()
    assert calls[0][:2] == ["osascript", "-e"]
    w.agent_does("textedit", "t4r1")
    assert t.check()[0] is True
    t.cleanup()
    assert w.docs == ["a"]


def test_osascript_error_raises(monkeypatch):
    from types import SimpleNamespace as NS
    monkeypatch.setattr(M.subprocess, "run", lambda *a, **k: NS(returncode=1, stdout="", stderr="boom"))
    with pytest.raises(M.OsascriptError, match="boom"):
        M.osascript("x")


def test_task_tables_by_platform():
    assert T.default_task_names("win32") == ["notepad", "nightlight", "explorer", "calculator"]
    assert T.default_task_names("darwin") == ["textedit", "finder"]       # nightshift is opt-in
    assert "nightshift" in T.task_table("darwin") and "nightshift" not in T.default_task_names("darwin")
    assert isinstance(T.build_live_tasks(["textedit"], force=True, platform="darwin")[0], M.TextEditTask)
    assert T.build_live_tasks(["textedit"], force=True, platform="darwin")[0].force is True
    with pytest.raises(ValueError):
        T.build_live_tasks(["notepad"], platform="darwin")


# ----------------------------------------------------------------- dry run with mac names

def test_dry_run_exercises_mac_tasks_offline(tmp_path):
    patcher = rb.Patcher()
    try:
        wisp = rb.load_wisp(rb.REPO_ROOT, patcher)
        counter = rb.install_call_counter(wisp, patcher)
        rb.install_dry_run(wisp, patcher)
        log = []
        tasks = T.build_fake_tasks(["textedit", "finder", "nightshift"], log)
        out = tmp_path / "r.csv"
        rows = rb.run_bench(wisp, counter, tasks, 2, "dry", "abc1234", out, settle_sec=0)
    finally:
        patcher.restore()
    assert [r["task"] for r in rows] == ["textedit"] * 2 + ["finder"] * 2 + ["nightshift"] * 2
    assert all(r["success"] is True for r in rows), [r["notes"] for r in rows]
    assert ("textedit", "finalize") in log


# ----------------------------------------------------------------- probe helpers

def test_probe_help_and_non_mac_exit(monkeypatch, capsys):
    with pytest.raises(SystemExit) as e:
        mac_probe.main(["--help"])
    assert e.value.code == 0
    monkeypatch.setattr(mac_probe.sys, "platform", "win32")
    assert mac_probe.main([]) == 0
    assert "macOS-only" in capsys.readouterr().out


def test_bounds_and_roundtrip_helpers():
    vs = (0, 0, 100, 100)
    rows = [{"bounds": {"x": 0, "y": 0, "width": 10, "height": 10}},      # inside
            {"bounds": {"x": 500, "y": 0, "width": 10, "height": 10}},    # outside
            {"bounds": None}]
    assert mac_probe.bounds_inside_fraction(rows, vs) == (1, 2)
    assert mac_probe.roundtrip_ok(1.125, (100, 100), (101, 99))
    assert not mac_probe.roundtrip_ok(1.125, (100, 100), (104, 100))
    rep = mac_probe.Report(out=lambda m: None)
    rep.check(True, "a"); rep.check(False, "b"); rep.add("INFO", "c")
    assert rep.counts() == {"PASS": 1, "FAIL": 1, "INFO": 1, "SKIP": 0}
