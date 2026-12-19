# a11y/tree.py — normalised accessibility snapshot and the compact element text the model reads.
# Used by: a11y/act.py, a11y/provider.py, executor/observer.py.
# Rule: password/secret fields never reach the model; bounds here are screen pixels.

# Both backends (agent-desktop MCP, Windows UIA fallback) are converted into the same
# Snapshot of Elements.  The model sees only short ids ("e12"); refs and bounds stay
# on the Python side.  Bounds are SCREEN pixels (never image coordinates).

from __future__ import annotations

import fnmatch
import re
import time
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Tuple

import config
from a11y.client import iter_refs

# States that mean "not on screen right now" -> element is dropped.
HIDDEN_STATES = {"offscreen", "hidden", "invisible"}

# States worth showing the model, in display order (anything else is omitted).
SHOWN_STATES = ("checked", "unchecked", "on", "off", "selected", "expanded", "collapsed",
                "disabled", "focused", "readonly", "pressed", "indeterminate")

# Never let the model (or logs) see the contents of these fields.
SECRET_STATES = {"protected", "password", "secure"}


def _is_secret(role: str, name: str, states: List[str]) -> bool:
    return ("password" in role or bool(SECRET_STATES.intersection(states))
            or (role in ("textfield", "searchfield") and "password" in name.lower()))


# -----------------------------------------------------------------------
# Secret redaction — applied to every name/value/title before it can reach the model or logs
# -----------------------------------------------------------------------

REDACTED = "[redacted]"

_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")
_KV = re.compile(
    r"(?P<key>[A-Za-z0-9_.-]*(?:api[_-]?key|secret|token|passw(?:or)?d|pwd|bearer"
    r"|auth(?:orization)?(?![A-Za-z]))[A-Za-z0-9_.-]*)(?P<sep>\s*[:=]\s*)"
    r"[\"']?(?:Bearer\s+)?[^\s\"']+", re.I)
_TOKEN_PATTERNS = [re.compile(p) for p in (
    r"sk-[A-Za-z0-9_-]{16,}",
    r"(?:ghp|gho|ghs|github_pat)_[A-Za-z0-9_]{20,}",
    r"AKIA[0-9A-Z]{16}",
    r"xox[abpr]-[A-Za-z0-9-]{10,}",
    r"AIza[0-9A-Za-z_-]{30,}",
    r"eyJ[\w-]{10,}\.[\w-]{10,}\.[\w-]{10,}",
)]
_LONG_TOKEN = re.compile(r"(?<![A-Za-z0-9+/_=-])[A-Za-z0-9+/_=-]{32,}(?![A-Za-z0-9+/_=-])")


def _kv_sub(m):
    if m.group(0).endswith(REDACTED):
        return m.group(0)
    return m.group("key") + m.group("sep") + REDACTED


def _entropy_sub(m):
    t = m.group(0)
    if (any(c.isalpha() for c in t) and any(c.isdigit() for c in t) and len(set(t)) >= 12):
        return REDACTED
    return t


def redact(text):
    """Replace secret-looking substrings with [redacted]. Non-strings pass through."""
    if not isinstance(text, str) or not text:
        return text
    if _PEM.search(text):
        return REDACTED
    text = _KV.sub(_kv_sub, text)
    for pat in _TOKEN_PATTERNS:
        text = pat.sub(REDACTED, text)
    return _LONG_TOKEN.sub(_entropy_sub, text)


# Documents that hold secrets: when one is open, no field VALUES reach the model.
SENSITIVE_FILE_PATTERNS = (".env", ".env.*", "*.pem", "*.key", "id_rsa", "id_ed25519",
                           "credentials", ".npmrc", ".pypirc", "secrets.*", "*.kdbx")
_TITLE_SPLIT = re.compile(r"\s+[-\u2013\u2014|]\s+")
_TEXT_ROLES = {"textfield", "document", "editor", "edit", "textarea", "searchfield"}


def sensitive_filename(text):
    """The secrets-file name found in a window/tab title (e.g. '*.env - Notepad' -> '.env'),
    or None."""
    for seg in _TITLE_SPLIT.split(text or ""):
        seg = seg.strip().lstrip("*\u25cf\u2022 ").strip()
        base = re.split(r"[\\/]", seg)[-1].strip().lower()
        if base and any(fnmatch.fnmatchcase(base, p) for p in SENSITIVE_FILE_PATTERNS):
            return base
    return None


# Roles that make up long lists (files, tree rows...).  Trimmed first when over the limit.
LIST_ROLES = {"option", "listitem", "treeitem", "row", "cell"}

# Unnamed elements of these roles carry no information for the model -> not shown.
_CONTAINER_ROLES = {"group", "outline", "pane", "generic", "window", "toolbar", "tablist",
                    "listbox", "list", "tree", "table", "menu", "menubar", "separator"}

_VALUE_ROLES = {"textfield", "combobox", "searchfield", "slider", "spinner"}

# agent-desktop only emits "checked" when set; an absent flag on these roles means OFF.
_TOGGLE_ROLES = {"switch", "checkbox", "radiobutton", "radio", "togglebutton", "menuitemcheckbox"}

_UIA_ROLE = {"Edit": "textfield", "Document": "textfield", "CheckBox": "checkbox",
             "ListItem": "listitem", "TreeItem": "treeitem", "MenuItem": "menuitem",
             "TabItem": "tab", "Hyperlink": "link", "ComboBox": "combobox",
             "RadioButton": "radio"}

NAME_MAX = 80
VALUE_MAX = 40


@dataclass
class Element:
    id: str
    ref: Optional[str]
    role: str
    name: str
    value: Optional[str]
    states: List[str]
    bounds: Tuple[int, int, int, int]      # x, y, w, h  (screen px)
    index: int

    def center(self) -> Tuple[int, int]:
        x, y, w, h = self.bounds
        return int(round(x + w / 2)), int(round(y + h / 2))

    def label(self) -> str:
        """Short description used in results: e12 switch "Night light"."""
        return f'{self.id} {self.role} "{_clean(self.name, NAME_MAX)}"'


@dataclass
class Snapshot:
    elements: List[Element] = field(default_factory=list)
    app: str = ""
    title: str = ""
    complete: bool = True
    source: str = "agent-desktop"          # "agent-desktop" | "uia"
    snapshot_id: Optional[str] = None
    taken_at: float = field(default_factory=time.time)
    sensitive: bool = False                # a secrets file is open: field values are hidden
    sensitive_file: str = ""
    window_id: Optional[str] = None        # exact window this was read from (agent-desktop id)
    web: bool = False                      # a browser page: deeper read, content-first row cap

    def get(self, element_id: str) -> Optional[Element]:
        key = (element_id or "").strip().lower()
        for el in self.elements:
            if el.id == key:
                return el
        return None

    def find(self, text: str) -> List[Element]:
        """Case-insensitive substring match: name matches first, then value matches."""
        needle = (text or "").strip().lower()
        if not needle:
            return []
        by_name = [e for e in self.elements if needle in (e.name or "").lower()]
        seen = {e.id for e in by_name}
        by_value = [e for e in self.elements
                    if e.id not in seen and needle in (e.value or "").lower()]
        return by_name + by_value


# -----------------------------------------------------------------------
# Builders
# -----------------------------------------------------------------------

def _build(raw: Iterable[dict], app: str, title: str, complete: bool, source: str,
           snapshot_id: Optional[str]) -> Snapshot:
    """raw: dicts {ref, role, name, value, bounds(x,y,w,h tuple|None), states}."""
    elements: List[Element] = []
    seen = set()
    for r in raw:
        b = r.get("bounds")
        if not b:
            continue
        x, y, w, h = b
        if w <= 0 or h <= 0:
            continue
        states = [str(s).lower() for s in (r.get("states") or [])]
        if HIDDEN_STATES.intersection(states):
            continue
        role = (r.get("role") or "").lower()
        name = redact((r.get("name") or "").strip())
        key = (role, name, (x, y, w, h))
        if key in seen:
            continue
        seen.add(key)
        value = r.get("value")
        if _is_secret(role, name, states):
            value = None
        value = value if isinstance(value, str) else (None if value is None else str(value))
        value = redact(value)
        idx = len(elements)
        elements.append(Element(id=f"e{idx + 1}", ref=r.get("ref"), role=role, name=name,
                                value=value, states=states,
                                bounds=(int(x), int(y), int(w), int(h)), index=idx))
    # Sensitive document open (window title, or the selected tab / a document's name)?
    secret_file = sensitive_filename(title)
    if not secret_file:
        for e in elements:
            if (e.role == "tab" and "selected" in e.states) or e.role in _TEXT_ROLES:
                secret_file = sensitive_filename(e.name)
                if secret_file:
                    break
    if secret_file:
        for e in elements:
            if e.role in _TEXT_ROLES:
                e.value = None
    return Snapshot(elements=elements, app=redact(app or ""), title=redact(title or ""),
                    complete=complete, source=source, snapshot_id=snapshot_id,
                    sensitive=bool(secret_file), sensitive_file=secret_file or "")


def from_agent_desktop(data: dict) -> Snapshot:
    raw = []
    for row in iter_refs(data):
        b = row.get("bounds")
        bounds = None
        if isinstance(b, dict):
            try:
                bounds = (round(b["x"]), round(b["y"]), round(b["width"]), round(b["height"]))
            except (KeyError, TypeError):
                bounds = None
        states = [str(x).lower() for x in row.get("states") or []]
        if row.get("role", "").lower() in _TOGGLE_ROLES:
            on = "checked" in states
            if row["role"].lower() == "switch":
                states = [x for x in states if x != "checked"] + ["on" if on else "off"]
            elif not on and "unchecked" not in states:
                states.append("unchecked")
        raw.append({**row, "bounds": bounds, "states": states})
    window = data.get("window")
    title = ""
    if isinstance(window, dict):
        title = window.get("title") or window.get("name") or ""
    elif isinstance(window, str):
        title = window
    app = data.get("app")
    if isinstance(app, dict):
        app = app.get("name") or ""
    return _build(raw, app or "", title, bool(data.get("complete", True)), "agent-desktop",
                  data.get("snapshot_id"))


def from_uia_rows(rows: Iterable[dict], app: str = "", title: str = "") -> Snapshot:
    raw = []
    for r in rows:
        if r.get("offscreen"):
            continue
        t = r.get("type", "")
        raw.append({
            "ref": None,
            "role": _UIA_ROLE.get(t, t.lower()),
            "name": r.get("name", ""),
            "value": r.get("value") or None,
            "bounds": (r["left"], r["top"], r["right"] - r["left"], r["bottom"] - r["top"]),
            "states": [],
        })
    return _build(raw, app, title, True, "uia", None)


# -----------------------------------------------------------------------
# Text for the model
# -----------------------------------------------------------------------

def _clean(text: str, limit: int) -> str:
    text = "".join(" " if unicodedata.category(ch) == "Cc" else ch for ch in (text or "")
                   if unicodedata.category(ch) not in ("Co", "Cf"))
    text = " ".join(text.split()).replace('"', "'")
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _shown(el: Element) -> bool:
    if el.name:
        return True
    if el.role in _CONTAINER_ROLES:
        return bool(el.value)
    return True      # unnamed text fields, buttons... stay targetable


def _row(el: Element) -> str:
    parts = [el.id, el.role or "element", f'"{_clean(el.name, NAME_MAX)}"']
    states = [s for s in SHOWN_STATES if s in el.states]
    if states:
        parts.append("[" + ", ".join(states) + "]")
    if el.value and (el.role in _VALUE_ROLES or not el.name):
        parts.append(f'value="{_clean(el.value, VALUE_MAX)}"')
    return " ".join(parts)


row_text = _row


def _listy_ids(visible: List[Element]) -> set:
    """Ids of list-like elements.  Besides LIST_ROLES this includes the per-row rename
    editors Explorer exposes (one textfield inside every file option) unless focused."""
    rows = [e for e in visible if e.role in LIST_ROLES]
    ids = {e.id for e in rows}
    boxes = [e.bounds for e in rows]
    for e in visible:
        if e.role != "textfield" or "focused" in e.states:
            continue
        cx, cy = e.center()
        if any(x <= cx <= x + w and y <= cy <= y + h for x, y, w, h in boxes):
            ids.add(e.id)
    return ids


# Web pages: page content outranks browser chrome; within the page, things you can act on or read
# (links, headings, fields, buttons) outrank layout groups.  Lower number = kept first.
_WEB_CHROME_KEEP = 25
_WEB_PRIORITY = {"link": 0, "heading": 0, "textfield": 0, "searchfield": 0, "combobox": 0,
                 "button": 1, "checkbox": 1, "radio": 1, "radiobutton": 1, "switch": 1,
                 "tab": 1, "menuitem": 1, "option": 2, "listitem": 2, "treeitem": 2}


def _page_box(visible: List[Element]) -> Optional[Tuple[int, int, int, int]]:
    docs = [e.bounds for e in visible if e.role in ("document", "webarea")]
    return max(docs, key=lambda b: b[2] * b[3]) if docs else None


def _choose_web(visible: List[Element], limit: int) -> List[Element]:
    """Over the cap: keep the address bar / tab basics (first _WEB_CHROME_KEEP chrome rows) and
    fill the rest with page content by priority, then restore document order."""
    box = _page_box(visible)
    if box is None:
        return visible[:limit]
    bx, by, bw, bh = box

    def in_page(e: Element) -> bool:
        cx, cy = e.center()
        return bx <= cx <= bx + bw and by <= cy <= by + bh

    chrome = [e for e in visible if not in_page(e)][:_WEB_CHROME_KEEP]
    keep = {e.id for e in chrome}
    page = [e for e in visible if in_page(e)]
    ranked = sorted(page, key=lambda e: (_WEB_PRIORITY.get(e.role, 3), e.index))
    keep.update(e.id for e in ranked[:max(0, limit - len(chrome))])
    return [e for e in visible if e.id in keep]


def to_rows(snapshot: Snapshot, limit: Optional[int] = None) -> str:
    web = bool(getattr(snapshot, "web", False))
    if limit is None:
        limit = (getattr(config, "A11Y_WEB_MAX_ROWS", config.A11Y_MAX_ROWS) if web
                 else config.A11Y_MAX_ROWS)
    visible = [e for e in snapshot.elements if _shown(e)]
    total = len(visible)
    if web:
        chosen = visible if total <= limit else _choose_web(visible, limit)
    else:
        listy_ids = _listy_ids(visible)
        other = [e for e in visible if e.id not in listy_ids]
        listy = [e for e in visible if e.id in listy_ids]
        keep = {e.id for e in other}
        room = max(0, limit - len(other))
        keep.update(e.id for e in listy[:room])
        chosen = [e for e in visible if e.id in keep]
    hidden = total - len(chosen)

    head = f"Window: {snapshot.app or 'unknown'} — {snapshot.title or 'untitled'} ({total} elements"
    if hidden:
        head += f", showing {len(chosen)}"
    head += ")"
    if snapshot.sensitive:
        head += " (values hidden: sensitive file open)"
    if not snapshot.complete:
        head += " [partial: page is larger than what was read]"
    lines = [head] + [_row(e) for e in chosen]
    if hidden:
        lines.append(f"(+{hidden} more list items not shown — use find_element(text) to locate one)")
    return "\n".join(lines)
