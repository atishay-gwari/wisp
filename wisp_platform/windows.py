# wisp_platform/windows.py — Windows implementation of the platform API (win32, ctypes, psutil, pywinauto).
# Used by: wisp_platform/__init__.py (exposed as `plat`).
# Rule: Windows calls live here (and win_acrylic.py, tools/uia.py); other code goes through `plat`.

import ctypes
import logging
import threading
import time
from typing import Any, Callable, Optional

from wisp_platform.base import AppInfo
from wisp_platform.win_acrylic import enable_acrylic

log = logging.getLogger(__name__)

_SM_XVIRTUALSCREEN  = 76
_SM_YVIRTUALSCREEN  = 77
_SM_CXVIRTUALSCREEN = 78
_SM_CYVIRTUALSCREEN = 79

_VK = {"space": 0x20, "enter": 0x0D, "s": 0x53, "esc": 0x1B, "f9": 0x78}

_ADDRESS_BAR_NAMES = ("address and search bar", "search or enter address",
                      "address bar")


def virtual_screen() -> tuple:
    u = ctypes.windll.user32
    return (
        u.GetSystemMetrics(_SM_XVIRTUALSCREEN),
        u.GetSystemMetrics(_SM_YVIRTUALSCREEN),
        u.GetSystemMetrics(_SM_CXVIRTUALSCREEN),
        u.GetSystemMetrics(_SM_CYVIRTUALSCREEN),
    )


def primary_size() -> tuple:
    u = ctypes.windll.user32
    return u.GetSystemMetrics(0), u.GetSystemMetrics(1)


def cursor_pos() -> tuple:
    class POINT(ctypes.Structure):
        _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]
    pt = POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


_FRAME_HOST = "applicationframehost.exe"


def _process_name(pid: int) -> str:
    import psutil
    return psutil.Process(pid).name()


def _uwp_child_process(frame_hwnd: Any, frame_pid: int) -> str:
    """Process name of the real UWP app hosted inside an ApplicationFrameHost window ("" if none):
    the first child window owned by a different process than the frame."""
    import win32gui
    import win32process
    found: list = []

    def _enum(h, _):
        try:
            pid = win32process.GetWindowThreadProcessId(h)[1]
            if pid and pid != frame_pid:
                found.append(pid)
                return False
        except Exception:
            pass
        return True

    try:
        win32gui.EnumChildWindows(frame_hwnd, _enum, None)
    except Exception:
        pass            # pywin32 raises when the callback stops the enumeration early
    for pid in found[:1]:
        try:
            return _process_name(pid)
        except Exception:
            return ""
    return ""


def window_info(handle: Any) -> AppInfo:
    """Process + title of a top-level window. UWP apps (Calculator, Settings...) sit inside an
    ApplicationFrameHost window: report the hosted app's process (e.g. CalculatorApp.exe) with the
    frame's title, keeping the frame as the handle (window_rect needs the top-level window)."""
    try:
        import win32gui
        import win32process
        title = win32gui.GetWindowText(handle)
        pid = win32process.GetWindowThreadProcessId(handle)[1]
        name = _process_name(pid)
        if name.lower() == _FRAME_HOST:
            name = _uwp_child_process(handle, pid) or name
        return AppInfo(name, title, handle)
    except Exception:
        return AppInfo("", "", handle)


def foreground_app() -> Optional[AppInfo]:
    try:
        import win32gui
        hwnd = win32gui.GetForegroundWindow()
        if not win32gui.IsWindowVisible(hwnd):
            return None
        return window_info(hwnd)
    except Exception:
        return None


def list_windows() -> list:
    """Handles of visible top-level windows that have a title, in EnumWindows order."""
    import win32gui
    found: list = []

    def _enum(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h):
            found.append(h)

    win32gui.EnumWindows(_enum, None)
    return found


def window_rect(handle: Any) -> Optional[tuple]:
    """(left, top, right, bottom) in screen pixels, or None for a missing/minimized window."""
    try:
        import win32gui
        if handle is None or win32gui.IsIconic(handle):
            return None
        left, top, right, bottom = win32gui.GetWindowRect(handle)
        return (left, top, right, bottom) if right > left and bottom > top else None
    except Exception:
        return None


# ---- open_app: Start menu -> type name -> Enter, then wait for a new foreground window ----

_START_HOSTS = {"searchhost.exe", "startmenuexperiencehost.exe", "searchapp.exe"}
_START_WAIT_SEC = 1.5       # how long to wait for the Start menu to take the foreground
_RESULTS_WAIT_SEC = 0.5     # let search results appear before Enter
_POLL_SEC = 0.1
_READY_SEC = 0.2            # brief grace so the new window's UI tree exists


def _press(key: str) -> None:
    import pyautogui
    pyautogui.press(key)


def _write(text: str) -> None:
    import pyautogui
    pyautogui.write(text, interval=0)      # real keystrokes (clipboard paste is not reliable in Start)


def _is_start_host(app: Optional[AppInfo]) -> bool:
    return app is not None and (app.process_name or "").lower() in _START_HOSTS


def _matches(app: Optional[AppInfo], name: str) -> bool:
    if app is None or not name:
        return False
    want = name.lower()
    stem = (app.process_name or "").lower().removesuffix(".exe")
    return bool(stem) and (want in stem or stem in want or want in (app.title or "").lower())


# ---- smart open_app: reuse a window that already exists before launching anything ----

# alias (what the model/user says) -> the name we look for. "browser" resolves to the default browser.
_ALIASES = {"file explorer": "explorer", "files": "explorer", "windows explorer": "explorer",
            "task manager": "taskmgr", "command prompt": "cmd", "terminal": "windowsterminal"}
_BROWSER_ALIASES = {"browser", "web browser", "internet", "internet browser", "the browser"}
# registry ProgId prefix of the default https handler -> (process stem, Start menu name)
_PROGID_BROWSERS = (("brave", "brave", "Brave"), ("chromehtml", "chrome", "Google Chrome"),
                    ("msedge", "msedge", "Microsoft Edge"), ("firefox", "firefox", "Firefox"),
                    ("opera", "opera", "Opera"), ("vivaldi", "vivaldi", "Vivaldi"),
                    ("ie.http", "msedge", "Microsoft Edge"))
_BROWSER_STEMS = ("chrome", "msedge", "firefox", "brave", "opera", "vivaldi", "iexplore", "arc")
_SW_RESTORE = 9
_WHEEL_DELTA = 120      # one mouse-wheel notch in Windows wheel units


def is_browser_process(name: str) -> bool:
    """True for a web browser's process name ('brave.exe'): its page content sits deep in the tree."""
    stem = (name or "").lower().removesuffix(".exe")
    return stem in _BROWSER_STEMS


def wheel_delta(notches: int) -> int:
    """pyautogui.scroll() passes its argument raw as the wheel delta on Windows; one notch is 120."""
    return int(notches) * _WHEEL_DELTA


def window_id(handle: Any) -> Optional[str]:
    """agent-desktop's id for a top-level window ('w-<hwnd in decimal>'), or None."""
    try:
        return f"w-{int(handle)}" if handle else None
    except (TypeError, ValueError):
        return None


def default_browser() -> tuple:
    """(process stem, Start menu name) of the default browser; Edge when it cannot be read."""
    try:
        import winreg
        key = winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\Shell\Associations"
                             r"\UrlAssociations\https\UserChoice")
        progid = str(winreg.QueryValueEx(key, "ProgId")[0]).lower()
        for prefix, stem, label in _PROGID_BROWSERS:
            if progid.startswith(prefix):
                return stem, label
    except Exception:      # noqa: BLE001 - registry layout varies; Edge ships with Windows
        pass
    return "msedge", "Microsoft Edge"


def resolve_app_name(name: str) -> tuple:
    """(window/process name to look for, name to type in Start) after aliases."""
    key = (name or "").strip().lower()
    if key in _BROWSER_ALIASES:
        stem, label = default_browser()
        return stem, label
    mapped = _ALIASES.get(key)
    return (mapped, name) if mapped else (name, name)


def _stem_matches(app: AppInfo, want: str) -> bool:
    stem = (app.process_name or "").lower().removesuffix(".exe")
    w = want.lower().removesuffix(".exe")
    return bool(stem and w) and (w in stem or (len(stem) >= 4 and stem in w))


def _title_matches(title: str, want: str) -> bool:
    t, w = (title or "").lower(), want.lower()
    return t == w or t.endswith(" - " + w) or t.startswith(w + " - ")


def _window_pid(handle: Any) -> int:
    import win32process
    return win32process.GetWindowThreadProcessId(handle)[1]


def _find_existing_window(want: str) -> Optional[AppInfo]:
    """Topmost visible window of the app `want`: process stem first (UWP apps resolve to their
    hosted process), then a title like "<doc> - <want>". Wisp's own windows never match."""
    if not want:
        return None
    try:
        import os
        infos = []
        for h in list_windows():
            try:
                if _window_pid(h) == os.getpid():
                    continue
            except Exception:      # noqa: BLE001
                pass
            infos.append(window_info(h))
        infos = [i for i in infos if i.process_name and not _is_start_host(i)
                 and (i.title or "").lower() != "program manager"]       # the desktop shell window
        for i in infos:
            if _stem_matches(i, want):
                return i
        for i in infos:
            if _title_matches(i.title, want):
                return i
    except Exception:      # noqa: BLE001 - never let a probe block a normal launch
        log.debug("existing-window search failed", exc_info=True)
    return None


def _is_foreground(handle: Any) -> bool:
    app = foreground_app()
    return app is not None and app.handle == handle


def _show_restored(handle: Any) -> None:
    import win32gui
    if win32gui.IsIconic(handle):
        win32gui.ShowWindow(handle, _SW_RESTORE)


def _set_foreground(handle: Any) -> None:
    ctypes.windll.user32.SetForegroundWindow(int(handle))


def _attach_and_focus(handle: Any) -> None:
    """Borrow the foreground thread's input state so SetForegroundWindow is allowed."""
    import win32gui
    import win32process
    u, k = ctypes.windll.user32, ctypes.windll.kernel32
    fg = win32gui.GetForegroundWindow()
    fg_tid = win32process.GetWindowThreadProcessId(fg)[0] if fg else 0
    me = k.GetCurrentThreadId()
    attached = bool(fg_tid) and fg_tid != me and u.AttachThreadInput(me, fg_tid, True)
    try:
        u.BringWindowToTop(int(handle))
        u.SetForegroundWindow(int(handle))
    finally:
        if attached:
            u.AttachThreadInput(me, fg_tid, False)


def _alt_tap() -> None:
    """A lone Alt press/release makes Windows accept the next SetForegroundWindow."""
    u = ctypes.windll.user32
    u.keybd_event(0x12, 0, 0, 0)
    u.keybd_event(0x12, 0, 2, 0)


def focus_window(handle: Any) -> bool:
    """Restore if minimized, then bring to the foreground. SetForegroundWindow can be refused, so
    escalate: plain call -> AttachThreadInput -> Alt tap. True only if it really is in front."""
    try:
        _show_restored(handle)
    except Exception:      # noqa: BLE001
        log.debug("restore failed", exc_info=True)
    for attempt in (_set_foreground, _attach_and_focus, lambda h: (_alt_tap(), _set_foreground(h))):
        try:
            attempt(handle)
        except Exception:      # noqa: BLE001 - a refusal is expected; verify below
            log.debug("foreground attempt failed", exc_info=True)
        time.sleep(0.05)
        if _is_foreground(handle):
            return True
    return False


def _switch_to_existing(want: str, t0: float) -> Optional[dict]:
    hit = _find_existing_window(want)
    if hit is None or not focus_window(hit.handle):
        return None
    time.sleep(_READY_SEC)
    app = foreground_app() or hit
    return {"ok": True, "app": app.process_name, "title": app.title, "how": "switched",
            "seconds": round(time.monotonic() - t0, 2)}


def open_app(name: str, timeout: float = 8.0) -> dict:
    """Switch to the app's window if one is already open; otherwise open it via the Start menu and
    wait until a window other than the starting one (and not the Start/Search host) is in front."""
    name = (name or "").strip()
    if not name:
        return {"ok": False, "error": "open_app needs an app name"}
    t0 = time.monotonic()
    want, typed = resolve_app_name(name)
    switched = _switch_to_existing(want, t0)
    if switched:
        return switched
    orig = foreground_app()
    orig_handle = orig.handle if orig else None

    _press("win")
    t_start = time.monotonic()
    while not _is_start_host(foreground_app()) and time.monotonic() - t_start < _START_WAIT_SEC:
        time.sleep(_POLL_SEC)
    _write(typed)
    time.sleep(_RESULTS_WAIT_SEC)
    _press("enter")

    deadline = time.monotonic() + timeout
    while True:
        app = foreground_app()
        if app is not None and not _is_start_host(app) and app.process_name \
                and (app.handle != orig_handle or _matches(app, want)):
            time.sleep(_READY_SEC)
            return {"ok": True, "app": app.process_name, "title": app.title, "how": "launched",
                    "seconds": round(time.monotonic() - t0, 2)}
        if time.monotonic() >= deadline:
            break
        time.sleep(_POLL_SEC)
    if _is_start_host(foreground_app()):
        _press("esc")                      # close a Start menu that is still open
    return {"ok": False, "error": f"{name!r} did not open within {timeout:g}s — it may not be "
            "installed. Check the name; for web tasks use open_url, or ask_user."}


# ---- open_url: hand the URL to the default browser via the OS (new tab in the user's profile) ----

def _shell_open(url: str) -> None:
    import os
    os.startfile(url)      # ShellExecute "open": no new browser process, no profile picker


def _is_browser(app: Optional[AppInfo]) -> bool:
    stem = ((app.process_name if app else "") or "").lower().removesuffix(".exe")
    return any(b in stem for b in _BROWSER_STEMS)


def open_url(url: str, timeout: float = 6.0) -> dict:
    """Open `url` in the default browser and wait (bounded) for a browser window to be in front."""
    url = (url or "").strip()
    if not url:
        return {"ok": False, "error": "open_url needs a url"}
    t0 = time.monotonic()
    before = foreground_app()
    try:
        _shell_open(url)
    except OSError as e:
        return {"ok": False, "error": f"could not open {url!r}: {e}"}
    deadline = time.monotonic() + timeout
    while True:
        app = foreground_app()
        moved = app is not None and before is not None and (
            app.handle != before.handle or app.title != before.title)
        if _is_browser(app) and (moved or before is None):
            time.sleep(_READY_SEC)
            app = foreground_app() or app
            return {"ok": True, "app": app.process_name, "title": app.title, "url": url,
                    "how": "opened_url", "seconds": round(time.monotonic() - t0, 2)}
        if time.monotonic() >= deadline:
            break
        time.sleep(_POLL_SEC)
    app = foreground_app()
    if _is_browser(app):       # same tab/title already showing: the page is the one we asked for
        return {"ok": True, "app": app.process_name, "title": app.title, "url": url,
                "how": "opened_url", "seconds": round(time.monotonic() - t0, 2)}
    return {"ok": False, "error": "no browser window came to the foreground after open_url — "
            "take a screenshot to see what happened, or ask_user."}


# ---- elevation: Windows (UIPI) silently drops input sent to an administrator window ----

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_TOKEN_QUERY = 0x0008
_TOKEN_ELEVATION = 20
_ERROR_ACCESS_DENIED = 5


def _pid_elevated(pid: int) -> Optional[bool]:
    """TokenElevation of a process: True/False, or None if it cannot be determined. A token that
    a same-user process may not even open is an elevated one, so access-denied there means True."""
    from ctypes import wintypes
    k, a = ctypes.windll.kernel32, ctypes.windll.advapi32
    k.OpenProcess.restype = wintypes.HANDLE
    proc = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not proc:
        return None
    token = wintypes.HANDLE()
    try:
        if not a.OpenProcessToken(proc, _TOKEN_QUERY, ctypes.byref(token)):
            return True if ctypes.GetLastError() == _ERROR_ACCESS_DENIED else None
        elevated, size = wintypes.DWORD(0), wintypes.DWORD(0)
        ok = a.GetTokenInformation(token, _TOKEN_ELEVATION, ctypes.byref(elevated),
                                   ctypes.sizeof(elevated), ctypes.byref(size))
        return bool(elevated.value) if ok else None
    finally:
        if token:
            k.CloseHandle(token)
        k.CloseHandle(proc)


def is_elevated(handle: Any) -> bool:
    """True if the process that owns the window handle runs as administrator (False if unknown)."""
    try:
        return _pid_elevated(_window_pid(handle)) is True
    except Exception:      # noqa: BLE001
        return False


def self_elevated() -> bool:
    """True if Wisp itself runs as administrator."""
    import os
    try:
        return _pid_elevated(os.getpid()) is True
    except Exception:      # noqa: BLE001
        return False


def pid_alive(pid: int) -> bool:
    """True if a process with this pid is still running (never os.kill on Windows: it terminates)."""
    from ctypes import wintypes
    k = ctypes.windll.kernel32
    k.OpenProcess.restype = wintypes.HANDLE
    h = k.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h:
        return False
    try:
        code = wintypes.DWORD()
        return bool(k.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259   # STILL_ACTIVE
    finally:
        k.CloseHandle(h)


def browser_url(handle: Any) -> str:
    try:
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_element_info import UIAElementInfo
        win = UIAWrapper(UIAElementInfo(handle))
        for elem in win.descendants(control_type="Edit"):
            try:
                name = (elem.element_info.name or "").lower()
                if any(n in name for n in _ADDRESS_BAR_NAMES):
                    url = elem.get_value()
                    return url or ""
            except Exception:
                continue
    except Exception:
        pass
    return ""


def bring_to_front(widget: Any) -> None:
    try:
        ctypes.windll.user32.SetForegroundWindow(int(widget.winId()))
    except Exception:
        pass


def enable_blur(widget: Any, tint: Optional[int] = None) -> bool:
    hwnd = int(widget.winId())
    return enable_acrylic(hwnd) if tint is None else enable_acrylic(hwnd, tint)


def prepare_app(qt_app: Any = None, overlay_widget: Any = None) -> None:
    """Nothing to do on Windows (macOS hides the Dock icon here)."""


def permissions() -> dict:
    return {"accessibility": True, "screen_recording": True}


# ---- global hotkey: RegisterHotKey (consumed by Windows, works on the desktop), pynput fallback ----

_MOD_ALT, _MOD_CONTROL, _MOD_SHIFT, _MOD_WIN, _MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x8, 0x4000
_WM_HOTKEY = 0x0312
_HOTKEY_ID = 0x5715
_MOD_NAMES = {"alt": _MOD_ALT, "alt_l": _MOD_ALT, "alt_r": _MOD_ALT,
              "ctrl": _MOD_CONTROL, "ctrl_l": _MOD_CONTROL, "ctrl_r": _MOD_CONTROL,
              "shift": _MOD_SHIFT, "shift_l": _MOD_SHIFT, "shift_r": _MOD_SHIFT,
              "cmd": _MOD_WIN, "win": _MOD_WIN}
_KEY_VKS = {"space": 0x20, "enter": 0x0D, "tab": 0x09, "esc": 0x1B}


def parse_hotkey(hotkey: str) -> tuple:
    """pynput-style "<alt>+<space>" / "<ctrl>+<shift>+k" -> (RegisterHotKey modifiers, virtual-key).
    Raises ValueError for anything RegisterHotKey cannot express."""
    mods, vk = 0, None
    for raw in (hotkey or "").split("+"):
        part = raw.strip().lower().strip("<>")
        if not part:
            raise ValueError(f"empty key in {hotkey!r}")
        if part in _MOD_NAMES:
            mods |= _MOD_NAMES[part]
        elif vk is not None:
            raise ValueError(f"{hotkey!r} has more than one non-modifier key")
        elif part in _KEY_VKS:
            vk = _KEY_VKS[part]
        elif len(part) == 1 and part.isascii() and part.isalnum():
            vk = ord(part.upper())
        elif part[0] == "f" and part[1:].isdigit() and 1 <= int(part[1:]) <= 24:
            vk = 0x70 + int(part[1:]) - 1
        else:
            raise ValueError(f"unsupported key {part!r} in {hotkey!r}")
    if vk is None:
        raise ValueError(f"{hotkey!r} has no non-modifier key")
    return mods | _MOD_NOREPEAT, vk


def _user32():
    return ctypes.windll.user32


def _wait_message(user32) -> Optional[int]:
    """Block for the next thread message: its message id, or None when the loop should end."""
    from ctypes import wintypes
    msg = wintypes.MSG()
    got = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
    return msg.message if got > 0 else None


def _pynput_hotkey(hotkey: str, callback: Callable[[], None]) -> None:
    from pynput import keyboard as kb
    with kb.GlobalHotKeys({hotkey: callback}) as h:
        h.join()


def _hotkey_thread(hotkey: str, callback: Callable[[], None]) -> None:
    try:
        mods, vk = parse_hotkey(hotkey)
        u = _user32()
        ok = u.RegisterHotKey(None, _HOTKEY_ID, mods, vk)
    except Exception as e:      # noqa: BLE001
        log.warning("hotkey %r could not be registered (%s) — falling back to pynput", hotkey, e)
        ok = False
    if not ok:
        log.warning("hotkey taken by another app — falling back to pynput")
        _pynput_hotkey(hotkey, callback)
        return
    log.info("hotkey %s registered with Windows (RegisterHotKey)", hotkey)
    try:
        while True:
            message = _wait_message(u)
            if message is None:
                break
            if message == _WM_HOTKEY:
                try:
                    callback()
                except Exception:       # noqa: BLE001
                    log.exception("hotkey callback failed")
    finally:
        u.UnregisterHotKey(None, _HOTKEY_ID)


def start_hotkey(hotkey: str, callback: Callable[[], None]) -> None:
    """Listen for the global hotkey on a daemon thread; returns immediately. RegisterHotKey keys are
    consumed by Windows (no window menu on Alt+Space) and survive a busy process, unlike hooks."""
    threading.Thread(target=_hotkey_thread, args=(hotkey, callback), daemon=True,
                     name="wisp-hotkey").start()


def _key_down(vk: int) -> bool:
    return bool(ctypes.windll.user32.GetAsyncKeyState(vk) & 0x8000)


class KeyWatcher:
    """Polls GetAsyncKeyState; one callback per physical press (rising edge)."""

    def __init__(self, keys: set, on_press: Callable[[str], None], interval: float = 0.05):
        self._names = [k for k in _VK if k in keys]
        self._on_press = on_press
        self._interval = interval
        self._prev = {k: False for k in self._names}
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None

    def tick(self) -> None:
        cur = {k: _key_down(_VK[k]) for k in self._names}
        for k in self._names:
            if cur[k] and not self._prev[k]:
                try:
                    self._on_press(k)
                except Exception:
                    log.exception("key callback failed")
        self._prev = cur

    def _run(self) -> None:
        while not self._stop.is_set():
            self.tick()
            self._stop.wait(self._interval)

    def start(self) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
