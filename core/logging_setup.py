# core/logging_setup.py — console and rotating-file logging setup.
# Used by: main.py.

# Console output keeps the familiar "[HH:MM:SS] message" format.
# A rotating file log lands in ./logs/app.log (dev) or
# %APPDATA%/AssistantCursor/logs/app.log (packaged).

import logging
import logging.handlers
import os
import sys


def setup_logging(base_dir: str | None = None) -> logging.Logger:
    root = logging.getLogger()
    # Only skip if WE configured it; a foreign root handler (pytest, a library) must not
    # silently disable the file log.
    if any(getattr(h, "_wisp", False) for h in root.handlers):
        return root
    root.setLevel(logging.INFO)

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(logging.Formatter("[%(asctime)s] %(message)s",
                                           datefmt="%H:%M:%S"))
    console._wisp = True
    root.addHandler(console)

    try:
        if base_dir:
            base = base_dir
        elif getattr(sys, "frozen", False):
            base = os.path.join(os.environ.get("APPDATA", ""), "AssistantCursor")
        else:
            base = os.path.dirname(os.path.dirname(__file__))
        log_dir = os.path.join(base, "logs")
        os.makedirs(log_dir, exist_ok=True)

        file_h = logging.handlers.RotatingFileHandler(
            os.path.join(log_dir, "app.log"),
            maxBytes=512 * 1024, backupCount=3, encoding="utf-8",
        )
        file_h.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)-7s %(name)s: %(message)s"))
        file_h._wisp = True
        root.addHandler(file_h)
    except Exception:
        pass   # file logging is best-effort; console always works

    return root
