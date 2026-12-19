# tests/test_guards.py — window-close guard, opening-apps prompt rule, bench log safety, file logging.
# Used by: pytest.
# Rule: offline only; no input is ever sent.

import logging
import os
from types import SimpleNamespace

import pytest

from executor import guards
from executor.runner import AgentRunner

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
