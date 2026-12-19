# ai/history.py — message-history upkeep: compression, screenshot pruning, element-list expiry.
# Used by: ai/loop.py.

from typing import Optional


_LIST_MARK = "On-screen elements (act on them by id):"
_LIST_PLACEHOLDER = "[older element list removed — use the latest list]"

# Compress history after this many steps to prevent context bloat
_COMPRESS_AFTER = 8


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

