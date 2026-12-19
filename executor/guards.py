# executor/guards.py — pure safety checks run before a tool executes (refuse window-closing shortcuts).
# Used by: executor/runner.py (closing_refusal, target_mismatch, reason_mismatch, editable_refusal), executor/dispatch.py (build_url).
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


# ---- reason/target consistency: the reason must not name a different element than the one chosen ----

_QUOTED = re.compile(r"""(?<!\w)'([^'\n]+)'(?!\w)|"([^"\n]+)"|\u201c([^\u201d\n]+)\u201d""")
_QUOTE_MIN = 3


def reason_mismatch(element, reason, target=""):
    """None unless `reason` quotes a name ('X', "X" or curly quotes) that matches neither the element
    (same matching as target_mismatch) nor the declared target. If the reason quotes several names,
    one matching is enough. Quotes shorter than 3 characters are ignored."""
    if element is None or not reason:
        return None
    quotes = [next(g for g in m.groups() if g).strip() for m in _QUOTED.finditer(str(reason))]
    quotes = [q for q in quotes if len(q) >= _QUOTE_MIN]
    if not quotes:
        return None
    tgt = _norm(target)
    for q in quotes:
        if target_mismatch(element, q) is None or (tgt and _norm(q) and _norm(q) in tgt):
            return None
    q = quotes[0]
    shown = getattr(element, "name", "") or getattr(element, "value", "")
    if not shown:
        return None
    return (f'refused: your reason names "{q}" but {element.id} is {element.role} "{shown}". '
            f'Use the id whose name is "{q}" or find_elements("{q}").')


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


# ---- type_into / set_value only make sense on editable roles ----

# Roles agent-desktop (and our UIA fallback, a11y/tree.py _UIA_ROLE) report for text entry, plus
# value-bearing controls that accept typed input.
EDITABLE_ROLES = frozenset({"textfield", "textarea", "textbox", "searchfield", "combobox", "document",
                            "edit", "richedit", "spinner", "slider"})
_TYPING_ACTIONS = ("type", "set_value")


def editable_refusal(element, action: str):
    """Refuse typing into a label/button/group etc. The pointer fallback would click it and type
    into whatever has focus, which is how text ends up in the wrong place."""
    if action not in _TYPING_ACTIONS or element is None:
        return None
    role = str(getattr(element, "role", "") or "").lower()
    if role in EDITABLE_ROLES:
        return None
    return (f"refused: {element.id} is {role or 'an element'}, not editable. To type into the app, "
            "use type_text (keys go to the focused window), or pick a textfield.")


# ---- open_url arguments: a URL or a search query, http(s) only ----

_SEARCH = "https://www.google.com/search?q="
_SCHEME = re.compile(r"^[a-z][a-z0-9+.\-]*:", re.I)


def build_url(args: dict):
    """(url, None) from open_url args, or (None, error). Only http/https are opened, so the model
    cannot launch files or other protocol handlers through this tool."""
    from urllib.parse import quote_plus
    url, query = str(args.get("url") or "").strip(), str(args.get("query") or "").strip()
    if url:
        if not _SCHEME.match(url):
            url = "https://" + url if "." in url and " " not in url else ""
            if not url:
                query = query or str(args.get("url")).strip()      # "transformers explained" -> search
        elif not url.lower().startswith(("http://", "https://")):
            return None, "open_url only opens http(s) links"
    if url:
        return url, None
    if query:
        return _SEARCH + quote_plus(query), None
    return None, "open_url needs url or query"
