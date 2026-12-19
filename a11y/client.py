# a11y/client.py — agent-desktop accessibility client (in-process FFI and MCP subprocess transports).
# Used by: a11y/__init__.py, a11y/act.py, a11y/provider.py, a11y/tree.py.

# agent-desktop (vercel-labs, v1.4.1) is a native accessibility-tree reader, not a model.
# Wisp needs per step: interactive elements with refs AND screen bounds, then actions by ref.
# Two long-lived transports implement the same interface:
#
#   FfiClient  in-process ctypes -> agent_desktop_ffi.dll (ABI major 7)
#              + fastest, no subprocess
#              - ad_snapshot has NO include-bounds parameter: snapshot nodes carry refs but
#                no `bounds`.  (ad_get_tree_exact has bounds but no refs.)
#   McpClient  ONE `agent-desktop-win32-x64.exe mcp` subprocess, JSON-RPC 2.0 over stdio
#              + snapshot supports include_bounds -> refs + bounds
#
# MCP facts discovered with tools/list (75 tools, all named `desktop_<cli-command>`):
#   - Handshake: initialize -> notifications/initialized -> tools/list -> tools/call.
#     Newline-delimited JSON.  A tools/call result carries `structuredContent` (the parsed
#     envelope) and `content[0].text` (the same envelope as a JSON string).
#   - The `mcp` subcommand has NO --read-only flag in 1.4.1 (it rejects it); never call
#     mutating tools from probes.  Global `--headed` is a *server start* flag, not per call.
#   - desktop_snapshot(app?, timeout_ms? (observation deadline, default 3000: a Chromium page is cut off
#         as complete=false at 3 s but completes in ~3 s of work when given 6000+), window_id? ("w-<hwnd decimal>"), interactive_only?, compact?, include_bounds?,
#         max_depth=10, root?, force_electron_a11y?)
#   - desktop_click / double_click / triple_click / right_click / focus / clear / expand /
#     collapse / toggle / check / uncheck / scroll_to (ref_id, timeout_ms=5000)
#   - desktop_type(ref_id, text?, interval_ms?, timeout_ms?)   desktop_set_value(ref_id, value)
#   - desktop_select(ref_id, value)   desktop_scroll(ref_id, direction=down, amount=3)
#   - desktop_press(combo, app?, window_id?, force?)   (no ref)
#   - desktop_list_displays() -> [{bounds, id, is_primary, scale}]
#   - double_click / hover / drag / mouse_* need the server started with --headed.
#
# Envelope: {"version","ok","command","data"|"error":{code,message,suggestion,disposition}}.
# Snapshot refs look like "@<snapshot_id>:e5" (snapshot-qualified; the snapshot id changes on
# every snapshot).  Bounds, when present, are {x,y,width,height} in screen coordinates.

from __future__ import annotations

import ctypes
import glob
import json
import logging
import os
import platform
import shutil
import sys
import subprocess
import tempfile
import threading
import time
from typing import Any, Callable, Iterator, Optional, Protocol

import config

log = logging.getLogger("assistant-cursor")

ABI_MAJOR = 7
_BASE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# action name -> AdActionKind (FFI) / MCP tool + name of the text argument
_FFI_KIND = {
    "click": 0, "double_click": 1, "right_click": 2, "triple_click": 3,
    "set_value": 4, "focus": 5, "expand": 6, "collapse": 7, "select": 8,
    "toggle": 9, "check": 10, "uncheck": 11, "scroll_to": 13, "type": 17, "clear": 18,
}
_MCP_TOOL = {
    "click": ("desktop_click", None), "double_click": ("desktop_double_click", None),
    "right_click": ("desktop_right_click", None), "triple_click": ("desktop_triple_click", None),
    "set_value": ("desktop_set_value", "value"), "focus": ("desktop_focus", None),
    "expand": ("desktop_expand", None), "collapse": ("desktop_collapse", None),
    "select": ("desktop_select", "value"), "toggle": ("desktop_toggle", None),
    "check": ("desktop_check", None), "uncheck": ("desktop_uncheck", None),
    "scroll_to": ("desktop_scroll_to", None), "type": ("desktop_type", "text"),
    "clear": ("desktop_clear", None),
}
_TEXT_ACTIONS = {"set_value", "select", "type"}


class A11yError(Exception):
    """agent-desktop reported a failure. `code` is e.g. STALE_REF, APP_NOT_FOUND, TIMEOUT."""

    def __init__(self, code: str, message: str = "", details: Any = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.details = details


class A11yClient(Protocol):
    def snapshot(self, app: Optional[str] = None, interactive_only: bool = True,
                 compact: bool = True, include_bounds: bool = True,
                 max_depth: Optional[int] = None, window_id: Optional[str] = None,
                 timeout_ms: Optional[int] = None) -> dict: ...

    def act(self, ref: str, action: str, text: Optional[str] = None,
            headed: bool = False) -> dict: ...

    def scroll(self, ref: str, direction: str = "down", amount: int = 3) -> dict: ...

    def close(self) -> None: ...


# -----------------------------------------------------------------------
# Envelope helpers
# -----------------------------------------------------------------------

def unwrap(envelope: dict) -> dict:
    """Return envelope['data'] or raise A11yError built from envelope['error']."""
    if not isinstance(envelope, dict):
        raise A11yError("BAD_ENVELOPE", f"not an object: {type(envelope).__name__}")
    if envelope.get("ok"):
        data = envelope.get("data")
        return data if isinstance(data, dict) else {"value": data}
    err = envelope.get("error") or {}
    raise A11yError(err.get("code", "UNKNOWN"), err.get("message", ""), err)


def iter_refs(data: dict) -> Iterator[dict]:
    """Flatten a snapshot tree into rows for nodes that carry a ref:
    {ref, role, name, bounds|None, value, states}.  bounds = {x,y,width,height} or None."""
    stack = [data.get("tree")] if isinstance(data, dict) else []
    while stack:
        node = stack.pop()
        if not isinstance(node, dict):
            continue
        # children reversed so pop() yields document order
        stack.extend(reversed(node.get("children") or []))
        if node.get("ref_id"):
            yield {"ref": node["ref_id"], "role": node.get("role", ""),
                   "name": node.get("name", ""), "value": node.get("value"),
                   "bounds": node.get("bounds"), "states": node.get("states") or []}


# -----------------------------------------------------------------------
# FFI transport
# -----------------------------------------------------------------------

class _AdScrollParams(ctypes.Structure):
    _fields_ = [("direction", ctypes.c_int32), ("amount", ctypes.c_uint32)]


class _AdKeyCombo(ctypes.Structure):
    _fields_ = [("key", ctypes.c_char_p), ("modifiers", ctypes.POINTER(ctypes.c_int32)),
                ("modifier_count", ctypes.c_uint32)]


class _AdPoint(ctypes.Structure):
    _fields_ = [("x", ctypes.c_double), ("y", ctypes.c_double)]


class _AdDragParams(ctypes.Structure):
    _fields_ = [("from_", _AdPoint), ("to", _AdPoint),
                ("duration_ms", ctypes.c_uint64), ("drop_delay_ms", ctypes.c_uint64)]


class _AdAction(ctypes.Structure):
    _fields_ = [("kind", ctypes.c_int32), ("text", ctypes.c_char_p),
                ("scroll", _AdScrollParams), ("key", _AdKeyCombo), ("drag", _AdDragParams)]


# Natural x64 layout from the header (AD_ACTION_SIZE 96, AD_DRAG_PARAMS_SIZE 48).
_ACTION_OFFSETS = {"kind": 0, "text": 8, "scroll": 16, "key": 24, "drag": 48}


def find_ffi_lib() -> Optional[str]:
    configured = getattr(config, "AGENT_DESKTOP_LIB", None)
    if configured:
        return configured
    hits = sorted(glob.glob(os.path.join(_BASE, "vendor", "agent-desktop", "**",
                                         "agent_desktop_ffi.dll"), recursive=True))
    return hits[0] if hits else None


class FfiClient:
    """ctypes binding to agent_desktop_ffi.dll. One adapter for the process lifetime."""

    def __init__(self, lib: Any = None, lib_path: Optional[str] = None):
        if lib is None:
            path = lib_path or find_ffi_lib()
            if not path or not os.path.exists(path):
                raise A11yError("LIB_NOT_FOUND", "agent_desktop_ffi.dll not found "
                                "(set config.AGENT_DESKTOP_LIB)")
            os.environ["AGENT_DESKTOP_HOME"] = _agent_env()["AGENT_DESKTOP_HOME"]
            wipe_snapshots()
            lib = ctypes.CDLL(path)
        self._lib = lib
        self._lock = threading.Lock()
        self._closed = False
        self._declare()
        rc = lib.ad_init(ABI_MAJOR)
        if rc != 0:
            raise A11yError("ABI_MISMATCH", f"ad_init({ABI_MAJOR}) returned {rc}")
        self._adapter = lib.ad_adapter_create()
        if not self._adapter:
            raise A11yError("ADAPTER_FAILED", "ad_adapter_create returned NULL")
        self._act_checked = False

    def _declare(self) -> None:
        L = self._lib
        c_pp = ctypes.POINTER(ctypes.c_void_p)
        sigs = {
            "ad_init": ([ctypes.c_uint32], ctypes.c_int32),
            "ad_adapter_create": ([], ctypes.c_void_p),
            "ad_adapter_destroy": ([ctypes.c_void_p], None),
            "ad_snapshot": ([ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int32, ctypes.c_uint8,
                             ctypes.c_bool, ctypes.c_bool, c_pp], ctypes.c_int32),
            "ad_execute_by_ref": ([ctypes.c_void_p, ctypes.c_char_p, ctypes.c_void_p,
                                   ctypes.c_int32, c_pp], ctypes.c_int32),
            "ad_free_string": ([ctypes.c_void_p], None),
            "ad_version": ([c_pp], ctypes.c_int32),
            "ad_status": ([ctypes.c_void_p, c_pp], ctypes.c_int32),
            "ad_action_size": ([], ctypes.c_size_t),
            "ad_last_error_code": ([], ctypes.c_int32),
            "ad_last_error_message": ([], ctypes.c_char_p),
        }
        for name, (argtypes, restype) in sigs.items():
            fn = getattr(L, name, None)
            if fn is None:
                continue
            try:
                fn.argtypes, fn.restype = argtypes, restype
            except AttributeError:
                pass

    # -- plumbing ------------------------------------------------------
    def _last_error(self) -> str:
        fn = getattr(self._lib, "ad_last_error_message", None)
        try:
            msg = fn() if fn else None
            return msg.decode("utf-8", "replace") if msg else ""
        except Exception:
            return ""

    def _call(self, fn: Callable, *args) -> dict:
        """Call an `AdResult fn(..., char** out)`; parse+free the string; return the envelope."""
        out = ctypes.c_void_p()
        rc = fn(*args, ctypes.pointer(out))
        text = None
        if out.value:
            try:
                text = ctypes.string_at(out.value).decode("utf-8", "replace")
            finally:
                self._lib.ad_free_string(out.value)
        if text is None:
            raise A11yError(f"FFI_{rc}", self._last_error() or f"call failed with rc={rc}", rc)
        try:
            return json.loads(text)
        except ValueError as e:
            raise A11yError("BAD_ENVELOPE", f"invalid JSON from FFI: {e}", text[:200])

    # -- public --------------------------------------------------------
    def version(self) -> dict:
        with self._lock:
            return unwrap(self._call(self._lib.ad_version))

    def status(self) -> dict:
        with self._lock:
            return unwrap(self._call(self._lib.ad_status, self._adapter))

    def snapshot(self, app: Optional[str] = None, interactive_only: bool = True,
                 compact: bool = True, include_bounds: bool = True,
                 max_depth: Optional[int] = None, window_id: Optional[str] = None,
                 timeout_ms: Optional[int] = None) -> dict:
        # include_bounds and window_id are accepted for interface parity but ad_snapshot cannot
        # honour them (no such parameters; nor timeout_ms); callers must check whether nodes carry "bounds".
        depth = 10 if max_depth is None else max(0, min(int(max_depth), 255))
        raw_app = app.encode("utf-8") if app else None
        with self._lock:
            self._ensure_open()
            env = self._call(self._lib.ad_snapshot, self._adapter, raw_app, 0, depth,
                             bool(interactive_only), bool(compact))
        return unwrap(env)

    def _ensure_open(self) -> None:
        if self._closed:
            raise A11yError("CLOSED", "client is closed")

    def _check_action_layout(self) -> None:
        if self._act_checked:
            return
        lib_size = self._lib.ad_action_size()
        if lib_size != ctypes.sizeof(_AdAction):
            raise A11yError("ABI_MISMATCH", f"AdAction size: dll={lib_size} "
                            f"ctypes={ctypes.sizeof(_AdAction)}")
        for field, off in _ACTION_OFFSETS.items():
            if getattr(_AdAction, field).offset != off:
                raise A11yError("ABI_MISMATCH", f"AdAction.{field} offset != {off}")
        self._act_checked = True

    def act(self, ref: str, action: str, text: Optional[str] = None,
            headed: bool = False) -> dict:
        if action not in _FFI_KIND:
            raise ValueError(f"unsupported action {action!r}")
        if action in _TEXT_ACTIONS and text is None:
            raise ValueError(f"action {action!r} needs text")
        self._check_action_layout()
        act = _AdAction()                       # zero-initialised
        act.kind = _FFI_KIND[action]
        raw_text = text.encode("utf-8") if text is not None else None
        act.text = raw_text                     # keep raw_text alive across the call
        with self._lock:
            self._ensure_open()
            env = self._call(self._lib.ad_execute_by_ref, self._adapter,
                             ref.encode("utf-8"), ctypes.byref(act), 2 if headed else 0)
        return unwrap(env)

    def scroll(self, ref: str, direction: str = "down", amount: int = 3) -> dict:
        raise A11yError("NOT_SUPPORTED", "FFI client has no headless scroll")

    def close(self) -> None:
        with self._lock:
            if self._closed:
                return
            self._closed = True
            if self._adapter:
                self._lib.ad_adapter_destroy(self._adapter)
                self._adapter = None
        if os.environ.get("AGENT_DESKTOP_HOME") == state_dir():
            wipe_snapshots()


# -----------------------------------------------------------------------
# MCP transport
# -----------------------------------------------------------------------

def _npm_exe_candidates() -> list:
    """Where `npm i -g agent-desktop` puts the native Windows binary."""
    appdata = os.environ.get("APPDATA")
    if not appdata:
        return []
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    return [os.path.join(appdata, "npm", "node_modules", "agent-desktop", "bin",
                         f"agent-desktop-win32-{arch}.exe")]


_MAC_NODE_ROOTS = ("/opt/homebrew/lib/node_modules", "/usr/local/lib/node_modules")
_npm_root_cache: Optional[str] = None


def _npm_global_root() -> Optional[str]:
    """`npm root -g`, cached; None if npm is missing or fails."""
    global _npm_root_cache
    if _npm_root_cache is None:
        _npm_root_cache = ""
        npm = shutil.which("npm")
        if npm:
            try:
                out = subprocess.run([npm, "root", "-g"], capture_output=True, text=True,
                                     timeout=5).stdout.strip()
                _npm_root_cache = out
            except Exception as e:      # noqa: BLE001 - npm absent/slow: just try other places
                log.debug("npm root -g failed: %s", e)
    return _npm_root_cache or None


def _mac_exe_candidates() -> list:
    """Where `npm i -g agent-desktop` puts the native macOS binary (bin/agent-desktop-darwin-<arch>)."""
    arch = "arm64" if platform.machine().lower() in ("arm64", "aarch64") else "x64"
    roots = [r for r in (_npm_global_root(), *_MAC_NODE_ROOTS) if r]
    return [os.path.join(r, "agent-desktop", "bin", f"agent-desktop-darwin-{arch}")
            for r in roots]


def find_exe() -> Optional[str]:
    """config.AGENT_DESKTOP_EXE -> npm global install (Windows / macOS) -> PATH."""
    configured = getattr(config, "AGENT_DESKTOP_EXE", None)
    if configured:
        return configured
    if sys.platform == "win32":
        candidates = _npm_exe_candidates()
    elif sys.platform == "darwin":
        candidates = _mac_exe_candidates()
    else:
        candidates = []
    for path in candidates:
        if os.path.exists(path):
            return path
    return shutil.which("agent-desktop")


def state_dir() -> str:
    """Private agent-desktop home. Its snapshots/ hold refmaps WITH element values, so we
    keep them out of ~/.agent-desktop and wipe them on client start and close."""
    configured = getattr(config, "A11Y_STATE_DIR", None)
    return os.path.abspath(configured or os.path.join(tempfile.gettempdir(), "wisp-a11y"))


def wipe_snapshots(base: Optional[str] = None) -> bool:
    """Delete <base>/snapshots only.  Refuses an empty/root/too-shallow base path."""
    base = os.path.abspath(base or state_dir())
    parent = os.path.dirname(base)
    if not base or parent == base or os.path.dirname(parent) == parent \
            or base == os.path.abspath(os.path.expanduser("~")):
        log.warning("refusing to wipe a11y state under unsafe path %r", base)
        return False
    for leftover in ("latest_snapshot_id", "refstore.lock"):      # agent-desktop bookkeeping files
        try:
            os.remove(os.path.join(base, leftover))
        except OSError:
            pass
    target = os.path.join(base, "snapshots")
    if os.path.commonpath([base, target]) != base or not os.path.isdir(target):
        return False
    shutil.rmtree(target, ignore_errors=True)
    return True


def _agent_env() -> dict:
    base = state_dir()
    os.makedirs(base, exist_ok=True)
    return {**os.environ, "AGENT_DESKTOP_HOME": base}


def _spawn(argv: list) -> subprocess.Popen:
    flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.Popen(argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            stderr=subprocess.DEVNULL, text=True, encoding="utf-8",
                            bufsize=1, creationflags=flags, env=_agent_env())


class McpClient:
    """One long-lived `agent-desktop mcp` subprocess; MCP JSON-RPC 2.0 over stdio."""

    def __init__(self, exe: Optional[str] = None, headed: bool = False,
                 timeout: float = 30.0, popen: Optional[Callable[[list], Any]] = None):
        self._timeout = timeout
        self._headed = headed
        self._next_id = 0
        self._id_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._pending: dict = {}
        self._closed = False
        self.tools: list = []
        argv = [exe or find_exe() or ""]
        if not argv[0]:
            raise A11yError("EXE_NOT_FOUND", "agent-desktop executable not found "
                            "(set config.AGENT_DESKTOP_EXE)")
        argv.append("mcp")
        if headed:
            argv.append("--headed")
        wipe_snapshots()
        self._proc = (popen or _spawn)(argv)
        self._reader = threading.Thread(target=self._read_loop, name="a11y-mcp-reader",
                                        daemon=True)
        self._reader.start()
        try:
            self._request("initialize", {"protocolVersion": "2025-03-26", "capabilities": {},
                                         "clientInfo": {"name": "wisp", "version": "0"}})
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"})
            listing = self._request("tools/list", {})
            self.tools = listing.get("tools", []) if isinstance(listing, dict) else []
        except Exception:
            self.close()
            raise

    # -- plumbing ------------------------------------------------------
    def _send(self, obj: dict) -> None:
        line = json.dumps(obj, separators=(",", ":")) + "\n"
        with self._write_lock:
            self._proc.stdin.write(line)
            self._proc.stdin.flush()

    def _read_loop(self) -> None:
        try:
            while True:
                line = self._proc.stdout.readline()
                if not line:
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                slot = self._pending.get(msg.get("id")) if isinstance(msg, dict) else None
                if slot is not None:
                    slot["msg"] = msg
                    slot["event"].set()
        except Exception as e:      # pipe closed under us
            log.debug("a11y mcp reader ended: %s", e)
        finally:
            for slot in list(self._pending.values()):
                slot.setdefault("msg", None)
                slot["event"].set()

    def _request(self, method: str, params: dict, timeout: Optional[float] = None) -> Any:
        if self._closed:
            raise A11yError("CLOSED", "client is closed")
        with self._id_lock:
            self._next_id += 1
            rid = self._next_id
        slot = {"event": threading.Event()}
        self._pending[rid] = slot
        try:
            try:
                self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            except (OSError, ValueError) as e:
                raise A11yError("TRANSPORT_CLOSED", f"write failed: {e}")
            if not slot["event"].wait(timeout or self._timeout):
                raise A11yError("TIMEOUT", f"{method} timed out after {timeout or self._timeout}s")
            msg = slot.get("msg")
            if msg is None:
                raise A11yError("TRANSPORT_CLOSED", "agent-desktop mcp server exited")
            if "error" in msg:
                e = msg["error"] or {}
                raise A11yError("RPC_ERROR", e.get("message", ""), e)
            return msg.get("result")
        finally:
            self._pending.pop(rid, None)

    # -- public --------------------------------------------------------
    def call_tool(self, name: str, arguments: Optional[dict] = None,
                  timeout: Optional[float] = None) -> dict:
        """tools/call -> parsed envelope `data`; raises A11yError on failure."""
        res = self._request("tools/call", {"name": name, "arguments": arguments or {}}, timeout)
        res = res or {}
        env = res.get("structuredContent")
        if env is None:
            text = "".join(c.get("text", "") for c in res.get("content", [])
                           if isinstance(c, dict))
            try:
                env = json.loads(text)
            except ValueError:
                raise A11yError("MCP_ERROR" if res.get("isError") else "BAD_ENVELOPE",
                                text[:300], res)
        return unwrap(env)

    def snapshot(self, app: Optional[str] = None, interactive_only: bool = True,
                 compact: bool = True, include_bounds: bool = True,
                 max_depth: Optional[int] = None, window_id: Optional[str] = None,
                 timeout_ms: Optional[int] = None) -> dict:
        args: dict = {"interactive_only": bool(interactive_only), "compact": bool(compact),
                      "include_bounds": bool(include_bounds)}
        if window_id:           # an exact window beats a (possibly ambiguous) app name
            args["window_id"] = window_id
        elif app:
            args["app"] = app
        if max_depth is not None:
            args["max_depth"] = int(max_depth)
        if timeout_ms:          # observation deadline (default 3000): Chromium pages need longer
            args["timeout_ms"] = int(timeout_ms)
        return self.call_tool("desktop_snapshot", args,
                              timeout=max(self._timeout, timeout_ms / 1000.0 + 5) if timeout_ms else None)

    def act(self, ref: str, action: str, text: Optional[str] = None,
            headed: bool = False) -> dict:
        if action not in _MCP_TOOL:
            raise ValueError(f"unsupported action {action!r}")
        if headed and not self._headed:
            raise A11yError("HEADED_UNAVAILABLE",
                            "headed is a server-start flag; construct McpClient(headed=True)")
        tool, text_arg = _MCP_TOOL[action]
        args: dict = {"ref_id": ref}
        if text_arg:
            if text is None:
                raise ValueError(f"action {action!r} needs text")
            args[text_arg] = text
        return self.call_tool(tool, args)

    def scroll(self, ref: str, direction: str = "down", amount: int = 3) -> dict:
        """Headless scroll of the container behind `ref` (desktop_scroll)."""
        return self.call_tool("desktop_scroll", {"ref_id": ref, "direction": direction,
                                                 "amount": int(amount)})

    def close(self) -> None:
        already = self._closed
        self._closed = True
        try:
            if not already:
                self._shutdown_proc()
        finally:
            wipe_snapshots()      # always, even if the subprocess already died

    def _shutdown_proc(self) -> None:
        proc = self._proc
        try:
            proc.stdin.close()
        except Exception:
            pass
        try:
            proc.wait(timeout=2)
        except Exception:
            try:
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                try:
                    proc.kill()
                except Exception:
                    pass
        for slot in list(self._pending.values()):
            slot.setdefault("msg", None)
            slot["event"].set()


# -----------------------------------------------------------------------
# Factory
# -----------------------------------------------------------------------

def make_client(transport: Optional[str] = None) -> A11yClient:
    """Build a client per config.A11Y_TRANSPORT ("auto" | "ffi" | "mcp").

    auto = MCP: it is the only transport whose snapshot has refs AND bounds (the FFI
    snapshot has no include-bounds parameter).  If the exe is missing, falls back to FFI
    (refs only; callers must handle bounds=None)."""
    mode = (transport or getattr(config, "A11Y_TRANSPORT", "auto") or "auto").lower()
    if sys.platform == "darwin" and mode in ("auto", "ffi") and not getattr(config, "AGENT_DESKTOP_LIB", None):
        mode = "mcp"            # the FFI client is Windows-only unless a dylib path is configured
    if mode == "ffi":
        return FfiClient()
    if mode == "mcp":
        return McpClient()
    if mode != "auto":
        raise ValueError(f"unknown A11Y_TRANSPORT {mode!r}")
    if find_exe() and os.path.exists(find_exe()):
        return McpClient()
    log.warning("agent-desktop exe not found; falling back to FFI (no element bounds)")
    return FfiClient()
