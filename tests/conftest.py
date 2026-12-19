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
    import ai.llm
    monkeypatch.setattr(ai.llm, "OpenAI", _blocked)
    monkeypatch.setattr(ai.llm, "_client", None)


@pytest.fixture(autouse=True)
def a11y_off(monkeypatch):
    import config
    from a11y import client as a11y_client, provider as a11y_provider

    monkeypatch.setattr(config, "A11Y_BACKEND", "off")
    a11y_provider.reset_provider()

    monkeypatch.setattr(a11y_client.ctypes, "CDLL", _blocked)
    monkeypatch.setattr(a11y_client, "_spawn", _blocked)
    yield
    a11y_provider.reset_provider()


_ATTRS = ("scale", "left", "top", "img_w", "img_h", "screen_w", "screen_h")


@pytest.fixture(autouse=True)
def restore_coord_space():
    from core.capture import coord_space
    saved = {a: getattr(coord_space, a) for a in _ATTRS}
    yield coord_space
    for a, v in saved.items():
        setattr(coord_space, a, v)


@pytest.fixture(autouse=True)
def fresh_model_availability():
    import ai.llm
    ai.llm._UNAVAILABLE_MODELS.clear()
    yield
    ai.llm._UNAVAILABLE_MODELS.clear()


@pytest.fixture(autouse=True)
def no_real_foreground(monkeypatch):
    """Tests never depend on whichever window the developer has focused."""
    from wisp_platform import plat
    monkeypatch.setattr(plat, "foreground_app", lambda: None)


@pytest.fixture(autouse=True)
def no_real_window_switching(monkeypatch):
    """open_app must never find (and focus) a developer's real window during tests."""
    import sys
    if sys.platform == "win32":
        from wisp_platform import windows
        monkeypatch.setattr(windows, "_find_existing_window", lambda want: None)
