"""Offline tests for the bench harness. Fakes only: no real input/windows/network."""
import csv
import sys
from pathlib import Path

import pytest

from bench import run_bench as rb
from bench import tasks as T


@pytest.fixture
def patcher():
    p = rb.Patcher()
    yield p
    p.restore()


@pytest.fixture
def dry(patcher):
    """Wisp loaded from this repo with all dry-run fakes installed."""
    wisp = rb.load_wisp(rb.REPO_ROOT, patcher)
    counter = rb.install_call_counter(wisp, patcher)
    rb.install_dry_run(wisp, patcher)
    return wisp, counter


def read(path):
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def go(dry, tasks, out, runs=1, label="t"):
    wisp, counter = dry
    return rb.run_bench(wisp, counter, tasks, runs, label, "abc1234", out,
                        settle_sec=0)


class HookTask(T.Task):
    """Records hook order; configurable failures."""
    def __init__(self, id_, log, pre=None, check=(True, "ok")):
        self.id, self.log, self._pre, self._check = id_, log, pre, check

    def prompt(self, token): return f"do {self.id} {token}"
    def precheck(self):
        self.log.append((self.id, "precheck"))
        if self._pre:
            raise self._pre
    def check(self):
        self.log.append((self.id, "check"))
        return self._check
    def cleanup(self): self.log.append((self.id, "cleanup"))
    def finalize(self): self.log.append((self.id, "finalize"))


def test_dry_run_all_tasks_two_runs(dry, tmp_path):
    out = tmp_path / "r.csv"
    log = []
    tasks = T.build_fake_tasks(T.ALL_TASKS, log)
    go(dry, tasks, out, runs=2, label="dry")
    rows = read(out)
    assert list(rows[0].keys()) == rb.COLUMNS
    assert len(rows) == 2 * len(T.ALL_TASKS)
    for r in rows:
        assert r["model_calls"] == "2"
        assert r["success"] == "True"
        assert r["commit"] == "abc1234"
        assert r["label"] == "dry"
        assert r["steps"] == "1"          # one click, done() not counted
        assert r["cancelled"] == "False"
    # only recorders were hit, never real input
    assert [a[0] for a in dry[0].dry_actions] == ["click"] * (2 * len(T.ALL_TASKS))


def test_hook_order_per_run(dry, tmp_path):
    log = []
    go(dry, [HookTask("a", log)], tmp_path / "r.csv")
    assert log == [("a", "precheck"), ("a", "check"), ("a", "cleanup"), ("a", "finalize")]


def test_cleanup_runs_when_agent_raises(dry, tmp_path, monkeypatch):
    wisp, _ = dry
    def boom(*a, **k): raise RuntimeError("agent exploded")
    monkeypatch.setattr(wisp.AgentRunner, "run", boom)
    log = []
    rows = go(dry, [HookTask("a", log)], tmp_path / "r.csv")
    assert ("a", "cleanup") in log and ("a", "check") not in log
    assert rows[0]["success"] is False and "agent exploded" in rows[0]["error"]


def test_precheck_failure_skips_run_but_others_continue(dry, tmp_path):
    log = []
    bad = HookTask("bad", log, pre=T.PrecheckFailed("close Notepad first"))
    good = HookTask("good", log)
    rows = go(dry, [bad, good], tmp_path / "r.csv", runs=2)
    assert [r["task"] for r in rows] == ["bad", "bad", "good", "good"]
    assert all(r["success"] is False and "close Notepad first" in r["notes"]
               for r in rows[:2])
    assert all(r["success"] is True for r in rows[2:])
    assert ("bad", "check") not in log                  # agent+check skipped
    assert rows[0]["model_calls"] == ""


@pytest.mark.parametrize("result", [None, (False, "could not verify: x"), "weird", (None, "n")])
def test_unverifiable_check_is_failure(dry, tmp_path, result):
    rows = go(dry, [HookTask("a", [], check=result)], tmp_path / "r.csv")
    assert rows[0]["success"] is False
    assert "could not verify" in rows[0]["notes"]


def test_check_raising_is_failure(dry, tmp_path):
    class Raises(HookTask):
        def check(self): raise OSError("uia gone")
    rows = go(dry, [Raises("a", [])], tmp_path / "r.csv")
    assert rows[0]["success"] is False and "could not verify" in rows[0]["notes"]


class FakeNightLight:
    def __init__(self, state):
        self.state, self.sets = state, []
    def read(self): return self.state
    def set(self, on):
        self.sets.append(on); self.state = on; return True


def test_nightlight_original_restored_even_if_task_raises(dry, tmp_path, monkeypatch):
    wisp, _ = dry
    fake = FakeNightLight(True)               # user's original state: ON
    nl = T.NightLightTask(read=fake.read, set_=fake.set)
    def boom(*a, **k): raise RuntimeError("boom")
    monkeypatch.setattr(wisp.AgentRunner, "run", boom)
    rows = go(dry, [nl], tmp_path / "r.csv", runs=2)
    assert all(r["success"] is False for r in rows)
    assert nl.original is True
    assert fake.state is True                 # restored at the very end
    assert fake.sets[-1] is True


def test_nightlight_check_and_unreadable(dry, tmp_path):
    fake = FakeNightLight(False)
    nl = T.NightLightTask(read=fake.read, set_=fake.set)
    assert nl.check() == (False, "night light still off")
    fake.state = True
    assert nl.check()[0] is True
    fake.state = None
    ok, note = nl.check()
    assert ok is False and "could not verify" in note
    # unreadable at precheck -> skipped run, nothing recorded/restored
    nl2 = T.NightLightTask(read=lambda: None, set_=fake.set)
    with pytest.raises(T.PrecheckFailed):
        nl2.precheck()
    nl2.cleanup(); nl2.finalize()
    assert fake.sets == []


def test_notepad_precheck_cleanup_and_check():
    running = {1}
    killed = []
    np = T.NotepadTask(pids_fn=lambda: set(running), texts_fn=lambda: [],
                       terminate_fn=killed.extend)
    with pytest.raises(T.PrecheckFailed):
        np.precheck()
    np.cleanup()                               # precheck incomplete -> no kill
    assert killed == []
    running.clear()
    prompt = np.prompt("t123r1")
    assert prompt.endswith("Wisp benchmark t123r1")
    np.precheck()
    assert np.check()[0] is False and "could not verify" in np.check()[1]
    np._texts = lambda: ["junk\r\nWisp benchmark t123r1\r\n"]
    assert np.check()[0] is True
    np._texts = lambda: ["Wisp benchmark t123r12"]      # near-miss token
    assert np.check()[0] is False
    running.update({7, 8})
    np.cleanup()
    assert set(killed) == {7, 8}


def test_explorer_only_closes_new_windows():
    wins = {10: "Downloads", 11: "Pictures"}
    closed = []
    ex = T.ExplorerTask(list_fn=lambda: dict(wins), close_fn=closed.append)
    ex.precheck()
    assert ex.check()[0] is False
    wins[12] = "Documents - File Explorer"
    assert ex.check()[0] is True
    ex.cleanup()
    assert closed == [12]
    wins2 = {1: "Documents"}
    with pytest.raises(T.PrecheckFailed):
        T.ExplorerTask(list_fn=lambda: wins2).precheck()
    assert T.ExplorerTask(list_fn=lambda: {}).check()[1].startswith("could not verify")


def test_wisp_root_first_on_sys_path(tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "path", ["x", str(tmp_path.resolve()), "y"])
    got = rb.prepend_sys_path(tmp_path)
    assert sys.path[0] == got == str(tmp_path.resolve())
    assert sys.path.count(got) == 1


def test_load_wisp_rejects_other_root(patcher, tmp_path):
    with pytest.raises(RuntimeError):
        rb.load_wisp(tmp_path, patcher)


def test_patcher_restores_classmethod(patcher):
    from executor.runner import AgentRunner
    before = vars(AgentRunner)["_ensure_poller"]
    patcher.set(AgentRunner, "_ensure_poller", classmethod(lambda cls: None))
    patcher.restore()
    assert vars(AgentRunner)["_ensure_poller"] is before


def _rows(label, task, secs, calls, oks):
    return [{"label": label, "task": task, "seconds": str(s), "model_calls": str(c),
             "success": str(o)} for s, c, o in zip(secs, calls, oks)]


def test_summary_and_compare(tmp_path):
    a = _rows("old", "notepad", [10, 20, 30], [4, 6, 8], [True, True, False])
    b = _rows("new", "notepad", [5, 7], [2, 4], [True, True])
    s = rb.summarize(a)["notepad"]
    assert s["median_seconds"] == 20 and s["median_calls"] == 6
    assert s["median_seconds_ok"] == 15 and s["success_rate"] == pytest.approx(2 / 3)
    # skipped rows (blank seconds) don't distort medians
    s2 = rb.summarize(a + [{"label": "old", "task": "notepad", "seconds": "",
                            "model_calls": "", "success": "False"}])["notepad"]
    assert s2["median_seconds"] == 20

    p = tmp_path / "all.csv"
    rb.append_rows(p, [{**r, "run": 1} for r in a + b])
    rb.append_rows(p, [])                                  # header not duplicated
    groups = rb.build_groups([], str(p))
    assert list(groups) == ["old", "new"]
    text = rb.format_compare(groups)
    assert "delta new vs old: -14.00s" in text
    g2 = rb.build_groups([f"{p}:new"], "unused")
    assert list(g2) == ["new"]
    assert rb.parse_compare_spec(r"C:\x\a.csv") == (r"C:\x\a.csv", None)
    assert rb.parse_compare_spec(r"C:\x\a.csv:lbl") == (r"C:\x\a.csv", "lbl")


def test_cli_dry_run_end_to_end(tmp_path, capsys):
    out = tmp_path / "d.csv"
    rc = rb.main(["--dry-run", "--runs", "1", "--label", "dry", "--out", str(out)])
    assert rc == 0
    assert len(read(out)) == len(T.ALL_TASKS)
    assert "med calls" in capsys.readouterr().out
    assert rb.main(["--compare", "--out", str(out)]) == 0


def test_csv_appends_across_invocations(tmp_path):
    out = tmp_path / "d.csv"
    rb.main(["--dry-run", "--runs", "1", "--tasks", "notepad", "--out", str(out)])
    rb.main(["--dry-run", "--runs", "1", "--tasks", "notepad", "--out", str(out)])
    assert len(read(out)) == 2
    assert out.read_text(encoding="utf-8").count("timestamp") == 1


def test_import_first_falls_back_to_old_tag_layout(tmp_path, monkeypatch):
    """Old Wisp tags use the pre-split module names: import_first must find them."""
    for pkg, mod, body in (("legacy_a", "agent", "def _call_with_retry(): pass\n"),
                           ("legacy_e", "agent_runner", "class AgentRunner: pass\n")):
        (tmp_path / pkg).mkdir()
        (tmp_path / pkg / "__init__.py").write_text("")
        (tmp_path / pkg / f"{mod}.py").write_text(body)
    monkeypatch.syspath_prepend(str(tmp_path))
    llm = rb.import_first("legacy_a.llm", "legacy_a.agent")
    runner = rb.import_first("legacy_e.runner", "legacy_e.agent_runner")
    assert hasattr(llm, "_call_with_retry") and hasattr(runner, "AgentRunner")
    assert rb.import_first("legacy_a.agent", "legacy_a.llm") is llm       # new path wins when present


def test_import_first_does_not_hide_broken_dependencies(tmp_path, monkeypatch):
    (tmp_path / "brokenpkg").mkdir()
    (tmp_path / "brokenpkg" / "__init__.py").write_text("")
    (tmp_path / "brokenpkg" / "new.py").write_text("import no_such_dependency_xyz\n")
    (tmp_path / "brokenpkg" / "old.py").write_text("")
    monkeypatch.syspath_prepend(str(tmp_path))
    with pytest.raises(ModuleNotFoundError, match="no_such_dependency_xyz"):
        rb.import_first("brokenpkg.new", "brokenpkg.old")


def test_show_ui_flag_parses_and_dry_run_rejects_it(capsys):
    with pytest.raises(SystemExit) as e:
        rb.main(["--dry-run", "--show-ui"])
    assert e.value.code == 2
    assert "--show-ui" in capsys.readouterr().err


def test_show_ui_in_help(capsys):
    with pytest.raises(SystemExit):
        rb.main(["--help"])
    assert "--show-ui" in capsys.readouterr().out


def test_without_show_ui_run_once_uses_fakes(monkeypatch):
    """No wisp.ui -> run_once builds the Fake overlay/cursor/spinner (no Qt)."""
    seen = {}

    class R:
        _cancelled_flag = __import__("threading").Event()
        def __init__(self, *a): seen["ui"] = a[:3]
        def run(self, *a, **k): return 0

    cs = type("CS", (), {"screen_w": 1920, "screen_h": 1080})()
    wisp = type("W", (), {})()
    wisp.AgentRunner = R
    wisp.config = type("C", (), {})()
    wisp.capture = type("Cap", (), {"capture_screen": staticmethod(lambda: (None, "", None)),
                                    "coord_space": cs})()
    wisp.detector = type("D", (), {"detect": staticmethod(lambda: None)})()
    from bench.fakes import FakeOverlay, FakeCursor, FakeSpinner
    task = type("T", (), {"id": "t", "prompt": lambda s, tok: "p", "precheck": lambda s: None,
                          "check": lambda s: (True, "ok"), "cleanup": lambda s: None})()
    rb.run_once(wisp, {"n": 0}, task, 1, "l", "c")
    assert [type(x) for x in seen["ui"]] == [FakeOverlay, FakeCursor, FakeSpinner]
    wisp.ui = ("O", "C", "S")
    rb.run_once(wisp, {"n": 0}, task, 1, "l", "c")
    assert seen["ui"] == ("O", "C", "S")
