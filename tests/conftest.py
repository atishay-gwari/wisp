import pytest

_BLOCKED = "real input blocked in tests"


def _blocked(*a, **k):
    raise RuntimeError(_BLOCKED)


@pytest.fixture(autouse=True)
def block_real_input(monkeypatch):
    import pyautogui
    import pyperclip
    import openai

    for name in ("click", "doubleClick", "rightClick", "moveTo", "mouseDown",
                 "mouseUp", "scroll", "hotkey", "write", "press"):
        monkeypatch.setattr(pyautogui, name, _blocked)
    monkeypatch.setattr(pyperclip, "copy", _blocked)
    monkeypatch.setattr(pyperclip, "paste", _blocked)
    monkeypatch.setattr(openai, "OpenAI", _blocked)
    import ai.agent
    monkeypatch.setattr(ai.agent, "OpenAI", _blocked)
    monkeypatch.setattr(ai.agent, "_client", None)


_ATTRS = ("scale", "left", "top", "img_w", "img_h", "screen_w", "screen_h")


@pytest.fixture(autouse=True)
def restore_coord_space():
    from core.capture import coord_space
    saved = {a: getattr(coord_space, a) for a in _ATTRS}
    yield coord_space
    for a, v in saved.items():
        setattr(coord_space, a, v)
