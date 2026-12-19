# executor/dispatch.py — routes a tool name to the function in tools/ or the Observer that runs it.
# Used by: executor/runner.py.

from typing import Optional

import config
from executor.observer import Observer, ELEMENT_ACTIONS
import tools.screen      as t_screen
try:
    import tools.uia     as t_uia
except ImportError:      # pywin32/pywinauto absent (non-Windows)
    import types
    _no_uia = lambda *a, **k: {"ok": False, "error": "UIA is unavailable on this platform"}
    t_uia = types.SimpleNamespace(find_element=_no_uia, get_ui_controls=_no_uia)
import tools.actions     as t_actions
from ai import tools as registry
from wisp_platform import plat


def dispatch(name: str, args: dict, observer: Optional[Observer], last_screenshot_b64: str) -> dict:
    if name == "screenshot":
        return t_screen.screenshot()
    if name == "find_element":
        # Pass latest screenshot so grounding verification can crop it
        return t_uia.find_element(
            args.get("text", ""),
            screenshot_b64=last_screenshot_b64 if config.GROUNDING_VERIFY else "",
        )
    if name == "get_ui_controls":
        return t_uia.get_ui_controls(filter_text=args.get("filter", ""))
    tool = registry.get(name)
    if tool and tool.coords:
        missing = _missing(args, *tool.coords)
        if missing:
            return missing
    if name == "click":
        return t_actions.click(args["x"], args["y"])
    if name == "double_click":
        return t_actions.double_click(args["x"], args["y"])
    if name == "right_click":
        return t_actions.right_click(args["x"], args["y"])
    if name == "type_text":
        return t_actions.type_text(args.get("text", ""))
    if name == "press_keys":
        return t_actions.press_keys(args.get("keys", ""))
    if name == "open_app":
        app = str(args.get("name", "")).strip()
        if not app:
            return {"ok": False, "error": "open_app needs a name"}
        return plat.open_app(app)
    if name == "scroll":
        return t_actions.scroll(
            args["x"], args["y"],
            args.get("direction", "down"),
            args.get("amount", 3),
        )
    if name == "hover":
        return t_actions.hover(args["x"], args["y"])
    if name == "drag":
        return t_actions.drag(args["x1"], args["y1"], args["x2"], args["y2"])
    if name == "done":
        return {"ok": True}
    if name in ELEMENT_ACTIONS or name in ("find_elements", "refresh_elements"):
        return dispatch_element(name, args, observer)
    return {"ok": False, "error": f"Unknown tool: {name}"}


def dispatch_element(name: str, args: dict, observer: Optional[Observer]) -> dict:
    if observer is None:
        return {"ok": False, "error": "element tools are unavailable — use screenshot()"}
    if name == "refresh_elements":
        return {"ok": True, "note": "a fresh element list follows"}
    if name == "find_elements":
        rows = observer.find(args.get("text", ""))
        return {"ok": True, "matches": rows} if rows else {"ok": True, "matches": [],
                "note": "no match — try other wording or screenshot()"}
    if name in ("type_into", "set_value", "select_option") and "text" not in args:
        return {"ok": False, "error": f"{name} needs text"}
    return observer.perform(args.get("id", ""), ELEMENT_ACTIONS[name], args.get("text"))


def _missing(args: dict, *keys: str) -> Optional[dict]:
    absent = [k for k in keys if k not in args]
    if absent:
        return {"ok": False, "error": f"missing required argument(s): {', '.join(absent)}"}
    return None
