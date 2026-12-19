# config.py — all user-tunable settings; loads .env on import.
# Used by: nearly every module (import config).
# Rule: secrets (the API key) come from .env, never from source.

# All user-tuneable values live here.
# When running as a PyInstaller bundle the API key is read from
#   %APPDATA%\AssistantCursor\.env  instead of the project .env.

import os
import sys
from dotenv import load_dotenv

# ---- Resolve config directory (dev vs. packaged) ----------------------
if getattr(sys, "frozen", False):
    # Running as a packaged .exe — store user config in AppData
    _CONFIG_DIR = os.path.join(os.environ.get("APPDATA", ""), "AssistantCursor")
    os.makedirs(_CONFIG_DIR, exist_ok=True)
    _ENV_PATH = os.path.join(_CONFIG_DIR, ".env")
    _BASE_DIR = _CONFIG_DIR
else:
    _CONFIG_DIR = os.path.dirname(__file__)
    _ENV_PATH   = None          # load from project root (python-dotenv default)
    _BASE_DIR   = _CONFIG_DIR

load_dotenv(_ENV_PATH)

# ---- Hotkey -----------------------------------------------------------
HOTKEY = "<cmd>+<shift>+<space>" if sys.platform == "darwin" else "<alt>+<space>"
MOD_KEY = "command" if sys.platform == "darwin" else "ctrl"   # copy/paste shortcut modifier

# ---- OpenRouter API ---------------------------------------------------
OPENROUTER_API_KEY = os.environ.get("OPENROUTER_API_KEY", "")
AI_MODEL = "google/gemini-2.5-flash-lite"   # google/gemini-2.5-flash was retired on OpenRouter (Dec 2026)
# Alternatives (all support tools + images): "google/gemini-3.8-flash", "google/gemini-3.5-flash-lite"

# Models to fall back to (in order) when the primary keeps failing.
MODEL_FALLBACKS = [
    "openai/gpt-4o-mini",
]

# ---- Cursor appearance ------------------------------------------------
CURSOR_COLOR        = "#0A84FF"   # macOS blue
CURSOR_RADIUS       = 14
CURSOR_BORDER       = 3
CURSOR_BORDER_COLOR = "#FFFFFF"

# ---- Tooltip ----------------------------------------------------------
TOOLTIP_BG         = "#1C1C1E"   # macOS system background dark
TOOLTIP_FG         = "#FFFFFF"
TOOLTIP_ACCENT     = "#0A84FF"
UI_FONT            = "Segoe UI" if sys.platform == "win32" else "SF Pro Text"
TOOLTIP_FONT       = (UI_FONT, 12)
TOOLTIP_FONT_SMALL = (UI_FONT, 10)
TOOLTIP_PADDING    = 14

# ---- Animation --------------------------------------------------------
# Cursor glide duration. Lower = snappier. The glide overlaps the next model
# call, so this is mostly perceived-latency tuning.
ANIMATION_DURATION_MS = 220   # was 450
ANIMATION_FPS         = 60
FADE_DURATION_MS      = 180

# Dwell (seconds) on the final "done" tooltip before clearing the overlay.
DONE_DWELL_SEC        = 1.0   # was a hard-coded 2.5
# Settle pause (seconds) after the cursor reaches a click target, before the
# click fires — gives the user a beat to follow the cursor.
CLICK_SETTLE_SEC      = 0.2   # was a hard-coded 0.35
# Pause (seconds) after showing the tooltip for a keyboard action.
KEY_SETTLE_SEC        = 0.1   # was a hard-coded 0.25

# ---- Latency / vision -------------------------------------------------
# The agent is a vision model and can usually click straight from the
# screenshot it already has. When False, Wisp does NOT auto-append a fresh
# screenshot after every action — the model calls screenshot() itself only
# when it needs to verify. This roughly halves model round-trips on the common
# path. Flip to True if you see the agent acting on stale screen state.
AUTO_VERIFY_SCREENSHOT = False

# UI Automation slow-path caps (the fast cached path ignores these).
UIA_TIME_BUDGET_SEC = 2.0    # stop walking the tree after this many seconds
UIA_MAX_NODES       = 3000   # stop walking after this many elements

# Screenshot sent to the model. Smaller = fewer vision tokens + faster upload
# on every call. 1024px@70 is still legible for most desktop UIs; raise for
# text-heavy targets (dense IDEs, spreadsheets) if accuracy drops.
MAX_IMAGE_WIDTH = 1024   # was 1280
JPEG_QUALITY    = 70     # was 85

# ---- Behaviour --------------------------------------------------------
STEP_ADVANCE       = "manual"
AUTO_STEP_DELAY_MS = 2500

# ---- Input dialog -----------------------------------------------------
INPUT_PLACEHOLDER = "What are you trying to do?"
INPUT_WIDTH       = 600
INPUT_HEIGHT      = 64

# ---- Auto-execute -----------------------------------------------------
AUTO_EXECUTE          = True
AUTO_EXECUTE_DELAY_MS = 600

# ---- Input actions ----------------------------------------------------
# Delay (seconds) around the clipboard paste in type_text. Raise this on
# slow machines if pasted text gets truncated.
PASTE_DELAY = 0.1

# ---- Context capture --------------------------------------------------
# Capture the user's selected text (via simulated Ctrl+C) at activation
# and include it in the agent's context.
CONTEXT_SELECTION_ENABLED = True

# ---- Safe Mode --------------------------------------------------------
# When True, the agent pauses before every destructive action and waits
# for Space (confirm) / S (skip) / Esc (cancel).  This is thorough but
# slow — it asks on every step.  Off by default: instead the agent runs
# freely and the user can PAUSE at any time with F9 to take control, then
# press F9 again to resume from the same place.  Esc always cancels.
SAFE_MODE = False

# ---- Session Memory ---------------------------------------------------
# Feed recent session history to the agent as context prefix
SESSION_MEMORY_ENABLED = True
SESSION_LOG_PATH = os.path.join(_BASE_DIR, "sessions.json")

# ---- TTS (text-to-speech) --------------------------------------------
# Read each action step aloud via Windows SAPI / pyttsx3.
# Requires:  pip install pyttsx3
TTS_ENABLED = False   # set True to enable; off by default

# ---- Grounding Verification ------------------------------------------
# After find_element() returns coordinates, crop a thumbnail and ask the
# vision model to confirm the element looks correct before clicking.
# Adds ~1s latency per find_element call but cuts wrong-click errors.
GROUNDING_VERIFY = False  # set True to enable

# ---- Accessibility backend (agent-desktop, Phase 2 PoC) ---------------
# How a11y.client.make_client() talks to agent-desktop:
#   "auto" - pick the transport that returns refs AND element bounds
#            (currently the MCP server; the FFI snapshot has no bounds)
#   "ffi"  - in-process ctypes call into agent_desktop_ffi.dll
#   "mcp"  - one long-lived `agent-desktop mcp` subprocess over stdio
A11Y_TRANSPORT = "auto"
AGENT_DESKTOP_LIB = None   # path to agent_desktop_ffi.dll; None = search vendor/
AGENT_DESKTOP_EXE = None   # path to agent-desktop native exe; None = npm global install / PATH
A11Y_BACKEND = "agent_desktop"   # "agent_desktop" (UIA fallback on Windows) | "uia" (Windows only) | "off" (screenshot-only legacy mode)
A11Y_SNAPSHOT_TIMEOUT_SEC = 6.0  # per-snapshot timeout before falling back
A11Y_MAX_ROWS = 150              # max element rows sent to the model per snapshot
A11Y_PREFER_HEADLESS = True      # try UIA-pattern actions (no mouse) before pointer clicks
A11Y_STATE_DIR = None            # agent-desktop state dir (holds snapshot refmaps); None = <tmp>/wisp-a11y, wiped on start/close
A11Y_SETTLE_POLL_SEC = 0.25      # after a UI-changing turn, re-snapshot this often until the list changes...
A11Y_SETTLE_MAX_SEC = 1.5        # ...for at most this long (then use the latest snapshot)
A11Y_SLOW_SNAPSHOT_SEC = 1.5     # a snapshot slower than this may be reused after a keyboard-only turn (window unchanged)
A11Y_MAX_DEPTH = None            # agent-desktop tree depth; None = its default (10). Measured on VS Code: depth 6 saves ~0.7 s but drops the explorer tree
A11Y_WEB_MAX_DEPTH = 30          # tree depth when the target is a browser page (Google result links sit deeper than the default 10); same ~3 s
A11Y_WEB_OBSERVE_MS = 8000         # agent-desktop observation deadline for a browser page; its default 3000 cuts Chromium off (complete=false, ~10 of 61 links)
A11Y_WEB_SNAPSHOT_TIMEOUT_SEC = 10.0   # our per-snapshot timeout for a browser page
A11Y_WEB_MAX_ROWS = 260          # row cap for a browser page (content first, browser chrome trimmed)
A11Y_HEADLESS_SCROLL = False      # scroll(id): try agent-desktop's desktop_scroll before the mouse wheel (unverified live; wheel is the default)
A11Y_INTERACTIVE_ONLY = True     # snapshot only interactive elements (False made no measurable speed difference)
A11Y_COMPACT = True              # compact snapshot output (False made no measurable speed difference)
DEBUG_LOG_MODEL_INPUT = False     # True: append each element list exactly as sent to the model (post-redaction) to logs/model_input.log (local only)
A11Y_THIN_LIST = 5              # after open_app, a list this short (e.g. a UWP frame host) is re-read via the foreground window
A11Y_THIN_TREE = 5              # fewer interactive elements than this -> attach a screenshot

# ---- robustness guards (executor/progress.py, executor/observer.py, wisp_platform open_*) ----
REPEAT_FAIL_LIMIT = 2            # the same tool + args may fail this many times; the next identical call is refused
NO_PROGRESS_STREAK = 4           # this many state-changing turns in a row with an unchanged element list -> nudge the model
OPEN_URL_WAIT_SEC = 6.0          # open_url waits at most this long for a browser window to take the foreground
