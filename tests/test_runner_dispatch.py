from unittest.mock import MagicMock

import pytest

import config
from executor import agent_runner
from executor.agent_runner import AgentRunner


@pytest.fixture
def runner(monkeypatch):
    r = AgentRunner(MagicMock(), MagicMock(), MagicMock(), 1920, 1080)
    r.actions, r.uia, r.screen = MagicMock(), MagicMock(), MagicMock()
    monkeypatch.setattr(agent_runner, "t_actions", r.actions)
    monkeypatch.setattr(agent_runner, "t_uia", r.uia)
    monkeypatch.setattr(agent_runner, "t_screen", r.screen)
    return r


def test_screenshot(runner):
    assert runner._dispatch("screenshot", {}) is runner.screen.screenshot.return_value
    runner.screen.screenshot.assert_called_once_with()


@pytest.mark.parametrize("name", ["click", "double_click", "right_click", "hover"])
def test_xy_tools(runner, name):
    res = runner._dispatch(name, {"x": 10, "y": 20, "reason": "r"})
    fn = getattr(runner.actions, name)
    fn.assert_called_once_with(10, 20)
    assert res is fn.return_value


def test_drag(runner):
    runner._dispatch("drag", {"x1": 1, "y1": 2, "x2": 3, "y2": 4})
    runner.actions.drag.assert_called_once_with(1, 2, 3, 4)


def test_scroll_defaults(runner):
    runner._dispatch("scroll", {"x": 5, "y": 6})
    runner.actions.scroll.assert_called_once_with(5, 6, "down", 3)


def test_scroll_explicit(runner):
    runner._dispatch("scroll", {"x": 5, "y": 6, "direction": "up", "amount": 7})
    runner.actions.scroll.assert_called_once_with(5, 6, "up", 7)


def test_type_text(runner):
    runner._dispatch("type_text", {"text": "hello"})
    runner.actions.type_text.assert_called_once_with("hello")


def test_type_text_missing_defaults_empty(runner):
    runner._dispatch("type_text", {})
    runner.actions.type_text.assert_called_once_with("")


def test_press_keys(runner):
    runner._dispatch("press_keys", {"keys": "ctrl+s"})
    runner.actions.press_keys.assert_called_once_with("ctrl+s")


def test_find_element_without_grounding(runner, monkeypatch):
    monkeypatch.setattr(config, "GROUNDING_VERIFY", False)
    runner._last_screenshot_b64 = "SHOT"
    runner._dispatch("find_element", {"text": "Save"})
    runner.uia.find_element.assert_called_once_with("Save", screenshot_b64="")


def test_find_element_with_grounding(runner, monkeypatch):
    monkeypatch.setattr(config, "GROUNDING_VERIFY", True)
    runner._last_screenshot_b64 = "SHOT"
    runner._dispatch("find_element", {"text": "Save"})
    runner.uia.find_element.assert_called_once_with("Save", screenshot_b64="SHOT")


def test_get_ui_controls_filter(runner):
    runner._dispatch("get_ui_controls", {"filter": "ok"})
    runner.uia.get_ui_controls.assert_called_once_with(filter_text="ok")


def test_get_ui_controls_no_filter(runner):
    runner._dispatch("get_ui_controls", {})
    runner.uia.get_ui_controls.assert_called_once_with(filter_text="")


def test_done(runner):
    assert runner._dispatch("done", {"summary": "x"}) == {"ok": True}


def test_unknown_tool(runner):
    res = runner._dispatch("explode", {})
    assert res["ok"] is False and "explode" in res["error"]


@pytest.mark.parametrize("name", ["click", "double_click", "right_click", "hover", "scroll", "drag"])
def test_missing_coord_returns_error(runner, name):
    res = runner._dispatch(name, {})
    assert res["ok"] is False and "missing" in res["error"]
    getattr(runner.actions, name).assert_not_called()


def test_init_stores_dependencies():
    ov, cur, sp = MagicMock(), MagicMock(), MagicMock()
    r = AgentRunner(ov, cur, sp, 100, 50)
    assert r._overlay is ov and r._cursor is cur and r._spinner is sp
    assert (r._sw, r._sh) == (100, 50)


# ---- _tool_detail ----

def test_detail_click_uses_reason():
    assert AgentRunner._tool_detail("click", {"x": 1, "y": 2, "reason": "Save btn"}) == "Save btn"


def test_detail_click_without_reason_uses_coords():
    assert AgentRunner._tool_detail("double_click", {"x": 10.7, "y": 20.2}) == "(10, 20)"


def test_detail_find_element():
    assert AgentRunner._tool_detail("find_element", {"text": "OK"}) == "'OK'"


def test_detail_type_text_short():
    assert AgentRunner._tool_detail("type_text", {"text": "hi"}) == '"hi"'


def test_detail_type_text_truncated():
    out = AgentRunner._tool_detail("type_text", {"text": "a" * 50})
    assert out == '"' + "a" * 40 + '…"'


def test_detail_press_keys():
    assert AgentRunner._tool_detail("press_keys", {"keys": "enter"}) == "enter"


def test_detail_scroll():
    assert AgentRunner._tool_detail("scroll", {"x": 5, "y": 6, "direction": "up"}) == "up at (5,6)"


def test_detail_scroll_default_direction():
    assert AgentRunner._tool_detail("scroll", {"x": 1, "y": 2}) == "down at (1,2)"


def test_detail_drag():
    d = AgentRunner._tool_detail("drag", {"x1": 1, "y1": 2, "x2": 3, "y2": 4})
    assert d == "(1,2) → (3,4)"


def test_detail_done():
    assert AgentRunner._tool_detail("done", {"summary": "all good"}) == "all good"


def test_detail_other_tools_empty():
    assert AgentRunner._tool_detail("screenshot", {}) == ""
    assert AgentRunner._tool_detail("hover", {"x": 1, "y": 1}) == ""
