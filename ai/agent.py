# ai/agent.py — agentic loop with tool-use, session memory, fallback models

import json
import time
from typing import Optional

import config
from openai import OpenAI, APIError, APITimeoutError, RateLimitError
from context.detector import ContextInfo
from core.capture import coord_space

_client: Optional[OpenAI] = None

_COORD_KEYS = ("x", "y", "x1", "y1", "x2", "y2")

def _get_client() -> OpenAI:
    global _client
    if _client is None:
        _client = OpenAI(
            api_key=config.OPENROUTER_API_KEY,
            base_url="https://openrouter.ai/api/v1",
            timeout=60.0,
        )
    return _client


SYSTEM_PROMPT = """\
You are an AI agent controlling a Windows desktop to help the user complete UI tasks.
You can SEE the screen (a screenshot is provided) and you ACT by calling tools.

CRITICAL — you act by calling tools, not by writing text:
- Every response MUST contain at least one tool call. Never reply with only a
  plan or explanation — if you describe an action, also call the tool to do it.
- Only the done() tool ends the task. Do NOT call done() until the task is
  actually performed and confirmed. Announcing an intention is not completing it.

WORK FROM THE SCREENSHOT FIRST — this is the fast path:
You are a vision model. You can usually see exactly where to click in the
screenshot already provided. So your DEFAULT is: look at the screenshot, read
the pixel location of the target, and click it directly. You do NOT need to call
get_ui_controls() or find_element() before a click you can already see. Those
tools cost an extra round-trip each — reserve them for when the screenshot isn't
enough.

Use the helper tools ONLY when:
- get_ui_controls() / find_element(text) — the target is ambiguous, tiny,
  unlabeled, off-screen, or a direct click just failed. find_element returns
  exact pixel coordinates for a labeled element.
- screenshot() — you need to re-check the screen because the result of your last
  action is uncertain, OR before done() to confirm the task really succeeded.
  (Wisp does not auto-send a new screenshot after every action, so call this
  yourself when you genuinely need fresh eyes.)

BATCH ACTIONS when you are confident — issue several tool calls in ONE response
instead of one per turn. E.g. to fill a search box: click the field, type_text
the query, press_keys("enter") — all in a single response. This is much faster.
Keep batches short (2-3 actions); if a step might change the screen in a way the
next step depends on, stop and look first.

PREFER CLICKING over shortcuts — Wisp shows the user a glowing cursor that moves
to whatever you act on, so clicking a visible element lets the user follow along.
Use press_keys for typing into a focused field, for Enter/Tab/Esc, or when there
is genuinely no clickable target.

COORDINATE RULES — critical:
- All x, y, x1, y1, x2, y2 values MUST be integers in PIXELS, not fractions.
- Valid range: x in [0, screen_width], y in [0, screen_height].
- Never output 0.4 or 0.75 — those are fractions and will click pixel (0,0).
- Read coordinates off the screenshot, or use values returned by find_element /
  get_ui_controls.

EXAMPLE — open the VS Code Extensions panel (you can see the icon):
  click(x=22, y=286, reason="Extensions icon in the activity bar")
  → (only if that did nothing) find_element("Extensions") → click the result
  → done("Extensions panel is open")

EXAMPLE — search in a box (batched, one response):
  click(x=640, y=80, reason="search field")
  type_text(text="weather")
  press_keys(keys="enter")
  → then, if unsure it worked, screenshot() to confirm → done(...)

EXAMPLE — a Save button you can see:
  click(x=856, y=423, reason="Save button in toolbar")
  → done("File saved")

Be efficient: act directly from what you can see, batch confident steps, and
only spend extra round-trips (helper tools, screenshots) when you truly need them.
"""


SYSTEM_PROMPT_ELEMENTS = """\
You are an AI agent controlling a desktop to help the user complete UI tasks.
You are given a list of the on-screen elements, one per line, like:  e12 switch "Night light" [off]
Act on elements BY ID with the element tools (click_element, toggle_element, type_into, set_value, ...).
Every response MUST contain at least one tool call; never reply with only a plan or explanation.
ALWAYS use ids from the LATEST element list only — ids change after every action.
Bracketed states show the current state: check them BEFORE toggling and to verify success.
If the target isn't listed, call find_elements(text) — it also searches list items that aren't shown.
If it is still missing, or the list looks wrong or empty, call screenshot() and use the pixel tools
(click/type_text/press_keys with image-pixel coordinates).
Batch confident steps (2-3 per response) when a step doesn't depend on the screen changing.
Call done(summary) only after the latest element list (or a screenshot) confirms the task is complete.

EXAMPLE — turn on Night light (list shows: e12 switch "Night light" [off]):
  toggle_element(id="e12", reason="Night light switch")
  → next list shows e12 switch "Night light" [on] → done("Night light is on")

EXAMPLE — type into Notepad (list shows: e2 textfield "Text editor"):
  type_into(id="e2", text="hello world")
  → next list shows the text in e2's value → done("Typed the line")
"""

# Compress history after this many steps to prevent context bloat
_COMPRESS_AFTER = 8

# -----------------------------------------------------------------------
# Tool schema
# -----------------------------------------------------------------------

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "screenshot",
            "description": "Capture the current screen to see what changed after an action.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_element",
            "description": (
                "Find a UI element by its visible text/label using Windows UI Automation. "
                "Returns exact PIXEL coordinates. Always prefer this over guessing."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "text": {"type": "string", "description": "Visible label of the element"},
                },
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_ui_controls",
            "description": (
                "List interactive controls (buttons, inputs, menus) in the focused window "
                "with their names and PIXEL positions."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "filter": {
                        "type": "string",
                        "description": "Only return controls whose name contains this text",
                    },
                },
                "required": [],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "click",
            "description": "Single-click at PIXEL coordinates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x":      {"type": "number", "description": "Pixel x"},
                    "y":      {"type": "number", "description": "Pixel y"},
                    "reason": {"type": "string"},
                },
                "required": ["x", "y", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "double_click",
            "description": "Double-click at PIXEL coordinates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number"}, "y": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["x", "y", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "right_click",
            "description": "Right-click at PIXEL coordinates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number"}, "y": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["x", "y", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_text",
            "description": "Type text into the currently focused input.",
            "parameters": {
                "type": "object",
                "properties": {"text": {"type": "string"}},
                "required": ["text"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "press_keys",
            "description": "Press a keyboard shortcut. E.g. 'ctrl+shift+x', 'enter', 'win+d'.",
            "parameters": {
                "type": "object",
                "properties": {"keys": {"type": "string"}},
                "required": ["keys"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "scroll",
            "description": "Scroll at PIXEL coordinates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x": {"type": "number"}, "y": {"type": "number"},
                    "direction": {"type": "string", "enum": ["up", "down"]},
                    "amount":    {"type": "integer"},
                },
                "required": ["x", "y", "direction"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "hover",
            "description": "Move the mouse to PIXEL coordinates without clicking.",
            "parameters": {
                "type": "object",
                "properties": {"x": {"type": "number"}, "y": {"type": "number"}},
                "required": ["x", "y"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "drag",
            "description": "Click-drag between PIXEL coordinates.",
            "parameters": {
                "type": "object",
                "properties": {
                    "x1": {"type": "number"}, "y1": {"type": "number"},
                    "x2": {"type": "number"}, "y2": {"type": "number"},
                    "reason": {"type": "string"},
                },
                "required": ["x1", "y1", "x2", "y2", "reason"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "done",
            "description": "Signal that the task is fully complete.",
            "parameters": {
                "type": "object",
                "properties": {"summary": {"type": "string"}},
                "required": ["summary"],
            },
        },
    },
]


# Tools for element mode (ids come from the on-screen element list).
ELEMENT_TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "click_element",
            "description": 'Click an element by id.',
            "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "Element id from the latest list, e.g. e12"}, "reason": {"type": "string"}}, "required": ["id", "reason"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "double_click_element",
            "description": 'Double-click an element by id.',
            "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "Element id from the latest list, e.g. e12"}, "reason": {"type": "string"}}, "required": ["id", "reason"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "right_click_element",
            "description": 'Right-click an element by id.',
            "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "Element id from the latest list, e.g. e12"}, "reason": {"type": "string"}}, "required": ["id", "reason"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "toggle_element",
            "description": 'Flip a switch or checkbox by id. Check its [state] first.',
            "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "Element id from the latest list, e.g. e12"}, "reason": {"type": "string"}}, "required": ["id", "reason"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "type_into",
            "description": 'Type text into a text element by id (appends at the caret).',
            "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "Element id from the latest list, e.g. e12"}, "text": {"type": "string"}}, "required": ["id", "text"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "set_value",
            "description": 'Replace the whole contents of a text element by id.',
            "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "Element id from the latest list, e.g. e12"}, "text": {"type": "string"}}, "required": ["id", "text"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "select_option",
            "description": 'Select an option in a combobox/list by id; text is the option to pick.',
            "parameters": {"type": "object", "properties": {"id": {"type": "string", "description": "Element id from the latest list, e.g. e12"}, "text": {"type": "string"}}, "required": ["id", "text"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_elements",
            "description": 'Search ALL elements of the current window (including list items not shown) by text. Returns up to 10 rows.',
            "parameters": {"type": "object", "properties": {"text": {"type": "string"}}, "required": ["text"]},
        },
    },
    {
        "type": "function",
        "function": {
            "name": "refresh_elements",
            "description": 'Take a fresh element list now.',
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    },
]

UI_NEUTRAL_TOOLS = ("find_elements", "screenshot", "refresh_elements", "find_element",
                    "get_ui_controls", "done")

_LIST_MARK = "On-screen elements (act on them by id):"
_LIST_PLACEHOLDER = "[older element list removed — use the latest list]"


# -----------------------------------------------------------------------
# Agent loop
# -----------------------------------------------------------------------

def run_agent(
    b64_img:    str,
    query:      str,
    context:    ContextInfo,
    screen_w:   int,
    screen_h:   int,
    on_tool_call,
    on_status,
    is_cancelled,
    memory_prefix: Optional[str] = None,
    max_steps:  int = 25,
    on_step=None,
    on_error=None,
    observer=None,
):
    client = _get_client()
    element_mode = observer is not None

    # The model works entirely in screenshot (image) coordinates; we convert
    # to absolute screen pixels at the tool boundary via coord_space.
    img_w = coord_space.img_w or screen_w
    img_h = coord_space.img_h or screen_h

    # Build initial user message — optional memory prefix prepended
    user_text = (
        f"App: {context.app_name}\n"
        f"Window: {context.window_title}\n"
        f"Resolution: {img_w}×{img_h} pixels"
        + ("" if element_mode else " (matches the screenshot)") + "\n"
    )
    if getattr(context, "selection_text", ""):
        user_text += f"Selected text: {context.selection_text}\n"
    if getattr(context, "browser_url", ""):
        user_text += f"Browser URL: {context.browser_url}\n"
    if memory_prefix:
        user_text += f"\n{memory_prefix}\n"
    user_text += f"\nTask: {query}"

    if element_mode:
        obs = observer.observe(getattr(context, "process_name", None), b64_img)
        first = [{"type": "text",
                  "text": user_text + "\n" + _LIST_MARK + "\n" + obs["text"]}]
        first += _image_parts(obs)
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT_ELEMENTS},
            {"role": "user", "content": first},
        ]
        tools = ELEMENT_TOOLS + [t for t in TOOLS if t["function"]["name"] != "get_ui_controls"]
    else:
        tools = None
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT},
            {
                "role": "user",
                "content": [
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/jpeg;base64,{b64_img}"}},
                    {"type": "text", "text": user_text},
                ],
            },
        ]

    action_log: list[str] = []
    no_tool_streak = 0   # consecutive text-only replies (no tool call)

    for step in range(max_steps):
        if is_cancelled():
            return

        if on_step:
            on_step(step + 1)
        on_status("Thinking…")

        if step > 0 and step % _COMPRESS_AFTER == 0 and action_log:
            _compress_history(messages, action_log, query)

        if element_mode:
            response = _call_with_retry(client, messages, on_status, tools=tools)
        else:
            response = _call_with_retry(client, messages, on_status)
        if response is None:
            on_status("API error — could not reach AI")
            return

        msg = response.choices[0].message
        messages.append(msg)

        if not msg.tool_calls:
            # The model narrated a plan instead of acting. Nudge it to use a
            # tool rather than treating chatter as task completion. Only the
            # explicit done() tool ends the task.
            no_tool_streak += 1
            if no_tool_streak >= 3:
                # The model kept narrating instead of acting — do NOT pretend
                # the task succeeded. Surface an honest stall and stop.
                on_status("Stalled — no action taken")
                if on_error:
                    on_error("Agent stalled — it described steps but never "
                             "performed an action. Try rephrasing the goal.")
                return
            on_status("Planning… (prompting for action)")
            messages.append({
                "role": "user",
                "content": (
                    "You replied with text but did not call a tool. Do NOT "
                    "describe what you will do — actually call the next tool "
                    "now (e.g. "
                    + ("click_element, type_into, press_keys" if element_mode
                       else "get_ui_controls, press_keys, click")
                    + "). Call "
                    "done() only when the task is fully complete and verified."
                ),
            })
            continue

        no_tool_streak = 0

        tool_results   = []
        new_screenshot = None

        for tc in msg.tool_calls:
            if is_cancelled():
                return

            name = tc.function.name
            try:
                args = json.loads(tc.function.arguments)
            except Exception:
                args = {}

            args = _normalize_coords(args, img_w, img_h)
            args = _args_to_screen(args)

            on_status(f"{name}({_args_summary(args)})")
            result = on_tool_call(name, args)
            result = _result_to_image(name, result)

            if name == "screenshot" and result.get("ok") and result.get("b64"):
                new_screenshot = result.pop("b64")

            tool_results.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result),
            })

            if name not in ("screenshot", "get_ui_controls", "find_element", "done",
                            "find_elements", "refresh_elements"):
                action_log.append(f"{name}({_args_summary(args)}) → ok={result.get('ok')}")

            if name == "done":
                messages.extend(tool_results)
                return

        messages.extend(tool_results)

        if element_mode:
            names = [tc.function.name for tc in msg.tool_calls]
            if any(n not in UI_NEUTRAL_TOOLS for n in names) or "refresh_elements" in names:
                obs = observer.observe(getattr(context, "process_name", None))
                _expire_element_lists(messages)
                body = "Elements now:\n" + obs["text"]
                parts = _image_parts(obs)
                messages.append({
                    "role": "user",
                    "content": [{"type": "text", "text": body}] + parts if parts else body,
                })

        # Auto-screenshot after screen-changing actions — opt-in. The model is a
        # vision model and can call screenshot() itself when it needs to verify;
        # auto-sending one every turn doubles the per-action image payload and is
        # the single biggest avoidable latency cost. Enable via config when you
        # want the agent to always re-check (at the cost of speed).
        if not element_mode and getattr(config, "AUTO_VERIFY_SCREENSHOT", False) and new_screenshot is None and any(
            tc.function.name not in ("get_ui_controls", "find_element", "done")
            for tc in msg.tool_calls
        ):
            from tools.screen import screenshot as _ss
            r = _ss()
            if r.get("ok"):
                new_screenshot = r.get("b64")

        if new_screenshot:
            _prune_old_screenshots(messages)
            messages.append({
                "role": "user",
                "content": [
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/jpeg;base64,{new_screenshot}"}},
                    {"type": "text", "text": "Current screen after your last action."},
                ],
            })

    on_status("Max steps reached")


# -----------------------------------------------------------------------
# Helpers
# -----------------------------------------------------------------------

def _image_parts(obs: dict) -> list:
    if not obs.get("image_b64"):
        return []
    parts = [{"type": "image_url",
              "image_url": {"url": f"data:image/jpeg;base64,{obs['image_b64']}"}}]
    size = obs.get("image_size")
    if size:
        parts.append({"type": "text",
                      "text": f"Screenshot: {size[0]}x{size[1]} px (image coordinates)"})
    return parts


def _element_text(m) -> Optional[str]:
    """The text of a user message that carries an element list, else None."""
    if not isinstance(m, dict) or m.get("role") != "user":
        return None
    c = m.get("content")
    if isinstance(c, str):
        return c if c.startswith("Elements now:") else None
    if isinstance(c, list):
        for p in c:
            t = p.get("text", "") if p.get("type") == "text" else ""
            if t.startswith("Elements now:") or _LIST_MARK in t:
                return t
    return None


def _expire_element_lists(messages: list):
    """Replace every earlier element list (and its image) with a placeholder."""
    for i, m in enumerate(messages):
        t = _element_text(m)
        if t is None:
            continue
        if _LIST_MARK in t:                       # first message: keep context + task
            t = t.split(_LIST_MARK)[0].rstrip() + "\n" + _LIST_PLACEHOLDER
        else:
            t = _LIST_PLACEHOLDER
        messages[i] = {**m, "content": [{"type": "text", "text": t}]}


def _normalize_coords(args: dict, iw: int, ih: int) -> dict:
    """
    Scale fractional coords to pixels — but only when EVERY coordinate in
    the call is < 1.0.  A lone small value like x=1 is a legitimate pixel
    near the screen edge, not a fraction.
    """
    coords = [args[k] for k in _COORD_KEYS if k in args
              and isinstance(args[k], (int, float))]
    if not coords or not all(0.0 <= v < 1.0 for v in coords):
        return args

    print(f"[agent] normalizing fractional coords: {args}", flush=True)
    dims = {"x": iw, "y": ih, "x1": iw, "y1": ih, "x2": iw, "y2": ih}
    out = dict(args)
    for key, dim in dims.items():
        if key in out and isinstance(out[key], (int, float)):
            out[key] = round(out[key] * dim)
    return out


def _args_to_screen(args: dict) -> dict:
    """Convert image-space coords from the model to absolute screen pixels."""
    if not any(k in args for k in _COORD_KEYS):
        return args
    out = dict(args)
    for xk, yk in (("x", "y"), ("x1", "y1"), ("x2", "y2")):
        if xk in out and yk in out:
            try:
                out[xk], out[yk] = coord_space.to_screen(float(out[xk]),
                                                          float(out[yk]))
            except (TypeError, ValueError):
                pass
    return out


def _result_to_image(name: str, result: dict) -> dict:
    """Convert screen-pixel coords in UIA results back to image space."""
    if not isinstance(result, dict):
        return result
    if name == "find_element" and "x" in result and "y" in result:
        out = dict(result)
        out["x"], out["y"] = coord_space.to_image(out["x"], out["y"])
        return out
    if name == "get_ui_controls" and result.get("controls"):
        out = dict(result)
        out["controls"] = [
            {**c, **dict(zip(("x", "y"), coord_space.to_image(c["x"], c["y"])))}
            for c in result["controls"]
        ]
        return out
    return result


def _compress_history(messages: list, action_log: list[str], query: str):
    """
    Replace all tool messages after the initial pair with a text summary.
    The most recent screenshot is preserved so the agent doesn't need an
    extra round-trip just to re-orient itself.
    """
    if len(messages) < 3:
        return

    last_screenshot = None
    for m in reversed(messages[2:]):
        if isinstance(m, dict) and isinstance(m.get("content"), list) \
           and any(c.get("type") == "image_url" for c in m["content"]):
            last_screenshot = m
            break
    last_list = next((m for m in reversed(messages[2:]) if _element_text(m) is not None), None)
    keep = [m for m in messages[2:] if m is last_screenshot or m is last_list]

    summary = (
        f"Task: {query}\n"
        f"Progress so far ({len(action_log)} actions):\n"
        + "\n".join(f"  • {a}" for a in action_log)
    )
    del messages[2:]
    messages.append({"role": "user", "content": summary})
    messages.extend(keep)


_MAX_BACKOFF = 30.0


def _call_with_retry(client, messages, on_status, tools=None):
    """
    Retry the primary model twice on transient errors before walking the
    fallback chain — a momentary rate limit shouldn't downgrade the model.
    """
    attempts = [config.AI_MODEL, config.AI_MODEL] + list(config.MODEL_FALLBACKS)
    delay = 2.0
    last = len(attempts) - 1

    for i, model in enumerate(attempts):
        try:
            return client.chat.completions.create(
                model=model,
                messages=messages,
                tools=TOOLS if tools is None else tools,
                tool_choice="auto",
                max_tokens=4096,
            )
        except RateLimitError:
            if i == last:
                return None
            on_status(f"Rate limited — retrying in {int(delay)}s…")
        except APITimeoutError:
            if i == last:
                return None
            on_status(f"Timeout — retrying ({i + 2}/{len(attempts)})…")
        except APIError:
            if i == last:
                return None
            nxt = attempts[i + 1]
            on_status("API error — retrying…" if nxt == model
                      else f"API error — switching to {nxt.split('/')[-1]}…")
        time.sleep(delay)
        delay = min(delay * 2, _MAX_BACKOFF)
    return None


def _prune_old_screenshots(messages: list, keep: int = 2):
    image_idx = [
        i for i, m in enumerate(messages)
        if isinstance(m, dict) and isinstance(m.get("content"), list)
        and any(c.get("type") == "image_url" for c in m["content"])
    ]
    for i in sorted(image_idx[:-keep], reverse=True):
        msg  = messages[i]
        text = [c for c in msg["content"] if c.get("type") == "text"]
        if text:
            messages[i] = {**msg, "content": text}
        else:
            messages.pop(i)


def _args_summary(args: dict) -> str:
    parts = []
    for k, v in args.items():
        if k == "reason":
            continue
        if isinstance(v, str) and len(v) > 30:
            v = v[:27] + "…"
        parts.append(f"{k}={v!r}" if isinstance(v, str) else f"{k}={v}")
    return ", ".join(parts)
