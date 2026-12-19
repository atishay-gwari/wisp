# core/capture.py — screenshot capture, JPEG encoding for the model, and the image<->screen CoordSpace.
# Used by: main.py, ai/coords.py, ai/loop.py, executor/observer.py, tools/screen.py, tools/uia.py, ui/ (monitor_rect).
# Rule: image pixels (what the model sees) and screen pixels (what the OS uses) never mix; convert via coord_space.

# Captures the monitor that holds the centre of the foreground window (Wisp's own windows skipped);
# falls back to the monitor under the mouse cursor when there is no usable foreground window.
# Images are resized to ≤1280px wide and saved as JPEG at 85% quality
# to keep payloads ~150 KB instead of multi-megabyte PNGs.
#
# Coordinate spaces:
#   image  — pixels in the (possibly downscaled) screenshot sent to the AI
#   screen — absolute desktop pixels used by mouse/UIA APIs
# The module-level `coord_space` is refreshed on every capture and is the
# single source of truth for converting between the two.

import base64
import io
import threading
from PIL import Image
import mss

import config
from context.detector import is_own_window
from wisp_platform import plat

# Defaults; overridden per-capture from config so the user can tune without
# touching this module. getattr keeps old configs working.
_MAX_WIDTH = getattr(config, "MAX_IMAGE_WIDTH", 1280)
_JPEG_QUALITY = getattr(config, "JPEG_QUALITY", 85)


class CoordSpace:
    """Maps between AI image coordinates and absolute screen coordinates."""

    def __init__(self):
        self._lock = threading.Lock()
        self.scale = 1.0      # screen px per image px
        self.left = 0         # monitor origin in absolute screen coords
        self.top = 0
        self.img_w = 0
        self.img_h = 0
        self.screen_w = 0
        self.screen_h = 0

    def update(self, monitor: dict, img_w: int, img_h: int):
        with self._lock:
            self.left = monitor["left"]
            self.top = monitor["top"]
            self.screen_w = monitor["width"]
            self.screen_h = monitor["height"]
            self.img_w = img_w
            self.img_h = img_h
            self.scale = monitor["width"] / img_w if img_w else 1.0

    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        """Image-space → absolute screen pixels."""
        with self._lock:
            return round(x * self.scale + self.left), round(y * self.scale + self.top)

    def to_image(self, x: float, y: float) -> tuple[int, int]:
        """Absolute screen pixels → image-space."""
        with self._lock:
            s = self.scale or 1.0
            return round((x - self.left) / s), round((y - self.top) / s)


coord_space = CoordSpace()


def _get_cursor_pos() -> tuple[int, int]:
    return plat.cursor_pos()


def _monitor_for_cursor(monitors: list) -> dict:
    cx, cy = _get_cursor_pos()
    for m in monitors[1:]:
        if m["left"] <= cx < m["left"] + m["width"] and \
           m["top"]  <= cy < m["top"]  + m["height"]:
            return m
    return monitors[1]


def _monitor_containing(monitors: list, x: float, y: float):
    for m in monitors[1:]:
        if m["left"] <= x < m["left"] + m["width"] and m["top"] <= y < m["top"] + m["height"]:
            return m
    return None


def _foreground_center():
    """Centre (x, y) of the foreground window in screen px, or None (own window / no rect)."""
    try:
        app = plat.foreground_app()
        if app is None or app.handle is None or is_own_window(app):
            return None
        rect = plat.window_rect(app.handle)
        if not rect:
            return None
        left, top, right, bottom = rect
        return (left + right) / 2, (top + bottom) / 2
    except Exception:
        return None


def target_monitor(monitors: list) -> dict:
    """Monitor holding the foreground window's centre, else the cursor's monitor."""
    c = _foreground_center()
    if c is not None:
        m = _monitor_containing(monitors, *c)
        if m is not None:
            return m
    return _monitor_for_cursor(monitors)


def monitor_rect(x=None, y=None) -> tuple[int, int, int, int]:
    """(left, top, width, height) in absolute screen px of the monitor containing (x, y), else the
    foreground window's monitor, else the primary screen. For placing HUD/dialogs on the right display."""
    try:
        with mss.mss() as sct:
            m = _monitor_containing(sct.monitors, x, y) if x is not None and y is not None else None
            m = m or target_monitor(sct.monitors)
        return m["left"], m["top"], m["width"], m["height"]
    except Exception:
        w, h = plat.primary_size()
        return 0, 0, w, h


def needs_recapture() -> bool:
    """True when the foreground window now sits on a different monitor than coord_space maps.
    The observer calls this before reusing an earlier screenshot, so pixel tools hit the right screen."""
    try:
        with mss.mss() as sct:
            m = target_monitor(sct.monitors)
    except Exception:
        return False
    return (m["left"], m["top"], m["width"], m["height"]) != (
        coord_space.left, coord_space.top, coord_space.screen_w, coord_space.screen_h)


def capture_screen() -> tuple[Image.Image, str, tuple[int, int]]:
    """
    Capture the monitor holding the foreground window (cursor's monitor as fallback).

    Returns:
        image      — full-res PIL Image
        b64_jpeg   — base64-encoded JPEG (compressed, for AI API)
        resolution — (width, height) of the AI image (image-space dims)

    Side effect: refreshes the module-level `coord_space`.
    """
    with mss.mss() as sct:
        monitor = target_monitor(sct.monitors)
        raw = sct.grab(monitor)

    image = Image.frombytes("RGB", raw.size, raw.bgra, "raw", "BGRX")
    width, height = image.size

    # Read sizing fresh from config so the user can tune speed/clarity live.
    max_width = getattr(config, "MAX_IMAGE_WIDTH", _MAX_WIDTH)
    quality   = getattr(config, "JPEG_QUALITY", _JPEG_QUALITY)

    # Resize for AI — keep aspect ratio, cap at max_width
    ai_image = image
    if width > max_width:
        scale = max_width / width
        ai_image = image.resize(
            (int(width * scale), int(height * scale)),
            Image.LANCZOS,
        )

    coord_space.update(monitor, ai_image.size[0], ai_image.size[1])

    buf = io.BytesIO()
    ai_image.save(buf, format="JPEG", quality=quality, optimize=True)
    b64_jpeg = base64.standard_b64encode(buf.getvalue()).decode("utf-8")

    return image, b64_jpeg, ai_image.size


def get_screen_resolution() -> tuple[int, int]:
    with mss.mss() as sct:
        m = target_monitor(sct.monitors)
        return m["width"], m["height"]
