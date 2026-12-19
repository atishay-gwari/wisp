# executor/progress.py — refuses a third identical call to a tool that already failed twice.
# Used by: executor/runner.py.
# Rule: pure bookkeeping, no I/O; thresholds come from config.REPEAT_FAIL_LIMIT.

import json
from typing import Optional

import config

# Tools whose repetition is never a sign of being stuck.
_EXEMPT = frozenset({"done", "screenshot", "refresh_elements", "ask_user"})


def _key(name: str, args: dict) -> str:
    stable = {k: v for k, v in (args or {}).items() if k != "reason"}
    try:
        return name + json.dumps(stable, sort_keys=True, default=str)
    except (TypeError, ValueError):
        return name + repr(stable)


def failed(result) -> bool:
    """True for ok=False, found=False, a refusal, or a lookup with no matches."""
    if not isinstance(result, dict):
        return False
    if result.get("skipped"):
        return False
    return (result.get("ok") is False or result.get("found") is False
            or result.get("matches") == [])


class ProgressTracker:
    """Counts identical failing calls within one task."""

    def __init__(self):
        self._fails: dict = {}

    def check(self, name: str, args: dict) -> Optional[str]:
        """Refusal text if this exact call already failed REPEAT_FAIL_LIMIT times, else None."""
        if name in _EXEMPT or self._fails.get(_key(name, args), 0) < config.REPEAT_FAIL_LIMIT:
            return None
        return (f"refused: {name} with these arguments already failed {config.REPEAT_FAIL_LIMIT} "
                "times — try a different approach (another element, open_url, screenshot, or ask_user).")

    def record(self, name: str, args: dict, result) -> None:
        if name in _EXEMPT:
            return
        k = _key(name, args)
        if failed(result):
            self._fails[k] = self._fails.get(k, 0) + 1
        else:
            self._fails.pop(k, None)
