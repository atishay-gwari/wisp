"""Offline tests for wisp_platform: guard, conformance, selector, KeyWatchers."""
import importlib
import pathlib
import re
import sys

import pytest

import config
import wisp_platform
from wisp_platform import _pynput_keys, base

ROOT = pathlib.Path(__file__).resolve().parent.parent
FORBIDDEN = re.compile(r"windll|win32gui|win32api|win32con|win32process|"
                       r"GetAsyncKeyState|GetSystemMetrics|Segoe UI")


def test_no_windows_apis_outside_platform_layer():
    files = [ROOT / "main.py", ROOT / "config.py"]
    for d in ("core", "context", "executor", "ai", "a11y"):
        files += (ROOT / d).rglob("*.py")
    bad = []
    for f in files:
        for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if f.name == "config.py" and line.startswith("UI_FONT"):
                continue
            if FORBIDDEN.search(line):
                bad.append(f"{f.relative_to(ROOT)}:{n}: {line.strip()}")
    assert not bad, "\n".join(bad)


@pytest.mark.skipif(sys.platform != "win32", reason="windows module")
def test_selected_module_conforms():
    plat = wisp_platform.plat
    for name in base.API_NAMES:
        assert hasattr(plat, name), name
    for name in base.API_NAMES:
        if name != "KeyWatcher":
            assert callable(getattr(plat, name))
    w = plat.KeyWatcher({"esc"}, lambda k: None)
    assert callable(w.start) and callable(w.stop)


@pytest.mark.parametrize("name", ["linux", "freebsd"])
def test_selector_rejects_other_platforms(name):
    with pytest.raises(ImportError) as e:
        wisp_platform._select(name)
    assert "mac.py" in str(e.value)


def test_selector_import_raises_when_platform_patched(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")
    saved = sys.modules.pop("wisp_platform")
    try:
        with pytest.raises(ImportError, match="Unsupported platform"):
            importlib.import_module("wisp_platform")
    finally:
        sys.modules["wisp_platform"] = saved


@pytest.mark.skipif(sys.platform != "win32", reason="windows module")
def test_windows_keywatcher_edges(monkeypatch):
    from wisp_platform import windows
    seq = iter([True, True, False, True])
    monkeypatch.setattr(windows, "_key_down", lambda vk: next(seq))
    got = []
    w = windows.KeyWatcher({"esc"}, got.append)
    for _ in range(4):
        w.tick()
    assert got == ["esc", "esc"]


@pytest.mark.skipif(sys.platform != "win32", reason="windows module")
def test_windows_keywatcher_multi_key_order_and_bad_callback(monkeypatch):
    from wisp_platform import windows
    down = {windows._VK["esc"]: True, windows._VK["f9"]: True}
    monkeypatch.setattr(windows, "_key_down", lambda vk: down.get(vk, False))
    got = []

    def cb(k):
        got.append(k)
        raise RuntimeError("boom")

    w = windows.KeyWatcher({"f9", "esc", "s"}, cb)
    w.tick()
    assert got == ["esc", "f9"]
    w.tick()
    assert got == ["esc", "f9"]


class _K:
    def __init__(self, name=None, char=None):
        self.name, self.char = name, char


def test_pynput_keywatcher_edges_and_filtering():
    got = []
    w = _pynput_keys.PynputKeyWatcher({"esc", "s"}, got.append)
    esc, s, other = _K("esc"), _K(char="S"), _K("shift")
    w._on_press(esc); w._on_press(esc); w._on_release(esc)
    assert got == ["esc"]
    w._on_press(esc)
    w._on_press(s); w._on_press(other)
    assert got == ["esc", "esc", "s"]


def test_pynput_callback_exception_is_swallowed():
    def cb(k):
        raise RuntimeError("boom")

    w = _pynput_keys.PynputKeyWatcher({"esc"}, cb)
    w._on_press(_K("esc"))
    w._on_release(_K("esc"))
    w._on_press(_K("esc"))


def test_ui_font_by_platform(monkeypatch):
    src = (ROOT / "config.py").read_text(encoding="utf-8")
    line = next(l for l in src.splitlines() if l.startswith("UI_FONT"))
    for plat, want in (("win32", "Segoe UI"), ("darwin", "SF Pro Text")):
        ns = {"sys": type("S", (), {"platform": plat})}
        exec(line, ns)
        assert ns["UI_FONT"] == want
    assert config.TOOLTIP_FONT == (config.UI_FONT, 12)
    assert config.TOOLTIP_FONT_SMALL == (config.UI_FONT, 10)
