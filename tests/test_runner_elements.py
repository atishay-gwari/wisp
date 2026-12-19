from unittest.mock import MagicMock

import pytest

import config
from ui.confirm_dialog import DESTRUCTIVE
from executor import runner as runner_mod
from executor.runner import AgentRunner

ELEMENT_TOOLS = ["click_element", "double_click_element", "right_click_element",
                 "toggle_element", "type_into", "set_value", "select_option"]


class FakeObs:
    def __init__(self):
        self.points = {"e1": (300, 400)}
        self.performed = []
        self.finds = ['e1 button "OK"']

    def element(self, i):
        from a11y.tree import Element
        return (Element(id=i, ref="r", role="textfield", name="OK", value=None, states=[],
                        bounds=(0, 0, 10, 10), index=0) if i in self.points else None)

    def target_point(self, i):
        return self.points.get(i)

    def label(self, i):
        return 'e1 button "OK"' if i in self.points else None

    def perform(self, i, action, text=None):
        self.performed.append((i, action, text))
        return {"ok": True, "method": "headless"}

    def find(self, text):
        return self.finds


@pytest.fixture
def runner(monkeypatch):
    monkeypatch.setattr(runner_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "CLICK_SETTLE_SEC", 0)
    monkeypatch.setattr(config, "KEY_SETTLE_SEC", 0, raising=False)
    monkeypatch.setattr(config, "SAFE_MODE", False)
    monkeypatch.setattr(runner_mod.tts, "speak", lambda *a, **k: None)
    cursor = MagicMock()
    cursor._visible = True
    cursor.move_to.side_effect = lambda x, y, on_done=None: on_done and on_done()
    r = AgentRunner(MagicMock(), cursor, MagicMock(), 1920, 1080)
    r._show_tooltip = MagicMock()
    r._observer = FakeObs()
    AgentRunner._cancelled_flag.clear()
    AgentRunner._paused.clear()
    return r


def test_click_element_moves_to_screen_point_and_performs(runner):
    res = runner._handle_tool("click_element", {"id": "e1", "target": "OK", "reason": "OK button"}, lambda m: None)
    runner._cursor.move_to.assert_called_once()
    assert runner._cursor.move_to.call_args.args == (300.0, 400.0)
    runner._cursor.burst.assert_called_once()
    assert runner._observer.performed == [("e1", "click", None)]
    assert res["ok"] is True
    tip = runner._show_tooltip.call_args.args
    assert 'e1 button "OK"' in tip[3] and "OK button" in tip[3]


@pytest.mark.parametrize("name,action", [("toggle_element", "toggle"),
                                         ("double_click_element", "double_click"),
                                         ("right_click_element", "right_click"),
                                         ("type_into", "type"), ("set_value", "set_value"),
                                         ("select_option", "select")])
def test_actions_mapped(runner, name, action):
    args = {"id": "e1", "target": "OK", "reason": "r"}
    if name in ("type_into", "set_value", "select_option"):
        args["text"] = "t"
    runner._handle_tool(name, args, lambda m: None)
    assert runner._observer.performed == [("e1", action, "t" if "text" in args else None)]


def test_unknown_id_no_animation(runner):
    res = runner._handle_tool("click_element", {"id": "e9", "reason": "r"}, lambda m: None)
    assert res["ok"] is False and "unknown element" in res["error"]
    runner._cursor.move_to.assert_not_called()
    runner._cursor.show.assert_not_called()
    assert runner._observer.performed == []
    assert runner._steps == 0


def test_find_elements_no_animation_no_step(runner):
    res = runner._handle_tool("find_elements", {"text": "ok"}, lambda m: None)
    assert res == {"ok": True, "matches": ['e1 button "OK"']}
    runner._cursor.move_to.assert_not_called()
    assert runner._steps == 0


def test_refresh_elements_no_animation_no_step(runner):
    res = runner._handle_tool("refresh_elements", {}, lambda m: None)
    assert res["ok"] is True
    runner._cursor.move_to.assert_not_called()
    assert runner._steps == 0


def test_steps_counted_for_element_actions(runner):
    runner._handle_tool("click_element", {"id": "e1", "target": "OK", "reason": "r"}, lambda m: None)
    runner._handle_tool("type_into", {"id": "e1", "target": "OK", "text": "x"}, lambda m: None)
    assert runner._steps == 2


def test_type_into_no_burst(runner):
    runner._handle_tool("type_into", {"id": "e1", "target": "OK", "text": "x"}, lambda m: None)
    runner._cursor.burst.assert_not_called()
    runner._cursor.move_to.assert_called_once()


def test_safe_mode_confirms_element_tools(runner, monkeypatch):
    monkeypatch.setattr(config, "SAFE_MODE", True)
    runner._confirm = MagicMock()
    runner._confirm.ask.return_value = "skip"
    res = runner._handle_tool("toggle_element", {"id": "e1", "target": "OK", "reason": "r"}, lambda m: None)
    assert res == {"ok": True, "skipped": True}
    assert runner._confirm.ask.call_args.args[:2] == (300.0, 400.0)
    assert runner._observer.performed == []


def test_destructive_includes_element_tools():
    assert set(ELEMENT_TOOLS) <= DESTRUCTIVE
    assert not {"find_elements", "refresh_elements"} & DESTRUCTIVE


def test_labels_and_tts_cover_element_tools():
    for n in ELEMENT_TOOLS + ["find_elements", "refresh_elements"]:
        assert n in runner_mod._TOOL_LABELS
    for n in ELEMENT_TOOLS:
        assert runner_mod._TTS_TEMPLATES[n]({"reason": "r", "text": "t"})


def test_element_tool_without_observer(runner):
    runner._observer = None
    res = runner._handle_tool("click_element", {"id": "e1"}, lambda m: None)
    assert res["ok"] is False


def test_make_observer_none_when_off():
    assert AgentRunner._make_observer() is None


def test_tool_detail_element_tools():
    assert AgentRunner._tool_detail("click_element", {"id": "e1", "target": "OK", "reason": "OK"}) == "OK"
    assert AgentRunner._tool_detail("type_into", {"id": "e2", "text": "hi"}) == 'e2: "hi"'
    assert AgentRunner._tool_detail("find_elements", {"text": "x"}) == "'x'"
