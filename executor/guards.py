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
