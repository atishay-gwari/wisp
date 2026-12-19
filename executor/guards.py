# executor/guards.py — pure safety checks run before a tool executes (refuse window-closing shortcuts).
# Used by: executor/runner.py.
# Rule: no side effects here; keep it unit-testable.

import re
import sys

_CLOSERS = {"alt+f4", "ctrl+w", "ctrl+shift+w", "ctrl+q", "cmd+w", "cmd+q"}
_ALIASES = {"control": "ctrl", "command": "cmd", "meta": "cmd", "super": "cmd"}
_CLOSE_WORDS = re.compile(r"\b(close|closes|closing|quit|exit|shut)\b", re.I)


def normalize_combo(keys: str, platform: str = sys.platform) -> str:
    """Lowercase, '-'->'+', no spaces; control->ctrl; command/meta/super->cmd (win->cmd only on macOS)."""
    parts = [p for p in re.split(r"[+\-]", str(keys).lower().replace(" ", "")) if p]
    mapped = []
    for p in parts:
        p = _ALIASES.get(p, p)
        if p == "win" and platform == "darwin":
            p = "cmd"
        mapped.append(p)
    return "+".join(mapped)


def task_allows_closing(task: str) -> bool:
    return bool(_CLOSE_WORDS.search(task or ""))


def closing_refusal(keys: str, task: str, platform: str = sys.platform):
    """Return an error string if `keys` would close a window the task didn't ask to close, else None."""
    combo = normalize_combo(keys, platform)
    if combo not in _CLOSERS or task_allows_closing(task):
        return None
    opener = "cmd+space" if platform == "darwin" else "win"
    return (f"refused: {combo} would close a window the user didn't ask to close. "
            f"To open an app, press_keys('{opener}'), type_text('<app name>'), press_keys('enter').")
