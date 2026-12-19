"""READ-ONLY live probe of agent-desktop (Phase 2 go/no-go).

    python -m bench.a11y_probe [--transport ffi|mcp|both] [--app NAME ...] [--open] [--no-focused]

Measures snapshot latency (cold + median of 5 warm), ref count, JSON size, bounds presence, and
compares agent-desktop bounds with Phase 1 UIA (`tools.uia._collect`).  Never calls an action.

--open starts Notepad / Settings / Explorer(Documents) via os.startfile, probes the NEW windows,
then closes only those windows with WM_CLOSE (windows that existed before are never touched).
"""
import argparse
import ctypes
import json
import os
import statistics
import sys
import time

# Wisp runs per-monitor-v2 DPI aware under Qt; match that before any window API is used.
try:
    ctypes.windll.user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))
except Exception:
    pass

import win32con          # noqa: E402
import win32gui          # noqa: E402
import win32process      # noqa: E402
import psutil            # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from a11y.client import A11yError, FfiClient, McpClient, iter_refs  # noqa: E402


# ------------------------------------------------------------ windows

def visible_windows() -> set:
    found = set()

    def _e(h, _):
        if win32gui.IsWindowVisible(h) and win32gui.GetWindowText(h):
            found.add(h)
    win32gui.EnumWindows(_e, None)
    return found


def proc_name(hwnd: int) -> str:
    try:
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        return psutil.Process(pid).name()
    except Exception:
        return ""


def find_hwnd_for_app(app: str):
    want = app.lower().removesuffix(".exe")
    best, area = None, -1
    for h in visible_windows():
        if proc_name(h).lower().removesuffix(".exe") == want:
            l, t, r, b = win32gui.GetWindowRect(h)
            if (r - l) * (b - t) > area:
                best, area = h, (r - l) * (b - t)
    return best


def display_scale(hwnd: int) -> float:
    try:
        return ctypes.windll.user32.GetDpiForWindow(hwnd) / 96.0
    except Exception:
        return 0.0


# ------------------------------------------------------------ measuring

def snap_with_fallback(cl, app):
    """Try the app name as given, then with .exe."""
    try:
        return cl.snapshot(app=app), app
    except A11yError as e:
        if app and e.code == "APP_NOT_FOUND" and not app.lower().endswith(".exe"):
            return cl.snapshot(app=app + ".exe"), app + ".exe"
        raise


def measure(cl, app, runs=5):
    t = time.perf_counter()
    data, used = snap_with_fallback(cl, app)
    cold = time.perf_counter() - t
    warm = []
    for _ in range(runs):
        t = time.perf_counter()
        data = cl.snapshot(app=used)
        warm.append(time.perf_counter() - t)
    rows = list(iter_refs(data))
    return {"app_used": used, "cold_s": cold, "median_s": statistics.median(warm),
            "refs": len(rows), "json_bytes": len(json.dumps(data, separators=(",", ":"))),
            "bounds": sum(1 for r in rows if r["bounds"]), "complete": data.get("complete"),
            "ref_count": data.get("ref_count"), "rows": rows}


def compare_uia(rows, hwnd):
    """Match agent-desktop elements to Phase 1 UIA rects by name; return pixel deltas."""
    from tools import uia
    uia_rows = uia._collect(hwnd, None)
    by_name = {}
    for u in uia_rows:
        if u["name"]:
            by_name.setdefault(u["name"], []).append((u["left"], u["top"], u["right"], u["bottom"]))
    deltas = []
    for r in rows:
        b, rects = r["bounds"], by_name.get(r["name"])
        if not b or not rects:
            continue
        ad = (b["x"], b["y"], b["x"] + b["width"], b["y"] + b["height"])
        deltas.append(min(max(abs(a - u) for a, u in zip(ad, rc)) for rc in rects))
    return {"uia_rows": len(uia_rows), "matched": len(deltas),
            "max_px": max(deltas) if deltas else None,
            "median_px": statistics.median(deltas) if deltas else None}


def report_target(label, hwnd, app, clients):
    print(f"\n=== {label}  hwnd={hwnd} proc={proc_name(hwnd) if hwnd else '?'} "
          f"scale={display_scale(hwnd) if hwnd else '?'} ===")
    for name, cl in clients.items():
        try:
            m = measure(cl, app)
        except A11yError as e:
            print(f"[{name}] ERROR {e.code}: {e.message[:160]}")
            continue
        print(f"[{name}] app={m['app_used']} cold={m['cold_s']*1000:.0f}ms "
              f"median={m['median_s']*1000:.0f}ms refs={m['refs']} json={m['json_bytes']}B "
              f"with_bounds={m['bounds']}/{m['refs']} complete={m['complete']}")
        named = [r for r in m["rows"] if r["name"]] or m["rows"]
        for r in named[:3]:
            print(f"    {r['ref']} role={r['role']} name={r['name']!r} bounds={r['bounds']}")
        if hwnd and m["bounds"]:
            try:
                print(f"    vs UIA: {compare_uia(m['rows'], hwnd)}")
            except Exception as e:
                print(f"    vs UIA: failed ({e!r})")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--transport", choices=["ffi", "mcp", "both"], default="both")
    ap.add_argument("--app", action="append", default=[], help="app/process name, repeatable")
    ap.add_argument("--open", action="store_true", help="open+close Notepad/Settings/Documents")
    ap.add_argument("--no-focused", action="store_true")
    args = ap.parse_args()

    focus = win32gui.GetForegroundWindow()
    clients = {}
    t0 = time.perf_counter()
    if args.transport in ("ffi", "both"):
        clients["ffi"] = FfiClient()
        print(f"ffi init {1000*(time.perf_counter()-t0):.0f}ms version={clients['ffi'].version()}")
    t0 = time.perf_counter()
    if args.transport in ("mcp", "both"):
        clients["mcp"] = McpClient()
        print(f"mcp start+handshake {1000*(time.perf_counter()-t0):.0f}ms "
              f"tools={len(clients['mcp'].tools)}")
        names = [t["name"] for t in clients["mcp"].tools]
        print("mcp tools:", ", ".join(names))
        try:
            print("displays:", json.dumps(clients["mcp"].call_tool("desktop_list_displays")))
        except A11yError as e:
            print("displays error", e)

    opened = []
    try:
        if not args.no_focused:
            report_target("focused window", focus, None, clients)
        for a in args.app:
            report_target(f"app {a}", find_hwnd_for_app(a), a, clients)
        if args.open:
            for label, opener in (("Notepad", "notepad.exe"), ("Settings", "ms-settings:display"),
                                  ("Explorer", os.path.expanduser("~/Documents"))):
                before = visible_windows()
                os.startfile(opener)
                new = set()
                for _ in range(40):
                    time.sleep(0.25)
                    new = visible_windows() - before
                    if new:
                        time.sleep(1.5)          # let the UI populate
                        new = visible_windows() - before
                        break
                if not new:
                    print(f"\n=== {label}: no NEW window appeared (existing one reused?) - skipped")
                    continue
                opened.extend(new)
                hwnd = max(new, key=lambda h: (lambda r: (r[2]-r[0])*(r[3]-r[1]))(win32gui.GetWindowRect(h)))
                app = proc_name(hwnd) or None
                if app and app.lower() == "applicationframehost.exe":
                    app = "SystemSettings.exe"     # UWP content process (Settings)
                report_target(label, hwnd, app, clients)
    finally:
        for h in opened:               # only windows this probe created
            try:
                win32gui.PostMessage(h, win32con.WM_CLOSE, 0, 0)
            except Exception:
                pass
        for cl in clients.values():
            cl.close()


if __name__ == "__main__":
    main()
