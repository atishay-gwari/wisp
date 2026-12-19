# tests/test_guards.py — window-close guard, opening-apps prompt rule, bench log safety, file logging.
# Used by: pytest.
# Rule: offline only; no input is ever sent.

import logging
import os
from types import SimpleNamespace

import pytest

from executor import guards
from executor.runner import AgentRunner
from executor.progress import ProgressTracker

OPEN = "Open Notepad and type hi"


@pytest.mark.parametrize("keys", ["alt+f4", "ALT + F4", "ctrl+w", "Control-Shift-W", "ctrl+q"])
def test_closers_refused(keys):
    err = guards.closing_refusal(keys, OPEN, "win32")
    assert err and err.startswith("refused:") and "open_app(" in err


def test_cmd_closers_refused_on_darwin():
    for k in ("cmd+w", "Command+Q", "win+q"):
        err = guards.closing_refusal(k, OPEN, "darwin")
        assert err and "open_app(" in err
    assert guards.closing_refusal("cmd+q", OPEN, "win32") is not None  # in set regardless


@pytest.mark.parametrize("task", ["close this window", "quit Notepad", "Exit the app"])
def test_allowed_when_task_asks(task):
    assert guards.closing_refusal("alt+f4", task, "win32") is None


@pytest.mark.parametrize("keys", ["ctrl+c", "win", "alt+tab", "ctrl+s", "enter"])
def test_harmless_allowed(keys):
    assert guards.closing_refusal(keys, OPEN, "win32") is None


def test_win_combo_not_cmd_on_windows():
    assert guards.normalize_combo("win+q", "win32") == "win+q"
    assert guards.closing_refusal("win+q", OPEN, "win32") is None


def test_runner_refuses_without_dispatch(monkeypatch):
    r = AgentRunner.__new__(AgentRunner)
    r._task = OPEN
    r._steps = 0
    r._progress = ProgressTracker()
    called = []
    monkeypatch.setattr(r, "_dispatch", lambda *a: called.append(a) or {"ok": True})
    logs = []
    res = r._handle_tool("press_keys", {"keys": "alt+f4"}, logs.append)
    assert res["ok"] is False and res["error"].startswith("refused:")
    assert not called and r._steps == 0 and logs


def test_prompts_have_opening_apps_rule():
    from ai import prompts
    for p in (prompts.SYSTEM_PROMPT, prompts.SYSTEM_PROMPT_ELEMENTS):
        assert 'open_app("<app name>")' in p and "ONE step" in p
        assert 'press_keys("win")' not in p
        assert "Never close, minimize or quit" in p
    assert "Open Notepad and type hello" in prompts.SYSTEM_PROMPT_ELEMENTS
    assert 'open_app(name="Notepad")' in prompts.SYSTEM_PROMPT_ELEMENTS
    assert "BATCH steps" in prompts.SYSTEM_PROMPT_ELEMENTS


def test_bench_log_callback_errors_do_not_abort(monkeypatch, tmp_path):
    from bench import run_bench as rb
    from tests.test_bench import HookTask
    patcher = rb.Patcher()
    try:
        wisp = rb.load_wisp(rb.REPO_ROOT, patcher)
        counter = rb.install_call_counter(wisp, patcher)
        rb.install_dry_run(wisp, patcher)

        real_print = print

        def boom(*a, **k):
            if a and (str(a[0]).startswith("    [") or "\u2192" in str(a[0])):  # agent log lines
                raise UnicodeEncodeError("charmap", "\u2192", 0, 1, "x")
            real_print(*a, **k)
        monkeypatch.setattr("builtins.print", boom)
        rows = rb.run_bench(wisp, counter, [HookTask("a", [])], 1, "t", "abc",
                            tmp_path / "r.csv", settle_sec=0, verbose=True)
        monkeypatch.undo()
        assert rows and rows[0]["error"] == ""
    finally:
        patcher.restore()


def test_logging_writes_utf8_file(tmp_path):
    from core import logging_setup
    root = logging.getLogger()
    saved = list(root.handlers)
    try:
        for h in saved:
            root.removeHandler(h)
        logging_setup.setup_logging(str(tmp_path))
        logging.getLogger("t").info("arrow \u2192 ok")
        for h in root.handlers:
            h.flush()
        text = (tmp_path / "logs" / "app.log").read_text(encoding="utf-8")
        assert "arrow \u2192 ok" in text
    finally:
        for h in list(root.handlers):
            root.removeHandler(h)
            h.close()
        for h in saved:
            root.addHandler(h)


def test_windows_hotkey_is_alt_space_and_parses():
    from pynput import keyboard as kb
    import config
    expected = "<cmd>+<shift>+<space>" if __import__("sys").platform == "darwin" else "<alt>+<space>"
    assert config.HOTKEY == expected
    assert kb.HotKey.parse("<alt>+<space>")


# ---- target_mismatch (element action must name the element it picked) ----

def _el(role, name, value=None, id="e11"):
    from a11y.tree import Element
    return Element(id=id, ref="r", role=role, name=name, value=value, states=[],
                   bounds=(0, 0, 10, 10), index=0)


def test_target_mismatch_refuses_night_light_vs_thumbs_up():
    err = guards.target_mismatch(_el("switch", "Thumbs up, good response"), "Night light")
    assert err == ('refused: e11 is switch "Thumbs up, good response", not "Night light". '
                   'Use the id whose name matches, or find_elements("Night light").')


@pytest.mark.parametrize("role,name,target", [
    ("switch", "Night light", "Night light"),
    ("textfield", "Text editor", "Text editor"),
    ("switch", "Night light", "night-light switch"),
    ("button", "Save", "Save button"),
])
def test_target_mismatch_accepts(role, name, target):
    assert guards.target_mismatch(_el(role, name), target) is None


def test_target_mismatch_accepts_unnamed_and_value_match():
    assert guards.target_mismatch(_el("textfield", ""), "anything") is None
    assert guards.target_mismatch(_el("textfield", "", "hello"), "hello") is None


def test_runner_refuses_mismatch_and_missing_target(monkeypatch):
    from unittest.mock import MagicMock
    from executor import runner as runner_mod
    from executor.runner import AgentRunner
    monkeypatch.setattr(runner_mod.config, "SAFE_MODE", False)
    r = AgentRunner(MagicMock(), MagicMock(), MagicMock(), 1920, 1080)
    r._dispatch = MagicMock()
    obs = MagicMock()
    obs.target_point.return_value = (5, 5)
    obs.element.return_value = _el("switch", "Thumbs up, good response")
    r._observer = obs
    AgentRunner._cancelled_flag.clear()
    AgentRunner._paused.clear()
    res = r._handle_tool("toggle_element", {"id": "e11", "target": "Night light", "reason": "r"},
                         lambda m: None)
    assert res["ok"] is False and res["error"].startswith("refused: e11")
    res = r._handle_tool("toggle_element", {"id": "e11", "reason": "r"}, lambda m: None)
    assert res["ok"] is False and "target" in res["error"]
    r._dispatch.assert_not_called()
    r._cursor.move_to.assert_not_called()
    assert r._steps == 0


def test_target_substring_must_be_whole_words():
    from types import SimpleNamespace as NS
    from executor.guards import target_mismatch
    bookmarks = NS(id="e3", role="button", name="Bookmarks", value="")
    thumbs = NS(id="e11", role="switch", name="Thumbs up, good response", value="")
    assert target_mismatch(bookmarks, "ok") is not None
    assert target_mismatch(thumbs, "on") is not None
    assert target_mismatch(thumbs, "Thumbs up") is None
