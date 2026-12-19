# ai/loop.py — the agentic tool-use loop (run_agent).
# Used by: executor/runner.py.
# Rule: never imports ui/ or executor/; it reaches them only through callbacks.

import json
from typing import Optional

import config
from context.detector import ContextInfo
from core.capture import coord_space
from ai import tools as registry
from ai import llm
from ai.prompts import SYSTEM_PROMPT, SYSTEM_PROMPT_ELEMENTS
from ai.history import (_LIST_MARK, _COMPRESS_AFTER, _image_parts, _expire_element_lists,
                        _compress_history, _prune_old_screenshots)
from ai.coords import _normalize_coords, _args_to_screen, _result_to_image, out_of_image_refusal


_KEYBOARD_ONLY = frozenset({"press_keys", "type_text"})   # may reuse a slow, unchanged list
_OPENS_APP = frozenset({"open_app", "open_url"})          # result["app"] becomes the snapshot hint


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
    client = llm._get_client()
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

    app_hint = getattr(context, "process_name", None)   # follows open_app to the new app
    if element_mode:
        obs = observer.observe(app_hint, b64_img)
        first = [{"type": "text",
                  "text": user_text + "\n" + _LIST_MARK + "\n" + obs["text"]}]
        first += _image_parts(obs)
        messages = [
            {"role": "system", "content": SYSTEM_PROMPT_ELEMENTS},
            {"role": "user", "content": first},
        ]
        tools = llm.ELEMENT_MODE_TOOLS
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

        try:
            if element_mode:
                response = llm._call_with_retry(client, messages, on_status, tools=tools)
            else:
                response = llm._call_with_retry(client, messages, on_status)
        except RuntimeError as e:       # no configured model is available
            on_status("No AI model available")
            if on_error:
                on_error(str(e))
            return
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
        opened_app     = False

        for tc in msg.tool_calls:
            if is_cancelled():
                return

            name = tc.function.name
            try:
                args = json.loads(tc.function.arguments)
            except Exception:
                args = {}

            args = _normalize_coords(args, img_w, img_h)
            refusal = out_of_image_refusal(name, args, img_w, img_h)
            args = _args_to_screen(args)

            on_status(f"{name}({_args_summary(args)})")
            if refusal:
                result = {"ok": False, "error": refusal}
            else:
                result = on_tool_call(name, args)
            result = _result_to_image(name, result)

            if name == "screenshot" and result.get("ok") and result.get("b64"):
                new_screenshot = result.pop("b64")

            tool_results.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result),
            })

            if name in _OPENS_APP and result.get("ok") and result.get("app"):
                opened_app = True
                app_hint = result["app"]

            if registry.counts_as_step(name):
                action_log.append(f"{name}({_args_summary(args)}) → ok={result.get('ok')}")

            if name == "done":
                messages.extend(tool_results)
                return

        messages.extend(tool_results)

        if element_mode:
            names = [tc.function.name for tc in msg.tool_calls]
            if any(registry.changes_screen(n) for n in names) or "refresh_elements" in names:
                changing = [n for n in names if registry.changes_screen(n)]
                settle = bool(changing) and not opened_app
                keyboard_only = bool(changing) and all(n in _KEYBOARD_ONLY for n in changing)
                obs = observer.observe(app_hint, settle=settle, is_cancelled=is_cancelled,
                                       keyboard_only=keyboard_only, opened_app=opened_app,
                                       force="refresh_elements" in names,
                                       acted=bool(changing))
                _expire_element_lists(messages)
                body = "Elements now:\n" + obs["text"]
                if obs.get("nudge"):
                    body += "\n\n" + obs["nudge"]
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
            registry.changes_screen(tc.function.name)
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


def _args_summary(args: dict) -> str:
    parts = []
    for k, v in args.items():
        if k == "reason":
            continue
        if isinstance(v, str) and len(v) > 30:
            v = v[:27] + "…"
        parts.append(f"{k}={v!r}" if isinstance(v, str) else f"{k}={v}")
    return ", ".join(parts)
