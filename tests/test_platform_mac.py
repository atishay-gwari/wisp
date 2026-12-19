"""Offline tests for the macOS platform adapter, using fake pyobjc modules (no Mac needed)."""
import importlib
import subprocess
import sys
import types

import pytest

import config
import wisp_platform
from wisp_platform import base

_MAIN = (0, 0, 1440, 900)            # primary; Cocoa bottom-left origin
_SECOND = (1440, -180, 1920, 1080)   # right of primary, bottom 180pt below the primary's bottom


def _rect(x, y, w, h):
    return types.SimpleNamespace(origin=types.SimpleNamespace(x=x, y=y),
                                 size=types.SimpleNamespace(width=w, height=h))


class _Screen:
    def __init__(self, r):
        self._r = _rect(*r)

    def frame(self):
        return self._r


class _App:
    def __init__(self, name, pid):
        self._n, self._p = name, pid

    def localizedName(self):
        return self._n

    def processIdentifier(self):
        return self._p


def _win(num, pid, owner, title, layer=0):
    return {"kCGWindowNumber": num, "kCGWindowOwnerPID": pid, "kCGWindowOwnerName": owner,
            "kCGWindowName": title, "kCGWindowLayer": layer}


@pytest.fixture
def fake(monkeypatch):
    """Install fake AppKit/Quartz/ApplicationServices/objc and import wisp_platform.mac fresh."""
    st = types.SimpleNamespace(
        screens=[_Screen(_MAIN), _Screen(_SECOND)],
        front=_App("TextEdit", 42),
        windows=[_win(1, 7, "Menubar", "", layer=25), _win(2, 99, "Finder", "Docs"),
                 _win(3, 42, "TextEdit", "Untitled"), _win(4, 42, "TextEdit", "Other")],
        mouse=types.SimpleNamespace(x=100.0, y=250.0),
        ax=True, screen_rec=True, policy=[])
    appkit = types.ModuleType("AppKit")
    appkit.NSScreen = types.SimpleNamespace(screens=lambda: st.screens)
    appkit.NSWorkspace = types.SimpleNamespace(sharedWorkspace=lambda: types.SimpleNamespace(
        frontmostApplication=lambda: st.front))
    appkit.NSApplicationActivationPolicyAccessory = 1
    appkit.NSApplication = types.SimpleNamespace(sharedApplication=lambda: types.SimpleNamespace(
        setActivationPolicy_=lambda p: st.policy.append(p), activateIgnoringOtherApps_=lambda b: None))
    quartz = types.ModuleType("Quartz")
    quartz.CGEventCreate = lambda src: "evt"
    quartz.CGEventGetLocation = lambda e: st.mouse
    quartz.kCGWindowListOptionOnScreenOnly = 1
    quartz.kCGWindowListExcludeDesktopElements = 16
    quartz.kCGNullWindowID = 0
    quartz.CGWindowListCopyWindowInfo = lambda opts, wid: st.windows
    quartz.CGPreflightScreenCaptureAccess = lambda: st.screen_rec
    appsvc = types.ModuleType("ApplicationServices")
    appsvc.AXIsProcessTrusted = lambda: st.ax
    for name, mod in (("AppKit", appkit), ("Quartz", quartz), ("ApplicationServices", appsvc),
                      ("objc", types.ModuleType("objc"))):
        monkeypatch.setitem(sys.modules, name, mod)
    monkeypatch.delitem(sys.modules, "wisp_platform.mac", raising=False)
    st.mac = importlib.import_module("wisp_platform.mac")
    yield st
    sys.modules.pop("wisp_platform.mac", None)


def test_virtual_screen_flips_to_top_left(fake):
    # second screen: cocoa y=-180,h=1080 -> top = 900 - (-180 + 1080) = 0
    assert fake.mac._screen_rects() == [(0, 0, 1440, 900), (1440, 0, 1920, 1080)]
    assert fake.mac.virtual_screen() == (0, 0, 3360, 1080)
    assert fake.mac.primary_size() == (1440, 900)


def test_virtual_screen_second_screen_above_primary(fake):
    fake.screens = [_Screen(_MAIN), _Screen((0, 900, 1920, 1080))]   # directly above
    assert fake.mac.virtual_screen() == (0, -1080, 1920, 1980)


def test_cursor_pos_passthrough(fake):
    assert fake.mac.cursor_pos() == (100, 250)


def test_foreground_app_picks_frontmost_pid_layer0_window(fake):
    info = fake.mac.foreground_app()
    assert (info.process_name, info.title, info.handle) == ("TextEdit", "Untitled", 3)


def test_foreground_app_without_window_and_without_app(fake):
    fake.front = _App("Dock", 5)
    assert fake.mac.foreground_app().handle is None
    fake.front = None
    assert fake.mac.foreground_app() is None


def test_window_info_and_list_windows(fake):
    assert fake.mac.window_info(2).process_name == "Finder"
    assert fake.mac.window_info(999).process_name == ""
    assert fake.mac.list_windows() == [2, 3, 4]      # layer-25 menubar excluded


def test_list_windows_without_titles_falls_back_to_owned_windows(fake):
    fake.windows = [_win(2, 99, "Finder", ""), _win(3, 42, "TextEdit", "")]
    assert fake.mac.list_windows() == [2, 3]


def test_permissions_mapping_and_unknown_is_granted(fake, monkeypatch):
    assert fake.mac.permissions() == {"accessibility": True, "screen_recording": True}
    fake.ax, fake.screen_rec = False, False
    assert fake.mac.permissions() == {"accessibility": False, "screen_recording": False}
    monkeypatch.delattr(sys.modules["Quartz"], "CGPreflightScreenCaptureAccess")
    assert fake.mac.permissions()["screen_recording"] is True


def test_prepare_app_sets_accessory_policy(fake):
    fake.mac.prepare_app(object())
    assert fake.policy == [1]


def test_enable_blur_noop_and_browser_url_none(fake):
    assert fake.mac.enable_blur(object()) is False
    assert fake.mac.browser_url(3) is None


def test_mac_module_conforms(fake):
    for name in base.API_NAMES:
        assert hasattr(fake.mac, name), name
        if name != "KeyWatcher":
            assert callable(getattr(fake.mac, name))
    assert callable(fake.mac.permissions) and callable(fake.mac.prepare_app)
    w = fake.mac.KeyWatcher({"esc"}, lambda k: None)
    assert callable(w.start) and callable(w.stop)


def test_selector_picks_mac_on_darwin(fake):
    assert wisp_platform._select("darwin") is fake.mac


def test_windows_module_permissions_all_true():
    if sys.platform != "win32":
        pytest.skip("windows module")
    from wisp_platform import windows
    assert windows.permissions() == {"accessibility": True, "screen_recording": True}
    windows.prepare_app(None)


# -- config / prompts / exe resolver by platform ---------------------------

@pytest.fixture
def reload_for(monkeypatch):
    mods = ["config"]

    def _go(platform):
        monkeypatch.setattr(sys, "platform", platform)
        return importlib.reload(config)
    yield _go
    monkeypatch.undo()
    importlib.reload(config)


def test_config_hotkey_and_mod_key_by_platform(reload_for):
    c = reload_for("darwin")
    assert (c.HOTKEY, c.MOD_KEY, c.UI_FONT) == ("<cmd>+<shift>+<space>", "command", "SF Pro Text")
    c = reload_for("win32")
    assert (c.HOTKEY, c.MOD_KEY) == ("<ctrl>+<shift>+<space>", "ctrl")


def test_darwin_prompt_line_only_on_darwin():
    from ai import prompts
    note = prompts.platform_note("darwin")
    assert "cmd (not ctrl)" in note and "cmd+space opens Spotlight" in note
    assert prompts.platform_note("win32") == ""
    if sys.platform == "win32":
        assert "macOS" not in prompts.SYSTEM_PROMPT + prompts.SYSTEM_PROMPT_ELEMENTS
        assert "a Windows desktop" in prompts.SYSTEM_PROMPT


def test_darwin_prompts_end_with_note(monkeypatch):
    from ai import prompts
    monkeypatch.setattr(sys, "platform", "darwin")
    try:
        p = importlib.reload(prompts)
        assert p.SYSTEM_PROMPT.endswith(p.platform_note("darwin"))
        assert p.SYSTEM_PROMPT_ELEMENTS.endswith(p.platform_note("darwin"))
    finally:
        monkeypatch.undo()
        importlib.reload(prompts)


def test_darwin_exe_resolver_uses_npm_root(monkeypatch, tmp_path):
    from a11y import client
    exe = tmp_path / "agent-desktop" / "bin" / "agent-desktop-darwin-arm64"
    exe.parent.mkdir(parents=True)
    exe.write_text("x")
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(client.platform, "machine", lambda: "arm64")
    monkeypatch.setattr(config, "AGENT_DESKTOP_EXE", None, raising=False)
    monkeypatch.setattr(client, "_npm_root_cache", None)
    monkeypatch.setattr(client.shutil, "which",
                        lambda n: "/usr/bin/npm" if n == "npm" else None)
    calls = []

    def fake_run(argv, **kw):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, 0, stdout=str(tmp_path) + "\n")
    monkeypatch.setattr(client.subprocess, "run", fake_run)
    assert client.find_exe() == str(exe)
    assert client.find_exe() == str(exe)
    assert calls == [["/usr/bin/npm", "root", "-g"]]      # cached after the first call


def test_darwin_exe_resolver_x64_and_path_fallback(monkeypatch):
    from a11y import client
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(client.platform, "machine", lambda: "x86_64")
    monkeypatch.setattr(config, "AGENT_DESKTOP_EXE", None, raising=False)
    monkeypatch.setattr(client, "_npm_root_cache", "")
    monkeypatch.setattr(client.shutil, "which",
                        lambda n: "/usr/local/bin/agent-desktop" if n == "agent-desktop" else None)
    assert client._mac_exe_candidates()[0].endswith("agent-desktop-darwin-x64")
    assert client.find_exe() == "/usr/local/bin/agent-desktop"


def test_make_client_is_mcp_on_darwin(monkeypatch):
    from a11y import client
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(config, "AGENT_DESKTOP_LIB", None, raising=False)
    monkeypatch.setattr(client, "McpClient", lambda: "mcp")
    monkeypatch.setattr(client, "FfiClient", lambda: "ffi")
    assert client.make_client("ffi") == "mcp"
    assert client.make_client("auto") == "mcp"
