# tools/uia.py — Windows UI Automation via pywinauto
#                + optional grounding verification

import base64
import io
import re
import win32gui

# Cache: hwnd → pywinauto wrapper.  Invalidated per-call so coords are fresh.
_cached_hwnd: int = 0
_cached_win       = None
_desktop          = None


def _wrap(hwnd):
    """Wrap a window handle as a UIA element. (Desktop has no from_handle.)"""
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_element_info import UIAElementInfo
    return UIAWrapper(UIAElementInfo(hwnd))


def _focused_window():
    global _cached_hwnd, _cached_win

    hwnd  = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(hwnd)

    if not title or title == "assistant-cursor-overlay":
        result = []
        def _enum(h, _):
            t = win32gui.GetWindowText(h)
            if t and t != "assistant-cursor-overlay" and win32gui.IsWindowVisible(h):
                result.append(h)
        win32gui.EnumWindows(_enum, None)
        hwnd = result[0] if result else hwnd

    if hwnd == _cached_hwnd and _cached_win is not None:
        return _cached_win

    _cached_hwnd = hwnd
    _cached_win  = _wrap(hwnd)
    return _cached_win


def _invalidate_cache():
    global _cached_hwnd, _cached_win
    _cached_hwnd = 0
    _cached_win  = None


# -----------------------------------------------------------------------
# Public API
# -----------------------------------------------------------------------

def find_element(text: str, screenshot_b64: str = "") -> dict:
    """
    Find a UI element by text/label.  Returns exact pixel coords.
    Falls back to fuzzy matching (difflib) when no substring match exists.
    If config.GROUNDING_VERIFY is True and a screenshot is provided,
    the returned coords are visually verified before being returned.
    """
    _invalidate_cache()
    try:
        import config
        win     = _focused_window()
        pattern = re.compile(re.escape(text), re.IGNORECASE)
        candidates = []   # (name, cx, cy, ctrl_type) for fuzzy fallback

        for elem in win.descendants():
            try:
                name = elem.window_text()
                if not name:
                    continue
                rect = elem.rectangle()
                if rect.width() == 0 or rect.height() == 0:
                    continue

                cx = (rect.left + rect.right)  // 2
                cy = (rect.top  + rect.bottom) // 2
                ctrl_type = str(elem.element_info.control_type)

                if not pattern.search(name):
                    candidates.append((name, cx, cy, ctrl_type))
                    continue

                if config.GROUNDING_VERIFY and screenshot_b64:
                    if not _verify_at(cx, cy, text, screenshot_b64):
                        continue   # position looks wrong — keep searching

                return {
                    "found": True,
                    "x": cx, "y": cy,
                    "name": name,
                    "type": ctrl_type,
                }
            except Exception:
                continue

        # Fuzzy fallback — best close-but-not-exact name match
        fuzzy = _best_fuzzy_match(text, candidates)
        if fuzzy:
            name, cx, cy, ctrl_type = fuzzy
            return {
                "found": True, "fuzzy": True,
                "x": cx, "y": cy,
                "name": name, "type": ctrl_type,
                "note": f"No exact match for '{text}'; closest is '{name}'",
            }

        return {"found": False, "message": f"No element matching '{text}' found"}

    except Exception as e:
        return {"found": False, "error": str(e)}


def _best_fuzzy_match(text: str, candidates: list, threshold: float = 0.75):
    """Return the candidate whose name is most similar to `text`, or None."""
    from difflib import SequenceMatcher
    best, best_ratio = None, threshold
    needle = text.lower()
    for cand in candidates:
        ratio = SequenceMatcher(None, needle, cand[0].lower()).ratio()
        if ratio > best_ratio:
            best, best_ratio = cand, ratio
    return best


def get_ui_controls(filter_text: str = "") -> dict:
    """
    Return interactive controls in the focused window.
    Optional filter_text narrows results.  Max 80 entries.
    """
    _invalidate_cache()
    WANTED = {"Button", "MenuItem", "Edit", "TabItem", "ListItem",
              "TreeItem", "Hyperlink", "ComboBox", "CheckBox", "RadioButton"}
    try:
        win      = _focused_window()
        controls = []
        pattern  = re.compile(re.escape(filter_text), re.IGNORECASE) if filter_text else None

        for elem in win.descendants():
            try:
                ctrl_type = str(elem.element_info.control_type)
                if ctrl_type not in WANTED:
                    continue
                name = elem.window_text()
                if not name:
                    # Text fields (search boxes, inputs) often have no label —
                    # keep them as targets with a synthesized name so the agent
                    # can click them accurately instead of guessing.
                    if ctrl_type in ("Edit", "ComboBox"):
                        try:
                            val = elem.get_value()
                        except Exception:
                            val = ""
                        name = f"(text field: {val})" if val else "(text field)"
                    else:
                        continue
                if pattern and not pattern.search(name):
                    continue
                rect = elem.rectangle()
                if rect.width() == 0 or rect.height() == 0:
                    continue
                controls.append({
                    "name": name, "type": ctrl_type,
                    "x": (rect.left + rect.right)  // 2,
                    "y": (rect.top  + rect.bottom) // 2,
                })
            except Exception:
                continue

        return {"ok": True, "controls": controls[:80]}

    except Exception as e:
        return {"ok": False, "error": str(e), "controls": []}


# -----------------------------------------------------------------------
# Grounding verification (internal)
# -----------------------------------------------------------------------

def _verify_at(x: int, y: int, label: str, screenshot_b64: str) -> bool:
    """
    Crop a 120×120 thumbnail around (x, y) from the provided JPEG/PNG
    screenshot and ask the vision model if it looks like `label`.
    Returns True if confident YES, or True on any error (fail-open).
    """
    try:
        from PIL import Image
        import config
        from openai import OpenAI
        from core.capture import coord_space

        # (x, y) are absolute screen pixels; the screenshot is downscaled
        # image-space — convert before cropping.
        ix, iy = coord_space.to_image(x, y)

        img_data = base64.b64decode(screenshot_b64)
        img      = Image.open(io.BytesIO(img_data))
        iw, ih   = img.size
        half     = 60
        crop     = img.crop((
            max(0, ix - half), max(0, iy - half),
            min(iw, ix + half), min(ih, iy + half),
        ))

        buf = io.BytesIO()
        crop.save(buf, format="JPEG", quality=80)
        crop_b64 = base64.b64encode(buf.getvalue()).decode()

        client = OpenAI(
            api_key=config.OPENROUTER_API_KEY,
            base_url="https://openrouter.ai/api/v1",
            timeout=10.0,
        )
        resp = client.chat.completions.create(
            model="google/gemini-2.5-flash-lite",
            messages=[{
                "role": "user",
                "content": [
                    {"type": "image_url",
                     "image_url": {"url": f"data:image/jpeg;base64,{crop_b64}"}},
                    {"type": "text",
                     "text": (f"Does this screenshot crop show a UI element "
                              f"labelled or related to '{label}'? "
                              f"Answer YES or NO only.")},
                ],
            }],
            max_tokens=5,
        )
        answer = resp.choices[0].message.content.strip().upper()
        return answer.startswith("Y")

    except Exception:
        return True   # fail open — don't block the agent on verify errors
