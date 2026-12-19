import pytest
from core.app_state import AppFSM, AppState, _TRANSITIONS

S = AppState


def fsm_at(state):
    f = AppFSM()
    f._state = state
    return f


def test_starts_idle():
    f = AppFSM()
    assert f.state is S.IDLE and f.is_idle() and not f.is_busy() and not f.is_running()


@pytest.mark.parametrize("src,dst", [(s, d) for s, ds in _TRANSITIONS.items() for d in ds])
def test_legal_transitions_accepted(src, dst):
    f = fsm_at(src)
    assert f.transition(dst) is True
    assert f.state is dst


@pytest.mark.parametrize("src,dst", [
    (S.IDLE, S.RUNNING), (S.IDLE, S.DONE), (S.IDLE, S.IDLE),
    (S.ACTIVATED, S.RUNNING), (S.INPUT, S.DONE), (S.RUNNING, S.IDLE),
    (S.DONE, S.RUNNING), (S.ERROR, S.RUNNING), (S.CANCELLED, S.DONE),
])
def test_illegal_transitions_rejected(src, dst):
    f = fsm_at(src)
    assert f.transition(dst) is False
    assert f.state is src


def test_happy_path():
    f = AppFSM()
    for s in (S.ACTIVATED, S.INPUT, S.RUNNING, S.DONE, S.IDLE):
        assert f.transition(s)
    assert f.is_idle()


def test_is_running_and_busy():
    f = fsm_at(S.RUNNING)
    assert f.is_running() and f.is_busy()


def test_reset_returns_to_idle():
    f = fsm_at(S.RUNNING)
    f.reset()
    assert f.state is S.IDLE


def test_on_change_called_with_old_new():
    calls = []
    f = AppFSM(on_change=lambda o, n: calls.append((o, n)))
    f.transition(S.ACTIVATED)
    f.transition(S.INPUT)
    assert calls == [(S.IDLE, S.ACTIVATED), (S.ACTIVATED, S.INPUT)]


def test_on_change_not_called_on_rejected():
    calls = []
    f = AppFSM(on_change=lambda o, n: calls.append((o, n)))
    f.transition(S.RUNNING)
    assert calls == []


def test_reset_fires_callback_when_not_idle():
    calls = []
    f = AppFSM(on_change=lambda o, n: calls.append((o, n)))
    f._state = S.ERROR
    f.reset()
    assert calls == [(S.ERROR, S.IDLE)]


def test_reset_from_idle_no_callback():
    calls = []
    f = AppFSM(on_change=lambda o, n: calls.append((o, n)))
    f.reset()
    assert calls == []


def test_callback_exception_swallowed_on_transition():
    def boom(o, n):
        raise ValueError("x")
    f = AppFSM(on_change=boom)
    assert f.transition(S.ACTIVATED) is True
    assert f.state is S.ACTIVATED


def test_callback_exception_swallowed_on_reset():
    def boom(o, n):
        raise ValueError("x")
    f = AppFSM(on_change=boom)
    f._state = S.DONE
    f.reset()
    assert f.state is S.IDLE
