# core/session_logger.py — append-only JSON log of completed sessions (sessions.json).
# Used by: main.py.

import json
import os
import time

import config

_MAX_RECORDS = 500


def log_session(query: str, app_name: str, domain: str, steps_taken: int,
                cancelled: bool = False) -> None:
    """Append one session record to sessions.json. Caps file at _MAX_RECORDS."""
    record = {
        "ts":        time.strftime("%Y-%m-%dT%H:%M:%S"),
        "query":     query,
        "app":       app_name,
        "domain":    domain,
        "steps":     steps_taken,
        "cancelled": cancelled,
    }
    try:
        path = config.SESSION_LOG_PATH
        records = []
        if os.path.exists(path):
            with open(path, "r", encoding="utf-8") as f:
                try:
                    records = json.load(f)
                except Exception:
                    records = []
        records.append(record)
        # Keep only the most recent _MAX_RECORDS entries
        if len(records) > _MAX_RECORDS:
            records = records[-_MAX_RECORDS:]
        with open(path, "w", encoding="utf-8") as f:
            json.dump(records, f, indent=2)
    except Exception:
        pass
