# context/detector.py — detects the active app, domain, selected text and browser URL.
# Used by: main.py, ai/loop.py, bench/run_bench.py.
# Rule: OS calls go through wisp_platform (plat), never win32 directly.

import time
from dataclasses import dataclass, field

import config
from wisp_platform import plat

_OWN_TITLES    = {"assistant-cursor-overlay"}
_OWN_PROC_NAMES = {"python.exe", "python", "python3"}   # the bare names are the macOS ones

def is_own_window(app) -> bool:
    """True for Wisp's own overlay/panel windows (an AppInfo from plat.foreground_app)."""
    if app is None:
        return False
    return ((app.title or "") in _OWN_TITLES
            or (app.process_name or "").lower() in _OWN_PROC_NAMES)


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
        def _info_for(app) -> "ContextInfo | None":
            if app is None:
                return None
            hwnd, title = app.handle, app.title
            if not title or title in _OWN_TITLES:
                return None
            try:
                if not app.process_name:
                    return None
                proc_name = app.process_name.lower()
                # Skip our own Python process regardless of window title
                if proc_name in _OWN_PROC_NAMES:
                    return None
                app_name = APP_NAMES.get(proc_name, app.process_name.replace(".exe", ""))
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

        info = _info_for(plat.foreground_app())
        if info:
            return info

        for h in plat.list_windows():
            i = _info_for(plat.window_info(h))
            if i and i.window_title:
                return i

    except Exception:
        pass

    return ContextInfo(app_name="Unknown", process_name="unknown",
                       window_title="", domain="generic")


_MAX_SELECTION_CHARS = 500


def _get_selected_text() -> str:
    """
    Best-effort capture of the user's current selection via simulated
    Ctrl+C (Cmd+C on macOS), with clipboard save/restore.  Returns "" on any failure.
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
        pyautogui.hotkey(config.MOD_KEY, "c")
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


def _get_browser_url(hwnd) -> str:
    """Read the browser address bar via UIA.  Best-effort, fail-silent."""
    try:
        return plat.browser_url(hwnd)
    except Exception:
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
