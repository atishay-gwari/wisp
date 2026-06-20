# tools/screen.py — screenshot tool for the agent

from core.capture import capture_screen as _capture


def screenshot() -> dict:
    """
    Capture the current screen (compressed JPEG for AI).
    Returns {"b64": "<base64 jpeg>", "width": int, "height": int}
    """
    try:
        _, b64, (w, h) = _capture()
        return {"ok": True, "b64": b64, "width": w, "height": h}
    except Exception as e:
        return {"ok": False, "error": str(e)}
