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
from executor import guards
from wisp_platform import plat


# Tools that send input to the foreground window (Windows blocks that for administrator windows).
_SENDS_INPUT = frozenset(set(ELEMENT_ACTIONS) | {"click", "double_click", "right_click", "type_text",
                                                 "press_keys", "scroll", "hover", "drag"})


def _elevation_error() -> Optional[dict]:
    """An error result when the foreground app runs as administrator and Wisp does not: Windows
    (UIPI) then silently drops our clicks and keys, so say so instead of letting the model retry."""
    try:
        fg = plat.foreground_app()
        if fg is None or not plat.is_elevated(fg.handle) or plat.self_elevated():
            return None
        app = fg.process_name or "this app"
    except Exception:      # noqa: BLE001 - a failed probe must never block an action
        return None
    return {"ok": False, "elevated": True,
            "error": f"{app} runs as administrator; Wisp can't control it unless started as admin. "
                     "Tell the user via done() and stop."}


def dispatch(name: str, args: dict, observer: Optional[Observer], last_screenshot_b64: str) -> dict:
    if name in _SENDS_INPUT:
        blocked = _elevation_error()
        if blocked:
            return blocked
    if name == "ask_user":      # AgentRunner shows the real dialog; with no UI there is nobody to ask
        return {"answer": None, "note": "no user available"}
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
    if tool and tool.coords and name != "scroll":      # scroll falls back to id / window centre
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
        return _opened(plat.open_app(app))
    if name == "open_url":
        url, err = guards.build_url(args)
        if err:
            return {"ok": False, "error": err}
        return _opened(plat.open_url(url, timeout=config.OPEN_URL_WAIT_SEC))
    if name == "scroll":
        return _scroll(args, observer)
    if name == "hover":
        return t_actions.hover(args["x"], args["y"])
    if name == "drag":
        return t_actions.drag(args["x1"], args["y1"], args["x2"], args["y2"])
    if name == "done":
        return {"ok": True}
    if name in ELEMENT_ACTIONS or name in ("find_elements", "refresh_elements"):
        return dispatch_element(name, args, observer)
    return {"ok": False, "error": f"Unknown tool: {name}"}


def _scroll(args: dict, observer: Optional[Observer]) -> dict:
    """Scroll at the element `id`, at x/y, or (neither given) at the middle of the active window."""
    direction = "up" if str(args.get("direction", "down")).lower() == "up" else "down"
    amount = args.get("amount", 3)
    eid = str(args.get("id") or "").strip()
    if eid and "x" not in args:
        el = observer.element(eid) if observer is not None else None
        if el is None:
            return {"ok": False, "error": f"unknown element {eid!r} — "
                    "use the ids from the latest element list"}
        if config.A11Y_HEADLESS_SCROLL:
            res = observer.scroll(eid, direction, amount)
            if res.get("ok"):
                return res
        x, y = el.center()
        return t_actions.scroll(x, y, direction, amount)
    if "x" in args and "y" in args:
        return t_actions.scroll(args["x"], args["y"], direction, amount)
    pt = _window_center()
    if pt is None:
        return {"ok": False, "error": "no active window to scroll — give x and y (or an id)"}
    return t_actions.scroll(pt[0], pt[1], direction, amount)


def _window_center() -> Optional[tuple]:
    try:
        fg = plat.foreground_app()
        rect = plat.window_rect(fg.handle) if fg is not None else None
    except Exception:      # noqa: BLE001
        return None
    if not rect:
        return None
    return (rect[0] + rect[2]) // 2, (rect[1] + rect[3]) // 2


def _opened(result: dict) -> dict:
    """After open_app/open_url: an app we cannot control (administrator) is an error, not a success."""
    return (_elevation_error() or result) if isinstance(result, dict) and result.get("ok") else result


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
