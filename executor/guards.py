# executor/guards.py — pure safety checks run before a tool executes (refuse window-closing shortcuts).
# Used by: executor/runner.py (closing_refusal, target_mismatch).
# Rule: no side effects here; keep it unit-testable.

import difflib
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
    return (f"refused: {combo} would close a window the user didn't ask to close. "
            "To open an app, call open_app('<app name>').")


# ---- element target check: the model's stated target must match the element it picked ----

_PUNCT = re.compile(r"[^\w\s]|_", re.UNICODE)


def _norm(s) -> str:
    return " ".join(_PUNCT.sub(" ", str(s or "").casefold()).split())


def target_mismatch(element, target):
    """None if `target` plausibly names `element`, else a refusal string for the model.

    Accepts: unnamed elements (nothing to check); target contained in the name/value as whole words
    (or the reverse); >= 60% of the target's words found in the name/value; difflib ratio >= 0.75."""
    name, value = _norm(getattr(element, "name", "")), _norm(getattr(element, "value", ""))
    tgt = _norm(target)
    if not name and not value:
        return None
    if tgt:
        for cand in (name, value):
            if cand and (f" {tgt} " in f" {cand} " or f" {cand} " in f" {tgt} "):   # whole words only
                return None
            if cand:
                toks, ctoks = tgt.split(), set(cand.split())
                if sum(t in ctoks for t in toks) / len(toks) >= 0.6:
                    return None
                if difflib.SequenceMatcher(None, tgt, cand).ratio() >= 0.75:
                    return None
    shown = getattr(element, "name", "") or getattr(element, "value", "")
    return (f'refused: {element.id} is {element.role} "{shown}", not "{target}". '
            f'Use the id whose name matches, or find_elements("{target}").')


# ---- never overwrite existing text unless asked; never act inside a secrets file ----

_REPLACE_WORDS = re.compile(
    r"\b(replace[sd]?|replacing|clear(?:s|ed|ing)?|change[sd]?|changing|overwrit(?:e[sd]?|ing)|"
    r"edit(?:s|ed|ing)?|update[sd]?|updating|renam(?:e[sd]?|ing)|sets?)\b", re.I)


def task_allows_replace(task: str) -> bool:
    return bool(_REPLACE_WORDS.search(task or ""))


def overwrite_refusal(element, action: str, task: str):
    """Refuse set_value on a non-empty element unless the task asks to replace/clear/change it."""
    if action != "set_value" or task_allows_replace(task):
        return None
    if not str(getattr(element, "value", "") or "").strip():
        return None
    return (f"refused: {element.id} already has text; set_value would replace it. "
            "Use type_into to add text, or ask the user.")


def sensitive_refusal(snapshot, task: str):
    """Refuse any action while a secrets file (.env, *.pem ...) is in focus, unless the task names it."""
    if snapshot is None or getattr(snapshot, "sensitive", False) is not True:
        return None
    name = str(getattr(snapshot, "sensitive_file", "") or "").lower()
    if name and name in (task or "").lower():
        return None
    return (f"refused: the focused window is a sensitive file ({name or 'secrets file'}); "
            "I won't read or change it. open_app a new document (or press_keys('ctrl+n') for "
            "a new tab), or ask the user.")
