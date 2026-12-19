"""Offline tests for a11y.client — fake ctypes lib and fake MCP subprocess only."""
import ctypes
import json
import queue
import threading

import pytest

import config
from a11y import client as c
from a11y.client import A11yError, FfiClient, McpClient, iter_refs


# ---------------------------------------------------------------- FFI fake

class FakeLib:
    def __init__(self, init_rc=0, responses=None, null_out=False):
        self.init_rc = init_rc
        self.responses = list(responses or [])
        self.null_out = null_out
        self.bufs = {}
        self.freed = []
        self.destroyed = []
        self.calls = []
        self.last_action = None
        self.size = ctypes.sizeof(c._AdAction)

    def ad_init(self, major):
        self.calls.append(("init", major))
        return self.init_rc

    def ad_adapter_create(self):
        return 0x1234

    def ad_adapter_destroy(self, a):
        self.destroyed.append(a)

    def ad_action_size(self):
        return self.size

    def ad_last_error_message(self):
        return b"boom"

    def _emit(self, out):
        if self.null_out:
            return -10
        buf = ctypes.create_string_buffer(json.dumps(self.responses.pop(0)).encode())
        self.bufs[ctypes.addressof(buf)] = buf
        out.contents.value = ctypes.addressof(buf)
        return 0

    def ad_snapshot(self, adapter, app, surface, depth, io, compact, out):
        self.calls.append(("snapshot", app, surface, depth, io, compact))
        return self._emit(out)

    def ad_execute_by_ref(self, adapter, ref, action, policy, out):
        a = ctypes.cast(action, ctypes.POINTER(c._AdAction)).contents
        self.last_action = (ref, a.kind, a.text, policy)
        return self._emit(out)

    def ad_version(self, out):
        return self._emit(out)

    def ad_free_string(self, p):
        self.freed.append(p)


def _ok(data):
    return {"version": "2.7", "ok": True, "command": "x", "data": data}


TREE = {"snapshot_id": "s1", "ref_count": 2, "tree": {"role": "window", "children": [
    {"role": "button", "name": "OK", "ref_id": "@s1:e1",
     "bounds": {"x": 1, "y": 2, "width": 3, "height": 4}},
    {"role": "group", "children": [{"role": "edit", "name": "Q", "ref_id": "@s1:e2"}]}]}}


def test_ffi_init_mismatch_raises():
    with pytest.raises(A11yError) as e:
        FfiClient(lib=FakeLib(init_rc=-10))
    assert e.value.code == "ABI_MISMATCH"


def test_ffi_init_called_with_abi_7_once():
    lib = FakeLib()
    FfiClient(lib=lib)
    assert [x for x in lib.calls if x[0] == "init"] == [("init", 7)]


def test_ffi_snapshot_parses_and_frees_once():
    lib = FakeLib(responses=[_ok(TREE)])
    cl = FfiClient(lib=lib)
    data = cl.snapshot(app="Notepad.exe", max_depth=4)
    assert data["snapshot_id"] == "s1"
    assert lib.calls[-1] == ("snapshot", b"Notepad.exe", 0, 4, True, True)
    assert len(lib.freed) == 1
    rows = list(iter_refs(data))
    assert [r["ref"] for r in rows] == ["@s1:e1", "@s1:e2"]
    assert rows[0]["bounds"]["width"] == 3 and rows[1]["bounds"] is None


def test_ffi_error_envelope_raises_with_code_and_frees():
    err = {"ok": False, "command": "snapshot",
           "error": {"code": "STALE_REF", "message": "gone", "suggestion": "resnap"}}
    lib = FakeLib(responses=[err])
    cl = FfiClient(lib=lib)
    with pytest.raises(A11yError) as e:
        cl.snapshot()
    assert e.value.code == "STALE_REF" and e.value.message == "gone"
    assert e.value.details["suggestion"] == "resnap"
    assert len(lib.freed) == 1


def test_ffi_null_out_raises_without_free():
    lib = FakeLib(null_out=True)
    cl = FfiClient(lib=lib)
    with pytest.raises(A11yError) as e:
        cl.snapshot()
    assert e.value.code == "FFI_-10" and "boom" in e.value.message
    assert lib.freed == []


def test_ffi_act_builds_action_and_policy():
    lib = FakeLib(responses=[_ok({"action": "type"}), _ok({}), _ok({})])
    cl = FfiClient(lib=lib)
    cl.act("@s1:e2", "type", text="hi")
    assert lib.last_action == (b"@s1:e2", 17, b"hi", 0)
    cl.act("@s1:e1", "click", headed=True)
    assert lib.last_action == (b"@s1:e1", 0, None, 2)
    assert len(lib.freed) == 2


def test_ffi_act_rejects_layout_mismatch_and_bad_args():
    lib = FakeLib(responses=[_ok({})])
    lib.size = 104
    cl = FfiClient(lib=lib)
    with pytest.raises(A11yError) as e:
        cl.act("@s1:e1", "click")
    assert e.value.code == "ABI_MISMATCH"
    lib.size = ctypes.sizeof(c._AdAction)
    with pytest.raises(ValueError):
        cl.act("@s1:e1", "type")          # text required
    with pytest.raises(ValueError):
        cl.act("@s1:e1", "nope")


def test_action_struct_matches_header_layout():
    assert ctypes.sizeof(c._AdAction) == 96
    assert ctypes.sizeof(c._AdDragParams) == 48
    for f, off in c._ACTION_OFFSETS.items():
        assert getattr(c._AdAction, f).offset == off


def test_ffi_close_destroys_once_and_blocks_further_use():
    lib = FakeLib(responses=[_ok(TREE)])
    cl = FfiClient(lib=lib)
    cl.close()
    cl.close()
    assert lib.destroyed == [0x1234]
    with pytest.raises(A11yError) as e:
        cl.snapshot()
    assert e.value.code == "CLOSED"


# ---------------------------------------------------------------- MCP fake

class FakeStdout:
    def __init__(self):
        self.q = queue.Queue()

    def readline(self):
        return self.q.get()


class FakeStdin:
    def __init__(self, proc):
        self.proc = proc
        self.closed = False

    def write(self, s):
        if self.closed:
            raise ValueError("closed")
        for line in s.splitlines():
            self.proc.on_line(json.loads(line))

    def flush(self):
        pass

    def close(self):
        self.closed = True
        self.proc.stdout.q.put("")      # EOF


class FakeProc:
    def __init__(self, tool_handler=None, silent_tools=False):
        self.stdout = FakeStdout()
        self.stdin = FakeStdin(self)
        self.sent = []
        self.tool_handler = tool_handler or (lambda name, args: _env_result(_ok({"n": name})))
        self.silent_tools = silent_tools
        self.terminated = False
        self.exited = threading.Event()

    def on_line(self, msg):
        self.sent.append(msg)
        if "id" not in msg:
            return
        m, rid = msg["method"], msg["id"]
        if m == "initialize":
            res = {"serverInfo": {"name": "agent-desktop"}, "capabilities": {"tools": {}}}
        elif m == "tools/list":
            res = {"tools": [{"name": "desktop_snapshot"}, {"name": "desktop_click"}]}
        elif m == "tools/call":
            if self.silent_tools:
                return
            res = self.tool_handler(msg["params"]["name"], msg["params"]["arguments"])
        else:
            res = {}
        self.stdout.q.put(json.dumps({"jsonrpc": "2.0", "id": rid, "result": res}) + "\n")

    def wait(self, timeout=None):
        if not self.stdin.closed and not self.terminated:
            raise TimeoutError
        return 0

    def terminate(self):
        self.terminated = True
        self.stdout.q.put("")

    def kill(self):
        self.terminated = True


def _env_result(env):
    return {"structuredContent": env,
            "content": [{"type": "text", "text": json.dumps(env)}], "isError": False}


def _mk(proc, **kw):
    return McpClient(exe="fake.exe", popen=lambda argv: proc, **kw)


def test_mcp_handshake_order_and_tool_list():
    p = FakeProc()
    cl = _mk(p)
    methods = [m["method"] for m in p.sent]
    assert methods == ["initialize", "notifications/initialized", "tools/list"]
    assert [t["name"] for t in cl.tools] == ["desktop_snapshot", "desktop_click"]
    cl.close()


def test_mcp_snapshot_round_trip_requests_bounds():
    seen = {}

    def handler(name, args):
        seen.update(name=name, args=args)
        return _env_result(_ok(TREE))

    p = FakeProc(handler)
    cl = _mk(p)
    data = cl.snapshot(app="Settings", max_depth=5)
    assert seen["name"] == "desktop_snapshot"
    assert seen["args"] == {"interactive_only": True, "compact": True, "include_bounds": True,
                            "app": "Settings", "max_depth": 5}
    assert data["snapshot_id"] == "s1"
    cl.close()


def test_mcp_act_maps_tools_and_args():
    calls = []
    p = FakeProc(lambda n, a: calls.append((n, a)) or _env_result(_ok({})))
    cl = _mk(p)
    cl.act("@s:e1", "click")
    cl.act("@s:e2", "set_value", text="v")
    cl.act("@s:e3", "type", text="t")
    assert calls == [("desktop_click", {"ref_id": "@s:e1"}),
                     ("desktop_set_value", {"ref_id": "@s:e2", "value": "v"}),
                     ("desktop_type", {"ref_id": "@s:e3", "text": "t"})]
    with pytest.raises(A11yError) as e:
        cl.act("@s:e1", "click", headed=True)
    assert e.value.code == "HEADED_UNAVAILABLE"
    cl.close()


def test_mcp_error_envelope_raises_a11y_error():
    env = {"ok": False, "error": {"code": "STALE_REF", "message": "old"}}
    p = FakeProc(lambda n, a: _env_result(env))
    cl = _mk(p)
    with pytest.raises(A11yError) as e:
        cl.act("@s:e1", "click")
    assert e.value.code == "STALE_REF"
    cl.close()


def test_mcp_text_only_result_is_parsed_and_plain_text_rejection_errors():
    env = _ok({"x": 1})
    p = FakeProc(lambda n, a: {"content": [{"type": "text", "text": json.dumps(env)}]})
    cl = _mk(p)
    assert cl.call_tool("desktop_status") == {"x": 1}
    p.tool_handler = lambda n, a: {"isError": True,
                                   "content": [{"type": "text", "text": "bad args"}]}
    with pytest.raises(A11yError) as e:
        cl.call_tool("desktop_click")
    assert e.value.code == "MCP_ERROR"
    cl.close()


def test_mcp_call_timeout():
    p = FakeProc(silent_tools=True)
    cl = _mk(p)
    with pytest.raises(A11yError) as e:
        cl.call_tool("desktop_snapshot", timeout=0.1)
    assert e.value.code == "TIMEOUT"
    assert cl._pending == {}
    cl.close()


def test_mcp_close_terminates_and_fails_further_calls():
    p = FakeProc()
    cl = _mk(p)
    cl.close()
    cl.close()
    assert p.stdin.closed
    with pytest.raises(A11yError) as e:
        cl.snapshot()
    assert e.value.code == "CLOSED"


def test_mcp_close_terminates_stubborn_process():
    p = FakeProc()
    p.wait = lambda timeout=None: (_ for _ in ()).throw(TimeoutError()) if not p.terminated else 0
    cl = _mk(p)
    cl.close()
    assert p.terminated


def test_mcp_server_exit_fails_pending_call():
    p = FakeProc(silent_tools=True)
    cl = _mk(p, timeout=5)
    threading.Timer(0.1, lambda: p.stdout.q.put("")).start()
    with pytest.raises(A11yError) as e:
        cl.call_tool("desktop_snapshot")
    assert e.value.code == "TRANSPORT_CLOSED"


def test_mcp_headed_flag_in_argv():
    seen = {}
    p = FakeProc()
    McpClient(exe="x.exe", headed=True, popen=lambda argv: seen.setdefault("a", argv) and p)
    assert seen["a"] == ["x.exe", "mcp", "--headed"]


# ---------------------------------------------------------------- factory

def test_make_client_modes(monkeypatch):
    made = []
    monkeypatch.setattr(c, "FfiClient", lambda: made.append("ffi") or "F")
    monkeypatch.setattr(c, "McpClient", lambda: made.append("mcp") or "M")
    monkeypatch.setattr(c, "find_exe", lambda: __file__)
    assert c.make_client("ffi") == "F"
    assert c.make_client("mcp") == "M"
    monkeypatch.setattr(config, "A11Y_TRANSPORT", "auto")
    assert c.make_client() == "M"
    monkeypatch.setattr(c, "find_exe", lambda: None)
    assert c.make_client() == "F"
    with pytest.raises(ValueError):
        c.make_client("bogus")


def test_config_defaults(monkeypatch):
    monkeypatch.undo()                 # conftest forces A11Y_BACKEND="off"; check the real default
    assert config.A11Y_TRANSPORT == "auto"
    assert config.AGENT_DESKTOP_LIB is None and config.AGENT_DESKTOP_EXE is None
    assert config.A11Y_BACKEND == "agent_desktop"


def test_find_exe_resolution_order(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "AGENT_DESKTOP_EXE", "C:/custom/ad.exe")
    assert c.find_exe() == "C:/custom/ad.exe"
    monkeypatch.setattr(config, "AGENT_DESKTOP_EXE", None)
    monkeypatch.setattr(c.sys, "platform", "win32")
    monkeypatch.setenv("APPDATA", str(tmp_path))
    monkeypatch.setattr(c.platform, "machine", lambda: "AMD64")
    exe = tmp_path / "npm" / "node_modules" / "agent-desktop" / "bin" / "agent-desktop-win32-x64.exe"
    exe.parent.mkdir(parents=True)
    exe.write_text("")
    assert c.find_exe() == str(exe)
    # arm64 machine looks for the arm64 binary, which is missing -> PATH lookup
    monkeypatch.setattr(c.platform, "machine", lambda: "ARM64")
    monkeypatch.setattr(c.shutil, "which", lambda n: "/usr/bin/agent-desktop")
    assert c.find_exe() == "/usr/bin/agent-desktop"
    monkeypatch.setattr(c.sys, "platform", "darwin")
    monkeypatch.setattr(c, "_npm_global_root", lambda: None)       # a real Mac may have it installed
    monkeypatch.setattr(c, "_MAC_NODE_ROOTS", ())
    monkeypatch.setattr(c.shutil, "which", lambda n: None)
    assert c.find_exe() is None
    assert not hasattr(c, "DEFAULT_EXE")


# ---------------------------------------------------------------- state dir

def test_state_dir_default_and_configured(monkeypatch, tmp_path):
    import tempfile, os
    monkeypatch.setattr(config, "A11Y_STATE_DIR", None)
    assert c.state_dir() == os.path.abspath(os.path.join(tempfile.gettempdir(), "wisp-a11y"))
    monkeypatch.setattr(config, "A11Y_STATE_DIR", str(tmp_path / "s"))
    assert c.state_dir() == str(tmp_path / "s")


def test_wipe_snapshots_only_removes_snapshots_dir(tmp_path):
    base = tmp_path / "a" / "state"
    (base / "snapshots" / "x").mkdir(parents=True)
    (base / "snapshots" / "x" / "refmap.json").write_text("{}")
    (base / "keep.txt").write_text("k")
    assert c.wipe_snapshots(str(base)) is True
    assert not (base / "snapshots").exists() and (base / "keep.txt").exists()
    assert c.wipe_snapshots(str(base)) is False          # nothing left to remove


def test_wipe_snapshots_refuses_unsafe_paths(monkeypatch, tmp_path):
    import os
    monkeypatch.setattr(c.shutil, "rmtree", lambda *a, **k: pytest.fail("must not delete"))
    root = os.path.abspath(os.sep)
    assert c.wipe_snapshots(root) is False
    assert c.wipe_snapshots(os.path.join(root, "top")) is False
    assert c.wipe_snapshots(os.path.expanduser("~")) is False


def test_mcp_wipes_on_start_and_close_and_sets_env(monkeypatch, tmp_path):
    base = tmp_path / "a" / "state"
    snaps = base / "snapshots"
    snaps.mkdir(parents=True)
    (snaps / "old.json").write_text("secret")
    monkeypatch.setattr(config, "A11Y_STATE_DIR", str(base))
    p = FakeProc()
    cl = _mk(p)
    assert not snaps.exists()                  # wiped on start
    snaps.mkdir()
    (snaps / "new.json").write_text("secret")
    cl.close()
    assert not snaps.exists()                  # wiped on close
    assert c._agent_env()["AGENT_DESKTOP_HOME"] == str(base)


def test_ffi_sets_env_and_wipes(monkeypatch, tmp_path):
    base = tmp_path / "a" / "state"
    monkeypatch.setattr(config, "A11Y_STATE_DIR", str(base))
    monkeypatch.setattr(c, "find_ffi_lib", lambda: __file__)
    monkeypatch.delenv("AGENT_DESKTOP_HOME", raising=False)
    lib = FakeLib()
    monkeypatch.setattr(c.ctypes, "CDLL", lambda path: lib)
    cl = FfiClient()
    assert c.os.environ["AGENT_DESKTOP_HOME"] == str(base)
    (base / "snapshots").mkdir(parents=True, exist_ok=True)
    cl.close()
    assert not (base / "snapshots").exists()
    monkeypatch.delenv("AGENT_DESKTOP_HOME", raising=False)
