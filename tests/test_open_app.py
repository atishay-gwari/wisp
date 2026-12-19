# tests/test_open_app.py — open_app on Windows and macOS with fake foreground sequences; dispatch routing; capture monitor choice.
# Used by: pytest.
# Rule: offline only; pyautogui/subprocess are faked, no input is ever sent.

import importlib
import sys
from types import SimpleNamespace as NS

import pytest

from core import capture as cap
from wisp_platform import base, windows


class Clock:
    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t

    def sleep(self, s):
        self.t += s


def app(proc, title="", handle=1):
    return NS(process_name=proc, title=title, handle=handle)


@pytest.fixture
def win(monkeypatch):
    w = NS(fg=app("Code.exe", "VS Code", 1), pressed=[], written=[], clock=Clock(),
           on_press={}, on_write=None)
    monkeypatch.setattr(windows, "time", NS(monotonic=w.clock.monotonic, sleep=w.clock.sleep))
    monkeypatch.setattr(windows, "foreground_app", lambda: w.fg)

    def press(key):
        w.pressed.append(key)
        if key in w.on_press:
            w.fg = w.on_press[key]

    monkeypatch.setattr(windows, "_press", press)
    monkeypatch.setattr(windows, "_write", lambda t: w.written.append(t))
    return w


def test_windows_open_app_ok(win):
    win.on_press = {"win": app("SearchHost.exe", "Search", 5),
                    "enter": app("notepad.exe", "Untitled - Notepad", 7)}
    r = windows.open_app("Notepad")
    assert r["ok"] and r["app"] == "notepad.exe" and r["title"] == "Untitled - Notepad"
    assert win.pressed == ["win", "enter"] and win.written == ["Notepad"]
    assert r["seconds"] >= 0.5          # waited for results before Enter


def test_windows_open_app_continues_when_start_host_never_appears(win):
    win.on_press = {"enter": app("notepad.exe", "Notepad", 7)}
    r = windows.open_app("Notepad")
    assert r["ok"] and win.pressed == ["win", "enter"]
    assert win.clock.t >= windows._START_WAIT_SEC       # waited the full Start wait first


def test_windows_open_app_timeout_presses_esc_when_start_open(win):
    win.on_press = {"win": app("StartMenuExperienceHost.exe", "Start", 5)}   # never leaves
    r = windows.open_app("Nonesuch", timeout=2.0)
    assert r["ok"] is False and "did not open within 2s" in r["error"]
    assert win.pressed == ["win", "enter", "esc"]


def test_windows_open_app_timeout_no_esc_when_start_closed(win):
    r = windows.open_app("Nonesuch", timeout=1.0)        # still the original window
    assert r["ok"] is False and win.pressed == ["win", "enter"]


def test_windows_open_app_already_foreground_counts(win):
    win.fg = app("notepad.exe", "Untitled - Notepad", 3)
    r = windows.open_app("notepad")
    assert r["ok"] and r["app"] == "notepad.exe"


def test_windows_open_app_needs_name(win):
    assert windows.open_app("  ")["ok"] is False and not win.pressed


def test_windows_window_rect_handles_bad_handle():
    assert windows.window_rect(None) is None
    assert windows.window_rect(0x7FFFFFF) is None


def test_contract_lists_new_names():
    assert "open_app" in base.API_NAMES and "window_rect" in base.API_NAMES
    if sys.platform == "win32":
        from wisp_platform import plat
        assert callable(plat.open_app) and callable(plat.window_rect)


# ---- macOS ----

@pytest.fixture
def mac(monkeypatch):
    m = importlib.import_module("wisp_platform.mac")
    st = NS(fg=app("Finder", "", 1), runs=[], clock=Clock(), fail=False, spotlight=[],
            after_open=app("Notes", "All Notes", 2))
    monkeypatch.setattr(m, "time", NS(monotonic=st.clock.monotonic, sleep=st.clock.sleep))
    monkeypatch.setattr(m, "foreground_app", lambda: st.fg)

    def run(argv, **kw):
        st.runs.append(argv)
        if st.fail:
            raise OSError("open failed")
        if st.after_open:
            st.fg = st.after_open
        return NS(returncode=0)

    monkeypatch.setattr(m.subprocess, "run", run)
    monkeypatch.setattr(m, "_spotlight_open", lambda n: (st.spotlight.append(n),
                                                          setattr(st, "fg", st.after_open)))
    st.mac = m
    return st


def test_mac_open_app_uses_open_dash_a(mac):
    r = mac.mac.open_app("Notes")
    assert r["ok"] and r["app"] == "Notes" and mac.runs == [["open", "-a", "Notes"]]
    assert not mac.spotlight


def test_mac_open_app_falls_back_to_spotlight(mac):
    mac.fail = True
    r = mac.mac.open_app("Notes")
    assert r["ok"] and mac.spotlight == ["Notes"]


def test_mac_open_app_timeout(mac):
    mac.after_open = None
    r = mac.mac.open_app("Ghost", timeout=1.0)
    assert r["ok"] is False and "did not open" in r["error"]


def test_mac_window_rect(monkeypatch):
    m = importlib.import_module("wisp_platform.mac")
    monkeypatch.setattr(m, "_on_screen_windows", lambda: [
        {"kCGWindowNumber": 3, "kCGWindowBounds": {"X": 10, "Y": 20, "Width": 300, "Height": 200}}])
    assert m.window_rect(3) == (10, 20, 310, 220)
    assert m.window_rect(4) is None


# ---- dispatch ----

def test_dispatch_routes_open_app(monkeypatch):
    from executor import dispatch
    monkeypatch.setattr(dispatch.plat, "open_app", lambda n: {"ok": True, "app": n})
    assert dispatch.dispatch("open_app", {"name": " Notepad "}, None, "") == {"ok": True, "app": "Notepad"}
    assert dispatch.dispatch("open_app", {}, None, "")["ok"] is False


def test_open_app_registry_entry():
    from ai import tools
    t = tools.get("open_app")
    assert t.destructive and t.changes_screen and t.counts_as_step and t.keyboard and not t.animates
    assert t.label == "🚀  Opening app…" and t.voice({"name": "Notepad"}) == "Opening Notepad"
    assert t.required == ("name",) and t.modes == tools.BOTH


# ---- capture: foreground-window monitor ----

LAPTOP = {"left": 0, "top": 0, "width": 1920, "height": 1080}
EXTERNAL = {"left": -2560, "top": -226, "width": 2560, "height": 1440}
MONITORS = [{"left": -2560, "top": -226, "width": 4480, "height": 1440}, LAPTOP, EXTERNAL]


@pytest.fixture
def screen(monkeypatch):
    s = NS(fg=app("Settings.exe", "Settings", 9), rect=(100, 100, 900, 700), cursor=(-2000, 300))
    monkeypatch.setattr(cap.plat, "foreground_app", lambda: s.fg)
    monkeypatch.setattr(cap.plat, "window_rect", lambda h: s.rect)
    monkeypatch.setattr(cap.plat, "cursor_pos", lambda: s.cursor)
    return s


def test_window_on_laptop_wins_over_cursor_on_external(screen):
    assert cap.target_monitor(MONITORS) is LAPTOP


def test_window_on_external(screen):
    screen.rect, screen.cursor = (-2400, -100, -400, 900), (100, 100)
    assert cap.target_monitor(MONITORS) is EXTERNAL


def test_center_decides_for_straddling_window(screen):
    screen.rect = (-300, 100, 1000, 700)          # centre x=350 -> laptop
    assert cap.target_monitor(MONITORS) is LAPTOP
    screen.rect = (-1500, 100, 100, 700)          # centre x=-700 -> external
    assert cap.target_monitor(MONITORS) is EXTERNAL


def test_no_foreground_rect_uses_cursor_monitor(screen):
    screen.rect = None
    assert cap.target_monitor(MONITORS) is EXTERNAL
    screen.fg = None
    assert cap.target_monitor(MONITORS) is EXTERNAL


def test_own_window_is_ignored(screen):
    screen.fg = app("python.exe", "Wisp", 4)
    assert cap.target_monitor(MONITORS) is EXTERNAL       # cursor fallback
    screen.fg = app("pythonw", "assistant-cursor-overlay", 4)
    assert cap.target_monitor(MONITORS) is EXTERNAL


def test_needs_recapture_follows_foreground_monitor(screen, monkeypatch, restore_coord_space):
    class FakeMss:
        monitors = MONITORS
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(cap.mss, "mss", FakeMss)
    cs = restore_coord_space
    cs.update(EXTERNAL, 1280, 720)
    assert cap.needs_recapture() is True                 # window now on the laptop
    cs.update(LAPTOP, 1280, 720)
    assert cap.needs_recapture() is False
