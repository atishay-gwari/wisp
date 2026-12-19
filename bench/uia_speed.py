"""Read-only UIA timing: old descendants() walk vs cached fast path.

    python -m bench.uia_speed [--title SUBSTRING]

Only reads UI Automation; sends no input and never changes focus.
"""
from __future__ import annotations

import argparse
import statistics
import time

import win32gui

import tools.uia as uia

_RUNS = 3


def _pick_hwnd(title: str | None) -> int:
    if not title:
        return uia._focused_hwnd()
    found = []
    def _enum(h, _):
        t = win32gui.GetWindowText(h)
        if t and title.lower() in t.lower() and win32gui.IsWindowVisible(h):
            found.append(h)
    win32gui.EnumWindows(_enum, None)
    if not found:
        raise SystemExit(f"no visible window with title containing {title!r}")
    return found[0]


def _old_collect(hwnd: int, want):
    """Legacy walk: wrapper descendants() with per-element COM property reads."""
    win = uia._wrap(hwnd)
    rows = []
    for e in win.descendants():
        try:
            t = str(e.element_info.control_type)
            if want is not None and t not in want:
                continue
            r = e.rectangle()
            name = e.window_text()
            val = ""
            if not name and t in ("Edit", "ComboBox"):
                try:
                    val = e.get_value()
                except Exception:
                    val = ""
            rows.append({"name": name, "type": t, "left": r.left, "top": r.top,
                         "right": r.right, "bottom": r.bottom, "value": val})
        except Exception:
            continue
    return rows


def _time(fn):
    ms, out = [], None
    for _ in range(_RUNS):
        t0 = time.perf_counter()
        out = fn()
        ms.append((time.perf_counter() - t0) * 1000)
    return statistics.median(ms), out


def _with_collect(fn, collect):
    saved = uia._collect
    uia._collect = collect
    try:
        return fn()
    finally:
        uia._collect = saved


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--title", default=None)
    hwnd = _pick_hwnd(ap.parse_args().title)
    print(f"window: hwnd={hwnd} title={win32gui.GetWindowText(hwnd)!r}")
    uia._focused_hwnd = lambda: hwnd   # read-only: pin the chosen window

    for label, call, want in (
        ("get_ui_controls()", uia.get_ui_controls, uia._WANTED),
        ('find_element("File")', lambda: uia.find_element("File"), None),
    ):
        old_ms, old = _time(lambda: _with_collect(call, lambda h, w: _old_collect(h, w)))
        new_ms, new = _time(call)
        print(f"\n{label}\n  old {old_ms:8.1f} ms\n  new {new_ms:8.1f} ms  ({old_ms / max(new_ms, 0.01):.1f}x)")
        if label.startswith("get_ui"):
            print(f"  returned (cap 80): old={len(old['controls'])} new={len(new['controls'])}")
        else:
            print(f"  old: {ascii(old)}\n  new: {ascii(new)}")
    ro = _old_collect(hwnd, uia._WANTED)
    rn = uia._collect(hwnd, uia._WANTED)
    key = lambda rows: sorted({(r["name"], r["type"]) for r in rows
                               if r["right"] > r["left"] and r["bottom"] > r["top"]})
    o, n = key(ro), key(rn)
    print(f"\nwanted controls (uncapped): old={len(ro)} new={len(rn)}  same (name,type) set={o == n}")
    if o != n:
        print("  only old:", ascii(sorted(set(o) - set(n))[:20]))
        print("  only new:", ascii(sorted(set(n) - set(o))[:20]))
    print("all elements (fast path):", len(uia._collect(hwnd, None)))


if __name__ == "__main__":
    main()
