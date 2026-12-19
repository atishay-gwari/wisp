# tools/uia.py — Windows UI Automation lookup (cached fast path, pywinauto fallback) and grounding checks.
# Used by: a11y/provider.py, executor/dispatch.py, bench/.
# Rule: Windows-only (win32/pywinauto); it is one of the few modules allowed to import them.

import base64
import io
import logging
import re
import time
import win32gui

log = logging.getLogger("assistant-cursor")

_OVERLAY_TITLE = "assistant-cursor-overlay"

_WANTED = {"Button", "MenuItem", "Edit", "TabItem", "ListItem",
           "TreeItem", "Hyperlink", "ComboBox", "CheckBox", "RadioButton"}

# Per-HWND handles only (never element lists or coordinates).
_cached_hwnd: int = 0
_cached_win       = None   # pywinauto wrapper (slow path)
_root_hwnd: int   = 0
_root_elem        = None   # IUIAutomationElement (fast path)
_fast_ctx         = None   # (iuia, cache_request, type_ids, type_names)


class _Rows(list):
    """Collected rows; `.partial` is True when a slow-path cap stopped the walk."""
    partial = False


# -----------------------------------------------------------------------
# Window selection / per-HWND handle caches
# -----------------------------------------------------------------------

def _focused_hwnd() -> int:
    hwnd  = win32gui.GetForegroundWindow()
    title = win32gui.GetWindowText(hwnd)

    if not title or title == _OVERLAY_TITLE:
        result = []
        def _enum(h, _):
            t = win32gui.GetWindowText(h)
            if t and t != _OVERLAY_TITLE and win32gui.IsWindowVisible(h):
                result.append(h)
        win32gui.EnumWindows(_enum, None)
        hwnd = result[0] if result else hwnd
    return hwnd


def _wrap(hwnd):
    """Wrap a window handle as a UIA element. (Desktop has no from_handle.)"""
    from pywinauto.controls.uiawrapper import UIAWrapper
    from pywinauto.uia_element_info import UIAElementInfo
    return UIAWrapper(UIAElementInfo(hwnd))


def _focused_window(hwnd: int | None = None):
    global _cached_hwnd, _cached_win
    if hwnd is None:
        hwnd = _focused_hwnd()
    if hwnd == _cached_hwnd and _cached_win is not None:
        return _cached_win
    try:
        win = _wrap(hwnd)
    except Exception:
        _cached_hwnd, _cached_win = 0, None
        win = _wrap(hwnd)   # one retry; a second failure propagates
    _cached_hwnd, _cached_win = hwnd, win
    return _cached_win


def _get_fast_ctx():
    global _fast_ctx
    if _fast_ctx is None:
        from pywinauto.uia_defines import IUIA
        u   = IUIA()
        UIA = u.UIA_dll
        req = u.iuia.CreateCacheRequest()
        for pid in (UIA.UIA_NamePropertyId, UIA.UIA_ControlTypePropertyId,
                    UIA.UIA_BoundingRectanglePropertyId, UIA.UIA_ValueValuePropertyId,
                    UIA.UIA_IsOffscreenPropertyId):
            req.AddProperty(pid)
        _fast_ctx = (u.iuia, req, dict(u.known_control_types), dict(u.known_control_type_ids))
    return _fast_ctx


def _get_root(hwnd: int):
    global _root_hwnd, _root_elem
    if hwnd == _root_hwnd and _root_elem is not None:
        return _root_elem
    iuia = _get_fast_ctx()[0]
    _root_elem = iuia.ElementFromHandle(hwnd)
    _root_hwnd = hwnd
    return _root_elem


# -----------------------------------------------------------------------
# Collection
# -----------------------------------------------------------------------

def _collect_fast(hwnd: int, want_types) -> _Rows:
    from pywinauto.uia_defines import IUIA
    UIA = IUIA().UIA_dll
    iuia, req, type_ids, type_names = _get_fast_ctx()
    root = _get_root(hwnd)

    if want_types is None:
        cond = iuia.CreateTrueCondition()
    else:
        conds = [iuia.CreatePropertyCondition(UIA.UIA_ControlTypePropertyId, type_ids[t])
                 for t in want_types if t in type_ids]
        if not conds:
            return _Rows()
        cond = conds[0]
        for c in conds[1:]:
            cond = iuia.CreateOrCondition(cond, c)

    arr  = root.FindAllBuildCache(UIA.TreeScope_Descendants, cond, req)
    rows = _Rows()
    for i in range(arr.Length):
        el = arr.GetElement(i)
        try:
            r = el.CachedBoundingRectangle
            try:
                value = el.GetCachedPropertyValue(UIA.UIA_ValueValuePropertyId)
            except Exception:
                value = ""
            rows.append({
                "name": el.CachedName or "",
                "type": type_names.get(el.CachedControlType, str(el.CachedControlType)),
                "left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
                "value": value if isinstance(value, str) else "",
                "offscreen": bool(el.CachedIsOffscreen),
            })
        except Exception:
            continue
    return rows


def _iter_slow(hwnd: int):
    """Lazily yield pywinauto element-infos under the window."""
    return _focused_window(hwnd).element_info.iter_descendants()


def _collect_slow(hwnd: int, want_types) -> _Rows:
    import config
    budget = getattr(config, "UIA_TIME_BUDGET_SEC", 2.0)
    cap    = getattr(config, "UIA_MAX_NODES", 3000)
    start  = time.perf_counter()
    rows   = _Rows()
    seen   = 0
    for info in _iter_slow(hwnd):
        if seen >= cap or time.perf_counter() - start > budget:
            rows.partial = True
            log.warning("UIA slow walk capped after %d nodes", seen)
            break
        seen += 1
        try:
            ctype = str(info.control_type)
            if want_types is not None and ctype not in want_types:
                continue
            name = info.name or ""
            r    = info.rectangle
            value = ""
            if not name and ctype in ("Edit", "ComboBox"):
                value = _slow_value(info)
            rows.append({"name": name, "type": ctype,
                         "left": r.left, "top": r.top, "right": r.right, "bottom": r.bottom,
                         "value": value, "offscreen": False})
        except Exception:
            continue
    return rows


def _slow_value(info) -> str:
    try:
        from pywinauto.controls.uiawrapper import UIAWrapper
        return UIAWrapper(info).get_value() or ""
    except Exception:
        return ""


def _collect(hwnd: int, want_types) -> list:
    """Rows {name,type,left,top,right,bottom,value} in tree order. want_types=None → all."""
    global _root_hwnd, _root_elem
    try:
        return _collect_fast(hwnd, want_types)
    except Exception as e:
        log.info("UIA fast path failed (%s); re-resolving root and retrying once", e)
    _root_hwnd, _root_elem = 0, None   # root may be stale (window recreated)
    try:
        return _collect_fast(hwnd, want_types)
    except Exception as e:
        log.warning("UIA fast path failed twice (%s); falling back to descendants walk", e)
        return _collect_slow(hwnd, want_types)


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
    try:
        import config
        rows       = _collect(_focused_hwnd(), None)
        partial    = bool(getattr(rows, "partial", False))
        pattern    = re.compile(re.escape(text), re.IGNORECASE)
        candidates = []   # (name, cx, cy, ctrl_type) for fuzzy fallback

        for row in rows:
            name = row["name"]
            if not name or row.get("offscreen"):
                continue
            if row["right"] - row["left"] <= 0 or row["bottom"] - row["top"] <= 0:
                continue
            cx = (row["left"] + row["right"])  // 2
            cy = (row["top"]  + row["bottom"]) // 2
            ctrl_type = row["type"]

            if not pattern.search(name):
                candidates.append((name, cx, cy, ctrl_type))
                continue

            if config.GROUNDING_VERIFY and screenshot_b64:
                if not _verify_at(cx, cy, text, screenshot_b64):
                    continue   # position looks wrong — keep searching

            res = {"found": True, "x": cx, "y": cy, "name": name, "type": ctrl_type}
            if partial:
                res["partial"] = True
            return res

        # Fuzzy fallback — best close-but-not-exact name match
        fuzzy = _best_fuzzy_match(text, candidates)
        if fuzzy:
            name, cx, cy, ctrl_type = fuzzy
            res = {
                "found": True, "fuzzy": True,
                "x": cx, "y": cy,
                "name": name, "type": ctrl_type,
                "note": f"No exact match for '{text}'; closest is '{name}'",
            }
            if partial:
                res["partial"] = True
            return res

        res = {"found": False, "message": f"No element matching '{text}' found"}
        if partial:
            res["partial"] = True
        return res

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
    try:
        rows     = _collect(_focused_hwnd(), _WANTED)
        controls = []
        pattern  = re.compile(re.escape(filter_text), re.IGNORECASE) if filter_text else None

        for row in rows:
            ctrl_type = row["type"]
            if ctrl_type not in _WANTED or row.get("offscreen"):
                continue
            name = row["name"]
            if not name:
                # Unlabelled text fields stay targetable via a synthesized name.
                if ctrl_type in ("Edit", "ComboBox"):
                    val  = row.get("value") or ""
                    name = f"(text field: {val})" if val else "(text field)"
                else:
                    continue
            if pattern and not pattern.search(name):
                continue
            if row["right"] - row["left"] <= 0 or row["bottom"] - row["top"] <= 0:
                continue
            controls.append({
                "name": name, "type": ctrl_type,
                "x": (row["left"] + row["right"])  // 2,
                "y": (row["top"]  + row["bottom"]) // 2,
            })

        res = {"ok": True, "controls": controls[:80]}
        if getattr(rows, "partial", False):
            res["partial"] = True
        return res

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
