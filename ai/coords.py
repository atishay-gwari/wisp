# ai/coords.py — converts model (image) coordinates to screen pixels at the tool boundary and back.
# Used by: ai/loop.py.
# Rule: the model works only in image coordinates; screen pixels exist only after this conversion.

from core.capture import coord_space
from ai import tools as registry

_COORD_KEYS = registry.coord_keys()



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

