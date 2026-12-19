from unittest.mock import MagicMock

from executor import agent_runner, dispatch, runner
from ui import tooltip


def test_agent_runner_reexports_runner():
    assert agent_runner.AgentRunner is runner.AgentRunner
    assert agent_runner._TOOL_LABELS is runner._TOOL_LABELS
    assert agent_runner._TTS_TEMPLATES is runner._TTS_TEMPLATES


def test_click_dispatch_calls_dispatch_module_actions(monkeypatch):
    actions = MagicMock()
    monkeypatch.setattr(dispatch, "t_actions", actions)
    r = runner.AgentRunner(MagicMock(), MagicMock(), MagicMock(), 100, 100)
    r._dispatch("click", {"x": 1, "y": 2})
    actions.click.assert_called_once_with(1, 2)
    actions.reset_mock()
    dispatch.dispatch("click", {"x": 3, "y": 4}, None, "")
    actions.click.assert_called_once_with(3, 4)


def test_tooltip_helpers_delegate_to_overlay():
    ov = MagicMock()
    r = runner.AgentRunner(ov, MagicMock(), MagicMock(), 100, 100)
    r._hide_tooltip()
    ov.remove_layer.assert_called_once_with("agent_tip")
    tooltip.show_tooltip(ov, 5, 5, "Click", "OK")
    assert ov.set_layer.call_args.args[0] == "agent_tip"
