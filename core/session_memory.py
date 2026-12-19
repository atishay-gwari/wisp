# core/session_memory.py — builds a context prefix for the agent from past sessions.
# Used by: executor/runner.py.

# Reads sessions.json and produces a short paragraph that gets prepended
# to the agent's first user message.  This makes the agent feel smarter
# across repeated use without any expensive embeddings or RAG pipeline.

import json
import os
from typing import Optional

import config

_LOOKBACK       = 30   # max sessions to read
_SAME_APP_MIN   = 3    # need at least this many same-app sessions to use them
_MAX_QUERIES    = 5    # max recent query bullets to include


def build_prefix(current_app: str, current_domain: str) -> Optional[str]:
    """
    Return a short context string about recent usage, or None if
    there is no useful history (first run, too few sessions, etc.).
    """
    if not config.SESSION_MEMORY_ENABLED:
        return None

    path = config.SESSION_LOG_PATH
    if not os.path.exists(path):
        return None

    try:
        with open(path, "r", encoding="utf-8") as f:
            records = json.load(f)
    except Exception:
        return None

    if not records:
        return None

    recent = records[-_LOOKBACK:]

    # Prefer sessions from the same app, fall back to all recent
    same_app = [r for r in recent if r.get("app") == current_app]
    pool = same_app if len(same_app) >= _SAME_APP_MIN else recent

    completed  = [r for r in pool if not r.get("cancelled") and r.get("query")]
    if not completed:
        return None

    # Recent queries (most recent last → show chronologically)
    query_bullets = [f"  • {r['query']}" for r in completed[-_MAX_QUERIES:]]

    # Average steps per completed task
    steps_list = [r.get("steps", 0) for r in completed if r.get("steps", 0) > 0]
    avg_steps  = sum(steps_list) / len(steps_list) if steps_list else None

    lines = [f"Context from recent usage of {current_app}:"]
    lines.append("Recent tasks completed:")
    lines.extend(query_bullets)
    if avg_steps:
        lines.append(f"Average steps per task: {avg_steps:.1f}")

    return "\n".join(lines)
