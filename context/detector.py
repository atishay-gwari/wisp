# context/detector.py — detect the active foreground window

import time
from dataclasses import dataclass, field

import config

_OWN_TITLES    = {"assistant-cursor-overlay"}
_OWN_PROC_NAME = "python.exe"

APP_NAMES = {
    "chrome.exe":   "Google Chrome",
    "msedge.exe":   "Microsoft Edge",
    "firefox.exe":  "Mozilla Firefox",
    "winword.exe":  "Microsoft Word",
    "excel.exe":    "Microsoft Excel",
    "powerpnt.exe": "Microsoft PowerPoint",
    "notepad.exe":  "Notepad",
    "code.exe":     "Visual Studio Code",
    "explorer.exe": "File Explorer",
    "slack.exe":    "Slack",
    "discord.exe":  "Discord",
    "spotify.exe":  "Spotify",
    "outlook.exe":  "Microsoft Outlook",
    "teams.exe":    "Microsoft Teams",
    "onenote.exe":  "OneNote",
}

DOMAIN_PLACEHOLDER = {
    "browser": "What do you want to do in {app}?",
    "office":  "What do you want to do in {app}?",
    "chess":   "What chess move or analysis do you need?",
    "vscode":  "What do you want to do in VS Code?",
    "generic": "What are you trying to do?",
}


@dataclass
class ContextInfo:
    app_name: str
    process_name: str
    window_title: str
    domain: str
    selection_text: str = ""
    browser_url: str = ""

    def input_placeholder(self) -> str:
        template = DOMAIN_PLACEHOLDER.get(self.domain, DOMAIN_PLACEHOLDER["generic"])
        return template.format(app=self.app_name)


def detect() -> ContextInfo:
    try:
        import win32gui
        import win32process
        import psutil

        def _info_for(hwnd) -> "ContextInfo | None":
            if not win32gui.IsWindowVisible(hwnd):
                return None
            title = win32gui.GetWindowText(hwnd)
            if not title or title in _OWN_TITLES:
                return None
            try:
                _, pid = win32process.GetWindowThreadProcessId(hwnd)
                proc = psutil.Process(pid)
                proc_name = proc.name().lower()
                # Skip our own Python process regardless of window title
                if proc_name == _OWN_PROC_NAME:
                    return None
                app_name = APP_NAMES.get(proc_name, proc.name().replace(".exe", ""))
                domain = _classify_domain(proc_name, title)
                info = ContextInfo(
                    app_name=app_name,
                    process_name=proc_name,
                    window_title=title,
                    domain=domain,
                )
                info.selection_text = _get_selected_text()
                if domain == "browser":
                    info.browser_url = _get_browser_url(hwnd)
                return info
            except Exception:
                return None

        hwnd = win32gui.GetForegroundWindow()
        info = _info_for(hwnd)
        if info:
            return info

        result = []
        def _enum(hwnd, _):
            if result:
                return
            i = _info_for(hwnd)
            if i and i.window_title:
                result.append(i)
        win32gui.EnumWindows(_enum, None)

        if result:
            return result[0]

    except Exception:
        pass

    return ContextInfo(app_name="Unknown", process_name="unknown",
                       window_title="", domain="generic")


_MAX_SELECTION_CHARS = 500


def _get_selected_text() -> str:
    """
    Best-effort capture of the user's current selection via simulated
    Ctrl+C, with clipboard save/restore.  Returns "" on any failure.
    """
    if not config.CONTEXT_SELECTION_ENABLED:
        return ""
    try:
        import pyperclip
        import pyautogui

        try:
            saved = pyperclip.paste()
        except Exception:
            saved = ""

        pyperclip.copy("")           # sentinel: empty means nothing copied
        pyautogui.hotkey("ctrl", "c")
        time.sleep(0.15)
        selection = pyperclip.paste()

        try:
            pyperclip.copy(saved)
        except Exception:
            pass

        selection = (selection or "").strip()
        if len(selection) > _MAX_SELECTION_CHARS:
            selection = selection[:_MAX_SELECTION_CHARS] + "…"
        return selection
    except Exception:
        return ""


_ADDRESS_BAR_NAMES = ("address and search bar", "search or enter address",
                      "address bar")


def _get_browser_url(hwnd) -> str:
    """Read the browser address bar via UIA.  Best-effort, fail-silent."""
    try:
        from pywinauto.controls.uiawrapper import UIAWrapper
        from pywinauto.uia_element_info import UIAElementInfo
        win = UIAWrapper(UIAElementInfo(hwnd))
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


def _classify_domain(proc_name: str, title: str) -> str:
    title_lower = title.lower()
    if any(k in title_lower for k in ("chess", "lichess", "chess.com")):
        return "chess"
    if proc_name == "code.exe":
        return "vscode"
    if proc_name in ("chrome.exe", "msedge.exe", "firefox.exe"):
        return "browser"
    if proc_name in ("winword.exe", "excel.exe", "powerpnt.exe",
                     "onenote.exe", "outlook.exe"):
        return "office"
    return "generic"
