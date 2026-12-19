# tools/actions.py — UI action tools (click, type, keys, scroll, drag) via pyautogui.
# Used by: a11y/act.py, executor/dispatch.py, bench/run_bench.py.

import sys
import time
import pyautogui
import pyperclip

import config
from wisp_platform import plat

pyautogui.FAILSAFE = False
pyautogui.PAUSE = 0.05

# Aliases the model might send for the Windows key
_WIN_ALIASES = {"win", "winkey", "windows", "super", "meta", "cmd"}


# pyautogui's name for that key: "win" on Windows, "command" on macOS
_SUPER_KEY = "command" if sys.platform == "darwin" else "win"


def click(x: int, y: int) -> dict:
    try:
        pyautogui.click(int(x), int(y))
        return {"ok": True, "action": f"clicked ({int(x)}, {int(y)})"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def double_click(x: int, y: int) -> dict:
    try:
        pyautogui.doubleClick(int(x), int(y))
        return {"ok": True, "action": f"double-clicked ({int(x)}, {int(y)})"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def right_click(x: int, y: int) -> dict:
    try:
        pyautogui.rightClick(int(x), int(y))
        return {"ok": True, "action": f"right-clicked ({int(x)}, {int(y)})"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def type_text(text: str) -> dict:
    try:
        # Save clipboard, paste text, restore clipboard
        try:
            saved = pyperclip.paste()
        except Exception:
            saved = ""
        pyperclip.copy(text)
        time.sleep(config.PASTE_DELAY)
        pyautogui.hotkey(config.MOD_KEY, "v")
        time.sleep(config.PASTE_DELAY)
        try:
            pyperclip.copy(saved)
        except Exception:
            pass
        return {"ok": True, "action": f"typed: {text!r}"}
    except Exception as e:
        # Fallback to character-by-character
        try:
            pyautogui.write(text, interval=0.03)
            return {"ok": True, "action": f"typed: {text!r}"}
        except Exception as e2:
            return {"ok": False, "error": str(e2)}


def press_keys(keys: str) -> dict:
    """keys: 'ctrl+shift+x' or 'enter' or 'win+d' etc."""
    try:
        parts = [k.strip().lower() for k in keys.replace("-", "+").split("+")]
        # Normalize Windows key aliases to what pyautogui expects
        parts = [_SUPER_KEY if p in _WIN_ALIASES else p for p in parts]
        pyautogui.hotkey(*parts)
        return {"ok": True, "action": f"pressed {keys}"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def scroll(x: int, y: int, direction: str = "down", amount: int = 3) -> dict:
    """Mouse-wheel scroll at (x, y); amount = wheel notches. Windows wants 120 units per notch
    (pyautogui passes the value raw), so the conversion lives behind plat.wheel_delta."""
    try:
        notches = max(1, int(amount))
        units = plat.wheel_delta(notches)
        pyautogui.scroll(-units if direction == "down" else units, x=int(x), y=int(y))
        return {"ok": True, "action": f"scrolled {direction} at ({x}, {y})"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def hover(x: int, y: int) -> dict:
    try:
        pyautogui.moveTo(int(x), int(y), duration=0.25)
        return {"ok": True, "action": f"hovered ({x}, {y})"}
    except Exception as e:
        return {"ok": False, "error": str(e)}


def drag(x1: int, y1: int, x2: int, y2: int) -> dict:
    try:
        pyautogui.moveTo(int(x1), int(y1), duration=0.2)
        pyautogui.mouseDown()
        time.sleep(0.05)
        pyautogui.moveTo(int(x2), int(y2), duration=0.3)
        time.sleep(0.05)
        pyautogui.mouseUp()
        return {"ok": True, "action": f"dragged ({x1},{y1}) → ({x2},{y2})"}
    except Exception as e:
        pyautogui.mouseUp()   # safety release
        return {"ok": False, "error": str(e)}
