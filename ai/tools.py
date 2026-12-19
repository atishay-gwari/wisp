# ai/tools.py — the one table describing every agent tool (schema, label, voice, Safe Mode flags).
# Used by: ai/coords.py, ai/llm.py, ai/loop.py, executor/dispatch.py, executor/observer.py, executor/runner.py, ui/confirm_dialog.py.
# Rule: stdlib imports only, so any layer can import it.

from dataclasses import dataclass
from typing import Callable, Optional

LEGACY, ELEMENT = "legacy", "element"
BOTH = frozenset({LEGACY, ELEMENT})


@dataclass(frozen=True)
class Tool:
    name: str
    description: str                       # sent to the model
    params: dict                           # JSON-schema "properties" sent to the model
    required: tuple = ()
    label: str = ""                        # spinner / tooltip title
    voice: Optional[Callable[[dict], str]] = None    # TTS sentence; None = silent
    detail: Optional[Callable[[dict], str]] = None   # tooltip / log line; None = ""
    destructive: bool = False              # Safe Mode asks first
    changes_screen: bool = True            # a fresh element list follows it
    counts_as_step: bool = True            # counted in the returned step total
    animates: bool = False                 # cursor flies to the target first
    burst: bool = False                    # click burst after arriving
    keyboard: bool = False                 # tooltip beside the cursor, no movement
    coords: tuple = ()                     # image-space arg names; first pair is the target
    element_action: Optional[str] = None   # a11y.act action (element tools only)
    modes: frozenset = BOTH                # which prompt modes offer it


# ---- detail / voice helpers (output text must not change: tests pin it) ----

def _reason_or_xy(a):
    return a.get("reason", f"({int(a.get('x',0))}, {int(a.get('y',0))})")


def _quoted_text(a):
    return f"'{a.get('text', '')}'"


def _reason_or_id(a):
    return a.get("reason") or str(a.get("id", ""))


def _id_and_text(a):
    t = a.get("text", "")
    return f'{a.get("id", "")}: "{t[:40]}{"…" if len(t)>40 else ""}"'


def _url_or_query(a):
    return str(a.get("url") or a.get("query") or "")


def _typed(a):
    t = a.get("text", "")
    return f'"{t[:40]}{"…" if len(t)>40 else ""}"'


def _scroll_detail(a):
    if "x" not in a and "y" not in a:
        return f"{a.get('direction','down')} " + (f"at {a['id']}" if a.get("id") else "in the window")
    return f"{a.get('direction','down')} at ({int(a.get('x',0))},{int(a.get('y',0))})"


def _drag_detail(a):
    return (f"({int(a.get('x1',0))},{int(a.get('y1',0))}) → "
            f"({int(a.get('x2',0))},{int(a.get('y2',0))})")


def _say(verb):
    return lambda a: f"{verb} {a.get('reason', 'target')}"


_XY = ("x", "y")
_ID = {"type": "string", "description": "Element id from the latest list, e.g. e12"}


_TARGET = {"type": "string", "description":
           'The visible name of the element you mean, copied from the list (e.g. "Night light")'}


def _el_params(*extra):
    return {"id": dict(_ID), "target": dict(_TARGET), **{k: {"type": "string"} for k in extra}}


_ELEMENT_ONLY = frozenset({ELEMENT})
_LEGACY_ONLY = frozenset({LEGACY})

_TOOLS = [
    # ---- pixel / legacy tools (shared with element mode unless noted) ----
    Tool("screenshot", "Capture the current screen to see what changed after an action.",
         {}, label="📷  Checking screen…", changes_screen=False, counts_as_step=False),
    Tool("find_element",
         "Find a UI element by its visible text/label using Windows UI Automation. "
         "Returns exact PIXEL coordinates. Always prefer this over guessing.",
         {"text": {"type": "string", "description": "Visible label of the element"}},
         ("text",), label="🔍  Finding element…", detail=_quoted_text,
         changes_screen=False, counts_as_step=False),
    Tool("get_ui_controls",
         "List interactive controls (buttons, inputs, menus) in the focused window "
         "with their names and PIXEL positions.",
         {"filter": {"type": "string",
                     "description": "Only return controls whose name contains this text"}},
         label="🗂  Reading UI controls…", changes_screen=False, counts_as_step=False,
         modes=_LEGACY_ONLY),
    Tool("click", "Single-click at PIXEL coordinates.",
         {"x": {"type": "number", "description": "Pixel x"},
          "y": {"type": "number", "description": "Pixel y"},
          "reason": {"type": "string"}},
         ("x", "y", "reason"), label="👆  Clicking…", voice=_say("Clicking"),
         detail=_reason_or_xy, destructive=True, animates=True, burst=True, coords=_XY),
    Tool("double_click", "Double-click at PIXEL coordinates.",
         {"x": {"type": "number"}, "y": {"type": "number"}, "reason": {"type": "string"}},
         ("x", "y", "reason"), label="👆  Double-clicking…", voice=_say("Double-clicking"),
         detail=_reason_or_xy, destructive=True, animates=True, burst=True, coords=_XY),
    Tool("right_click", "Right-click at PIXEL coordinates.",
         {"x": {"type": "number"}, "y": {"type": "number"}, "reason": {"type": "string"}},
         ("x", "y", "reason"), label="👆  Right-clicking…", voice=_say("Right-clicking"),
         detail=_reason_or_xy, destructive=True, animates=True, burst=True, coords=_XY),
    Tool("type_text", "Type text into the currently focused input.",
         {"text": {"type": "string"}}, ("text",), label="⌨  Typing…",
         voice=lambda a: f"Typing: {a.get('text','')[:40]}", detail=_typed,
         destructive=True, keyboard=True),
    Tool("press_keys", "Press a keyboard shortcut. E.g. 'ctrl+shift+x', 'enter', 'win+d'.",
         {"keys": {"type": "string"}}, ("keys",), label="⌨  Pressing keys…",
         voice=lambda a: f"Pressing {a.get('keys','')}", detail=lambda a: a.get("keys", ""),
         destructive=True, keyboard=True),
    Tool("open_app",
         "Open an app by name, e.g. 'Notepad', or switch to its window if already open "
         "(result 'how': switched|launched). One step; the next element list is that app.",
         {"name": {"type": "string", "description": "App name as shown in the Start menu, e.g. Notepad"}},
         ("name",), label="🚀  Opening app…", voice=lambda a: f"Opening {a.get('name','')}",
         detail=lambda a: a.get("name", ""), destructive=True, keyboard=True),
    Tool("open_url",
         "Open a web page or a web search in the user's default browser (a new tab in their "
         "existing profile). Give url OR query. Prefer this to clicking an address bar.",
         {"url": {"type": "string", "description": "Full address, e.g. https://example.com"},
          "query": {"type": "string", "description": "Web search terms (opens a search page)"}},
         label="🌐  Opening link…", voice=lambda a: f"Opening {a.get('url') or a.get('query') or 'a page'}",
         detail=_url_or_query, destructive=True, keyboard=True),
    Tool("ask_user",
         "Ask the user a question when only they can decide or do something (sign in, CAPTCHA, which "
         "profile or account, an ambiguous choice, a permission prompt). Returns their typed answer.",
         {"question": {"type": "string"}}, ("question",), label="💬  Asking you…",
         voice=lambda a: a.get("question", "")[:120], detail=lambda a: a.get("question", ""),
         changes_screen=False, counts_as_step=False),
    Tool("scroll",
         "Scroll the mouse wheel. Give id (an element from the list: scrolls there) or x/y PIXEL "
         "coordinates; with neither it scrolls the middle of the active window. amount = wheel "
         "notches (default 3; use 5-10 for a web page). Then read the refreshed element list.",
         {"id": dict(_ID), "x": {"type": "number"}, "y": {"type": "number"},
          "direction": {"type": "string", "enum": ["up", "down"]},
          "amount": {"type": "integer"}},
         ("direction",), label="↕  Scrolling…",
         voice=lambda a: f"Scrolling {a.get('direction','down')}", detail=_scroll_detail,
         destructive=True, animates=True, coords=_XY),
    Tool("hover", "Move the mouse to PIXEL coordinates without clicking.",
         {"x": {"type": "number"}, "y": {"type": "number"}}, ("x", "y"),
         label="→  Moving to…", animates=True, coords=_XY),
    Tool("drag", "Click-drag between PIXEL coordinates.",
         {"x1": {"type": "number"}, "y1": {"type": "number"},
          "x2": {"type": "number"}, "y2": {"type": "number"},
          "reason": {"type": "string"}},
         ("x1", "y1", "x2", "y2", "reason"), label="↔  Dragging…",
         voice=lambda a: "Dragging element", detail=_drag_detail,
         destructive=True, animates=True, coords=("x1", "y1", "x2", "y2")),
    Tool("done", "Signal that the task is fully complete.",
         {"summary": {"type": "string"}}, ("summary",), label="✓  Done",
         voice=lambda a: f"Done. {a.get('summary','')}", detail=lambda a: a.get("summary", ""),
         changes_screen=False, counts_as_step=False),

    # ---- element tools (ids come from the on-screen element list) ----
    Tool("click_element", 'Click an element by id.', _el_params("reason"), ("id", "target", "reason"),
         label="👆  Clicking…", voice=_say("Clicking"), detail=_reason_or_id,
         destructive=True, animates=True, burst=True, element_action="click",
         modes=_ELEMENT_ONLY),
    Tool("double_click_element", 'Double-click an element by id.', _el_params("reason"),
         ("id", "target", "reason"), label="👆  Double-clicking…", voice=_say("Double-clicking"),
         detail=_reason_or_id, destructive=True, animates=True, burst=True,
         element_action="double_click", modes=_ELEMENT_ONLY),
    Tool("right_click_element", 'Right-click an element by id.', _el_params("reason"),
         ("id", "target", "reason"), label="👆  Right-clicking…", voice=_say("Right-clicking"),
         detail=_reason_or_id, destructive=True, animates=True, burst=True,
         element_action="right_click", modes=_ELEMENT_ONLY),
    Tool("toggle_element", 'Flip a switch or checkbox by id. Check its [state] first.',
         _el_params("reason"), ("id", "target", "reason"), label="🔘  Toggling…",
         voice=_say("Toggling"), detail=_reason_or_id, destructive=True, animates=True,
         burst=True, element_action="toggle", modes=_ELEMENT_ONLY),
    Tool("type_into", 'Type text into a text element by id (appends at the caret).',
         _el_params("text"), ("id", "target", "text"), label="⌨  Typing…",
         voice=lambda a: f"Typing: {a.get('text','')[:40]}", detail=_id_and_text,
         destructive=True, animates=True, element_action="type", modes=_ELEMENT_ONLY),
    Tool("set_value", 'Replace the whole contents of a text element by id.',
         _el_params("text"), ("id", "target", "text"), label="⌨  Setting value…",
         voice=lambda a: f"Setting value: {a.get('text','')[:40]}", detail=_id_and_text,
         destructive=True, animates=True, element_action="set_value", modes=_ELEMENT_ONLY),
    Tool("select_option", 'Select an option in a combobox/list by id; text is the option to pick.',
         _el_params("text"), ("id", "target", "text"), label="☰  Selecting…",
         voice=lambda a: f"Selecting {a.get('text','')[:40]}", detail=_id_and_text,
         destructive=True, animates=True, burst=True, element_action="select",
         modes=_ELEMENT_ONLY),
    Tool("find_elements",
         'Search ALL elements of the current window (including list items not shown) by text. '
         'Returns up to 10 rows.',
         {"text": {"type": "string"}}, ("text",), label="🔍  Finding elements…",
         detail=_quoted_text, changes_screen=False, counts_as_step=False,
         modes=_ELEMENT_ONLY),
    Tool("refresh_elements", 'Take a fresh element list now.', {},
         label="🗂  Reading elements…", changes_screen=False, counts_as_step=False,
         modes=_ELEMENT_ONLY),
]

REGISTRY: dict = {t.name: t for t in _TOOLS}


def get(name: str) -> Optional[Tool]:
    return REGISTRY.get(name)


def schemas(mode: str) -> list:
    """OpenAI tool schemas for a mode. Element mode lists element-only tools first."""
    chosen = [t for t in _TOOLS if mode in t.modes]
    if mode == ELEMENT:
        chosen.sort(key=lambda t: LEGACY in t.modes)     # stable: element-only first
    return [{"type": "function",
             "function": {"name": t.name, "description": t.description,
                          "parameters": {"type": "object", "properties": t.params,
                                         "required": list(t.required)}}}
            for t in chosen]


def element_only_schemas() -> list:
    return [s for s in schemas(ELEMENT) if REGISTRY[s["function"]["name"]].modes == _ELEMENT_ONLY]


# ---- lookups used by call sites (unknown tool names behave like a normal action) ----

def label(name: str) -> str:
    t = REGISTRY.get(name)
    return t.label if t else name


def describe(name: str, args: dict) -> str:
    t = REGISTRY.get(name)
    return t.detail(args) if t and t.detail else ""


def changes_screen(name: str) -> bool:
    t = REGISTRY.get(name)
    return t.changes_screen if t else True


def counts_as_step(name: str) -> bool:
    t = REGISTRY.get(name)
    return t.counts_as_step if t else True


def destructive_names() -> set:
    return {t.name for t in _TOOLS if t.destructive}


def neutral_names() -> tuple:
    return tuple(t.name for t in _TOOLS if not t.changes_screen)


def element_actions() -> dict:
    return {t.name: t.element_action for t in _TOOLS if t.element_action}


def element_lookups() -> tuple:
    return tuple(t.name for t in _TOOLS if t.modes == _ELEMENT_ONLY and not t.element_action)


def voice_templates() -> dict:
    return {t.name: t.voice for t in _TOOLS if t.voice}


def labels() -> dict:
    return {t.name: t.label for t in _TOOLS}


def coord_keys() -> tuple:
    keys: list = []
    for t in _TOOLS:
        keys += [k for k in t.coords if k not in keys]
    return tuple(keys)
