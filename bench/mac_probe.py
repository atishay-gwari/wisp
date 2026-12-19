# bench/mac_probe.py — READ-ONLY macOS check: permissions, screen geometry, Retina scale, agent-desktop snapshot.
# Used by: docs/MAC_TESTING.md (step 2); run by hand with `python -m bench.mac_probe`.
# Rule: read-only — never sends input (no clicks, typing or key presses) and never calls an action tool.

"""Report on every macOS assumption Wisp makes, one PASS/FAIL/INFO line each.

    python -m bench.mac_probe [--app NAME] [--delay SEC] [--json out.json]

Without --app it probes the FRONTMOST app after --delay seconds (default 5), so switch to the
app you want probed (e.g. TextEdit) right after starting it.  The exit code is always 0: this is
a report, not a test.  On Windows/Linux it only prints that it is Mac-only.
"""
import argparse
import json
import math
import os
import platform
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

PANES = {
    "accessibility": "System Settings > Privacy & Security > Accessibility",
    "screen_recording": ("System Settings > Privacy & Security > Screen & System Audio Recording "
                         "(older macOS: Screen Recording)"),
    "input_monitoring": "System Settings > Privacy & Security > Input Monitoring",
}
BOUNDS_PASS_FRACTION = 0.95


class Report:
    """Prints PASS/FAIL/INFO/SKIP lines and remembers them for --json."""

    def __init__(self, out=print):
        self.items: list = []
        self.facts: dict = {}
        self._out = out

    def add(self, status: str, label: str, detail: str = "") -> None:
        self.items.append({"status": status, "label": label, "detail": detail})
        self._out(f"{status:<4} {label}" + (f": {detail}" if detail else ""))

    def check(self, ok: bool, label: str, detail: str = "") -> bool:
        self.add("PASS" if ok else "FAIL", label, detail)
        return ok

    def counts(self) -> dict:
        return {s: sum(1 for i in self.items if i["status"] == s)
                for s in ("PASS", "FAIL", "INFO", "SKIP")}


def bounds_inside_fraction(rows: list, vscreen: tuple) -> tuple:
    """(inside, with_bounds): how many element centres lie inside vscreen=(left, top, w, h)."""
    left, top, w, h = vscreen
    inside = total = 0
    for r in rows:
        b = r.get("bounds")
        if not isinstance(b, dict):
            continue
        try:
            cx, cy = b["x"] + b["width"] / 2, b["y"] + b["height"] / 2
        except (KeyError, TypeError):
            continue
        total += 1
        if left <= cx < left + w and top <= cy < top + h:
            inside += 1
    return inside, total


def roundtrip_ok(scale: float, start: tuple, back: tuple) -> bool:
    """to_screen(to_image(p)) rounds twice; allow one image pixel (= `scale` points) of slack."""
    tol = max(1, math.ceil(scale))
    return abs(start[0] - back[0]) <= tol and abs(start[1] - back[1]) <= tol


# ------------------------------------------------------------------ sections

def section_env(rep: Report) -> bool:
    rep.add("INFO", "python", f"{sys.version.split()[0]} ({sys.executable})")
    rep.add("INFO", "os", f"{platform.platform()} / {platform.machine()}")
    rep.facts["os"] = {"platform": platform.platform(), "machine": platform.machine(),
                       "python": sys.version.split()[0]}
    try:
        import objc
        from AppKit import NSScreen          # noqa: F401
        import Quartz                         # noqa: F401
        import ApplicationServices            # noqa: F401
        rep.check(True, "pyobjc imports (objc, AppKit, Quartz, ApplicationServices)",
                  f"objc {getattr(objc, '__version__', '?')}")
        return True
    except Exception as e:
        rep.check(False, "pyobjc imports", f"{e!r} -> pip install -r requirements-mac.txt")
        return False


def section_permissions(rep: Report, plat) -> dict:
    perms = plat.permissions()
    rep.facts["permissions"] = perms
    for key, ok in perms.items():
        rep.check(bool(ok), f"permission {key}",
                  "granted" if ok else f"MISSING - grant your terminal app in {PANES[key]}, "
                                       f"then restart the terminal")
    try:
        import Quartz
        listen = bool(Quartz.CGPreflightListenEventAccess())
        rep.add("INFO", "permission input_monitoring (pynput hotkey)",
                "granted" if listen else f"not granted - grant your terminal in {PANES['input_monitoring']}")
        rep.facts["permissions"]["input_monitoring"] = listen
    except Exception as e:
        rep.add("INFO", "permission input_monitoring", f"cannot check ({e!r}); verify by hand")
    return perms


def section_geometry(rep: Report, plat, screen_recording: bool) -> None:
    vs, ps = plat.virtual_screen(), plat.primary_size()
    rep.add("INFO", "plat.virtual_screen() (left, top, w, h pt)", str(vs))
    rep.add("INFO", "plat.primary_size() (pt)", str(ps))
    rep.facts["virtual_screen"], rep.facts["primary_size"] = list(vs), list(ps)

    from AppKit import NSScreen
    screens = []
    for i, s in enumerate(NSScreen.screens()):
        f = s.frame()
        info = {"index": i, "x": f.origin.x, "y": f.origin.y, "w": f.size.width,
                "h": f.size.height, "backingScaleFactor": float(s.backingScaleFactor())}
        screens.append(info)
        rep.add("INFO", f"NSScreen[{i}] frame (Cocoa, bottom-left origin)",
                f"x={info['x']:.0f} y={info['y']:.0f} {info['w']:.0f}x{info['h']:.0f} "
                f"backingScaleFactor={info['backingScaleFactor']}")
    rep.facts["nsscreens"] = screens

    import mss
    import pyautogui
    with mss.mss() as sct:
        mons = [dict(m) for m in sct.monitors]
        rep.facts["mss_monitors"] = mons
        for i, m in enumerate(mons):
            rep.add("INFO", f"mss monitor[{i}]", f"left={m['left']} top={m['top']} "
                                                   f"{m['width']}x{m['height']}")
        pg = tuple(pyautogui.size())
        rep.add("INFO", "pyautogui.size()", str(pg))
        if len(mons) > 1:
            rep.check((mons[1]["width"], mons[1]["height"]) == tuple(ps),
                      "mss monitor 1 size == plat.primary_size() (points)",
                      f"{mons[1]['width']}x{mons[1]['height']} vs {ps[0]}x{ps[1]}")
        rep.check(pg == tuple(ps), "pyautogui.size() == plat.primary_size()", f"{pg} vs {ps}")

        if not screen_recording:
            rep.add("SKIP", "Retina check (raw capture width == width x backingScaleFactor)",
                    f"needs Screen Recording: {PANES['screen_recording']}")
            return
        raw = sct.grab(mons[1])
    bsf = screens[0]["backingScaleFactor"] if screens else 1.0
    want = round(ps[0] * bsf)
    rep.check(raw.size[0] == want, "capture raw pixel width == primary width x backingScaleFactor",
              f"raw {raw.size[0]}px vs {ps[0]} x {bsf} = {want}px "
              "(proves image px -> points mapping in CoordSpace)")
    rep.facts["raw_capture_px"] = list(raw.size)


def section_capture(rep: Report, plat) -> None:
    from core.capture import capture_screen, coord_space
    t = time.perf_counter()
    _, b64, size = capture_screen()
    ms = (time.perf_counter() - t) * 1000
    rep.add("INFO", "core.capture.capture_screen()", f"{ms:.0f} ms, image {size[0]}x{size[1]}, "
                                                    f"{len(b64) // 1024} KiB b64")
    scale = coord_space.scale
    rep.add("INFO", "coord_space", f"scale={scale:.4f} pt/image-px, origin=({coord_space.left},"
                                   f"{coord_space.top}), screen={coord_space.screen_w}x{coord_space.screen_h}pt")
    rep.check(abs(scale - coord_space.screen_w / size[0]) < 1e-6,
              "coord_space.scale == monitor width (pt) / image width (px)")
    cx, cy = plat.cursor_pos()
    img = coord_space.to_image(cx, cy)
    back = coord_space.to_screen(*img)
    rep.check(roundtrip_ok(scale, (cx, cy), back), "to_screen(to_image(cursor)) round trip",
              f"cursor {(cx, cy)} -> image {img} -> {back}")
    rep.facts["coord_space"] = {"scale": scale, "image": list(size), "left": coord_space.left,
                                "top": coord_space.top}


def section_cursor(rep: Report, plat) -> None:
    import pyautogui
    a, b = plat.cursor_pos(), tuple(pyautogui.position())
    rep.check(abs(a[0] - b[0]) <= 1 and abs(a[1] - b[1]) <= 1,
              "plat.cursor_pos() matches pyautogui.position() (within 1 pt)", f"{a} vs {b}")


def section_windows(rep: Report, plat, screen_recording: bool) -> None:
    fg = plat.foreground_app()
    rep.add("INFO", "plat.foreground_app()",
            "None" if fg is None else f"process_name={fg.process_name!r} title={fg.title!r}")
    if fg is not None and not fg.title:
        rep.add("INFO", "foreground title empty",
                "expected until Screen Recording is granted" if not screen_recording
                else "title empty although Screen Recording is granted (some apps have none)")
    wins = plat.list_windows()
    rep.add("INFO", "plat.list_windows()", f"{len(wins)} windows; first 10 below")
    for h in wins[:10]:
        info = plat.window_info(h)
        rep.add("INFO", f"  window {h}", f"{info.process_name!r} - {info.title!r}")
    rep.facts["foreground"] = None if fg is None else [fg.process_name, fg.title]


def section_agent_desktop(rep: Report, plat, app, vscreen, delay: float) -> None:
    from a11y import client as ac
    from a11y.tree import from_agent_desktop, to_rows
    exe = ac.find_exe()
    rep.check(bool(exe) and os.path.exists(exe or ""), "agent-desktop executable found", str(exe))
    if not exe or not os.path.exists(exe):
        rep.add("INFO", "hint", "npm i -g agent-desktop@1.4.1, or set config.AGENT_DESKTOP_EXE")
        return
    try:
        v = subprocess.run([exe, "--version"], capture_output=True, text=True, timeout=5)
        rep.add("INFO", "agent-desktop --version", (v.stdout or v.stderr).strip()[:80])
    except Exception as e:
        rep.add("INFO", "agent-desktop --version", f"failed: {e!r}")

    if not app:
        if delay > 0:
            print(f"      ... switch to the app to probe; snapshotting the frontmost app in {delay:.0f}s")
            time.sleep(delay)
        fg = plat.foreground_app()
        app = fg.process_name if fg else None
        rep.add("INFO", "target app (frontmost)", repr(app))
    else:
        rep.add("INFO", "target app (--app)", repr(app))
    if not app:
        rep.add("SKIP", "agent-desktop snapshot", "no frontmost app")
        return

    cl = None
    try:
        t = time.perf_counter()
        cl = ac.McpClient()
        rep.add("INFO", "McpClient start+handshake",
                f"{(time.perf_counter() - t) * 1000:.0f} ms, {len(cl.tools)} tools")
        t = time.perf_counter()
        data = cl.snapshot(app=app, include_bounds=True)
        ms = (time.perf_counter() - t) * 1000
        rows = list(ac.iter_refs(data))
        rep.check(len(rows) > 0, f"snapshot(app={app!r}) returned elements (localized name accepted)",
                  f"{len(rows)} elements in {ms:.0f} ms, complete={data.get('complete')}")
        rep.facts["snapshot"] = {"app": app, "elements": len(rows), "ms": round(ms),
                                 "complete": data.get("complete")}
        if rows:
            text = to_rows(from_agent_desktop(data), limit=15)
            print("      --- first 15 rows (what the model sees) ---")
            for line in text.splitlines()[:16]:
                print("      " + line)
            inside, total = bounds_inside_fraction(rows, vscreen)
            frac = inside / total if total else 0.0
            rep.check(total > 0 and frac >= BOUNDS_PASS_FRACTION,
                      f"element centres inside virtual_screen (need >= {BOUNDS_PASS_FRACTION:.0%})",
                      f"{inside}/{total} = {frac:.0%}")
            rep.facts["snapshot"]["bounds_inside"] = [inside, total]
    except ac.A11yError as e:
        hint = (" - agent-desktop did not recognise the app name; try the exact name shown in the "
                "Dock/Activity Monitor" if e.code == "APP_NOT_FOUND" else "")
        rep.check(False, f"agent-desktop snapshot({app!r})", f"{e.code}: {e.message[:160]}{hint}")
    except Exception as e:
        rep.check(False, f"agent-desktop snapshot({app!r})", repr(e))
    finally:
        if cl is not None:
            cl.close()           # also wipes the temp state dir


# ------------------------------------------------------------------ main

def run(app=None, delay: float = 5.0, out=print) -> Report:
    rep = Report(out)
    import wisp_platform
    plat = wisp_platform.plat
    if not section_env(rep):
        return rep
    perms = section_permissions(rep, plat)
    ax, sr = perms.get("accessibility", True), perms.get("screen_recording", True)
    for name, fn in (
        ("geometry", lambda: section_geometry(rep, plat, sr)),
        ("capture", lambda: section_capture(rep, plat) if sr else rep.add(
            "SKIP", "capture_screen / coord_space", f"needs Screen Recording: {PANES['screen_recording']}")),
        ("cursor", lambda: section_cursor(rep, plat)),
        ("windows", lambda: section_windows(rep, plat, sr)),
        ("agent-desktop", lambda: section_agent_desktop(rep, plat, app, plat.virtual_screen(), delay)
         if ax else rep.add("SKIP", "agent-desktop snapshot",
                            f"needs Accessibility: {PANES['accessibility']}")),
    ):
        try:
            fn()
        except Exception as e:           # one broken section must not hide the others
            rep.check(False, f"section {name} crashed", repr(e))
    return rep


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="bench.mac_probe", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app", help='app to snapshot by localized name, e.g. "TextEdit" '
                                  "(default: the frontmost app)")
    ap.add_argument("--delay", type=float, default=5.0,
                    help="seconds to wait before snapshotting the frontmost app (default 5)")
    ap.add_argument("--json", metavar="FILE", help="also write the full report as JSON")
    args = ap.parse_args(argv)

    if sys.platform != "darwin":
        print(f"bench.mac_probe is macOS-only (this is {sys.platform}); nothing to check.")
        return 0
    rep = run(args.app, args.delay)
    c = rep.counts()
    print(f"\nSUMMARY: {c['PASS']} PASS, {c['FAIL']} FAIL, {c['SKIP']} SKIP ({c['INFO']} info lines)")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            json.dump({"counts": c, "facts": rep.facts, "items": rep.items}, f, indent=2,
                      default=str)
        print(f"wrote {args.json}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
