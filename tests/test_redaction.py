"""Secret redaction, sensitive-file hiding, overwrite/sensitive guards, a11y wipe on exit. Synthetic secrets only."""
import types

import pytest

import config
from a11y import tree as T
from a11y.tree import from_agent_desktop, from_uia_rows, to_rows
from executor import guards

HEX = "0123456789abcdef" * 4
SECRETS = {
    "openrouter": "sk-or-v1-" + HEX,
    "github": "ghp_" + "A1b2C3d4E5" * 3,
    "aws": "AKIA" + "ABCDEFGH12345678",
    "jwt": "eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abcdefghijk1234567",
    "slack": "xoxb-1234567890-abcdefghij",
    "google": "AIza" + "x" * 35,
}
ENV_TEXT = (f"OPENROUTER_API_KEY={SECRETS['openrouter']}\nGITHUB={SECRETS['github']}\n"
            f"AWS_KEY={SECRETS['aws']}\nJWT={SECRETS['jwt']}\nSLACK={SECRETS['slack']}\n"
            f"G={SECRETS['google']}\npassword: hunter2hunter2\n")
PEM = "-----BEGIN RSA PRIVATE KEY-----\nMIIEabc\n-----END RSA PRIVATE KEY-----"


def node(i, role, name, value=None, states=None):
    d = {"ref_id": f"@s1:e{i}", "role": role, "name": name,
         "bounds": {"x": 0, "y": i * 20, "width": 50, "height": 10}}
    if value is not None:
        d["value"] = value
    if states:
        d["states"] = states
    return d


def snap(nodes, title="Untitled - Notepad"):
    return from_agent_desktop({"app": "Notepad.exe", "window": {"title": title}, "snapshot_id": "s1",
                               "tree": {"role": "window", "children": nodes}})


def _no_secret(text):
    for k, v in SECRETS.items():
        assert v not in text, k
    assert HEX not in text and "hunter2hunter2" not in text and "MIIEabc" not in text


@pytest.mark.parametrize("val", list(SECRETS.values()) + [ENV_TEXT, PEM])
def test_redact_everything(val):
    _no_secret(T.redact(val))


def test_redact_keeps_key_name_and_plain_text():
    assert T.redact("api_key=abcdef") == "api_key=[redacted]"
    assert T.redact("Hello world, file 12.txt") == "Hello world, file 12.txt"
    assert T.redact(PEM) == "[redacted]"
    assert T.redact(None) is None


def test_rows_find_label_are_redacted_in_value_and_name():
    s = snap([node(1, "textfield", "Text editor", ENV_TEXT, ["focused"]),
              node(2, "button", f"token = {SECRETS['github']}"),
              node(3, "textfield", "Note", SECRETS["openrouter"])])
    s2 = from_uia_rows([{"type": "Edit", "name": "n", "value": ENV_TEXT, "left": 0, "top": 0,
                         "right": 5, "bottom": 5}])
    for sn in (s, s2):
        out = to_rows(sn)
        _no_secret(out)
        for e in sn.elements:
            _no_secret(e.label())
        for needle in ("sk-or", "ghp_", "AKIA", "OPENROUTER"):
            for e in sn.find(needle):
                _no_secret(T.row_text(e))
    assert not s.sensitive


@pytest.mark.parametrize("title", ["*.env - Notepad", ".env \u2013 Notepad", "C:\\x\\id_rsa - Notepad",
                                   "server.pem - Notepad", "secrets.json - Notepad", "db.kdbx",
                                   ".env.local - Notepad"])
def test_sensitive_title_hides_values(title):
    s = snap([node(1, "textfield", "Text editor", "just some text"), node(2, "button", "Save")], title)
    assert s.sensitive
    assert s.elements[0].value is None
    out = to_rows(s)
    assert "values hidden: sensitive file open" in out and "just some text" not in out


def test_sensitive_selected_tab_and_non_sensitive():
    s = snap([node(1, "tab", ".env", states=["selected"]), node(2, "textfield", "Text editor", "abc")])
    assert s.sensitive and s.elements[1].value is None
    assert not snap([node(1, "tab", ".env"), node(2, "textfield", "Text editor", "abc")]).sensitive
    assert not snap([node(1, "textfield", "x", "abc")], "environment.txt - Notepad").sensitive


def test_overwrite_guard():
    el = types.SimpleNamespace(id="e1", value="old text")
    empty = types.SimpleNamespace(id="e1", value=None)
    assert guards.overwrite_refusal(el, "set_value", "type hello").startswith(
        "refused: e1 already has text; set_value would replace it. Use type_into")
    assert guards.overwrite_refusal(el, "set_value", "Replace the text with hello") is None
    assert guards.overwrite_refusal(el, "set_value", "open Settings") is not None
    assert guards.overwrite_refusal(el, "type", "type hello") is None
    assert guards.overwrite_refusal(empty, "set_value", "type hello") is None


def test_sensitive_guard():
    s = snap([node(1, "textfield", "Text editor", "x")], "*.env - Notepad")
    msg = guards.sensitive_refusal(s, "Open Notepad and type hi")
    assert msg and "sensitive file" in msg and "open_app" in msg
    assert guards.sensitive_refusal(s, "edit my .env file") is None
    assert guards.sensitive_refusal(snap([node(1, "textfield", "t", "x")]), "x") is None
    assert guards.sensitive_refusal(None, "x") is None


def test_runner_refuses_in_sensitive_snapshot(monkeypatch):
    from unittest.mock import MagicMock
    from executor import runner as rm
    monkeypatch.setattr(rm.tts, "speak", lambda *a, **k: None)
    r = rm.AgentRunner(MagicMock(), MagicMock(), MagicMock(), 100, 100)
    r._task = "type hi"
    r._observer = types.SimpleNamespace(
        snapshot=snap([node(1, "textfield", "Text editor", "x")], "*.env - Notepad"),
        element=lambda i: None, target_point=lambda i: (1, 1), label=lambda i: None)
    for name, args in (("type_text", {"text": "hi"}),
                       ("click_element", {"id": "e1", "target": "Text editor"})):
        res = r._handle_tool(name, args, lambda m: None)
        assert res["ok"] is False and "sensitive file" in res["error"]


def test_debug_model_input_log(monkeypatch, tmp_path):
    from executor import observer as ob
    monkeypatch.setattr(ob.os if hasattr(ob, "os") else __import__("os"), "makedirs",
                        lambda *a, **k: None, raising=False)
    monkeypatch.setattr(config, "DEBUG_LOG_MODEL_INPUT", False, raising=False)
    ob._debug_log_input("x")        # off: must not raise or write


def test_close_a11y_wipes_even_without_provider(monkeypatch):
    from bench import run_bench as rb
    import a11y.client as c, a11y.provider as p
    calls = []
    monkeypatch.setattr(p, "reset_provider", lambda: calls.append("reset"))
    monkeypatch.setattr(c, "wipe_snapshots", lambda *a, **k: calls.append("wipe"))
    rb.close_a11y()
    assert calls == ["reset", "wipe"]


def test_show_ui_path_closes_a11y(monkeypatch):
    """Worker finally -> close_a11y runs even when the work raises."""
    import sys
    from bench import run_bench as rb
    closed = []
    monkeypatch.setattr(rb, "close_a11y", lambda: closed.append(1))

    class Ov:
        app = window = None
        def wait_ready(self): pass
        def run_on_main(self, f): pass
        def start(self): self.t.join()
        def stop(self): closed.append("stop")
    ov = Ov()
    fake_mods = {"ui.overlay": types.SimpleNamespace(Overlay=lambda: ov),
                 "ui.cursor": types.SimpleNamespace(AssistantCursor=lambda o: 1),
                 "ui.loading": types.SimpleNamespace(LoadingSpinner=lambda o: 2)}
    for k, v in fake_mods.items():
        monkeypatch.setitem(sys.modules, k, v)
    import threading
    real = threading.Thread
    def mk(*a, **k):
        t = real(*a, **k); ov.t = t; return t
    monkeypatch.setattr(threading, "Thread", mk)
    def boom():
        raise RuntimeError("x")
    with pytest.raises(RuntimeError):
        rb._run_with_ui(types.SimpleNamespace(), boom)
    assert closed == [1, "stop"]


def test_mcp_close_wipes_even_if_process_dead(monkeypatch):
    import a11y.client as c
    wiped = []
    monkeypatch.setattr(c, "wipe_snapshots", lambda *a, **k: wiped.append(1))
    cl = c.McpClient.__new__(c.McpClient)
    cl._closed = True
    cl._proc = None
    cl._pending = {}
    cl.close()
    assert wiped == [1]
    cl._closed = False                     # proc is None: shutdown errors are swallowed, wipe still runs
    cl.close()
    assert wiped == [1, 1]


def test_notepad_cleanup_warns_on_unsaved_restored_tab(capsys):
    from bench import tasks as TT
    np = TT.NotepadTask(pids_fn=lambda: set(), texts_fn=lambda: [], terminate_fn=lambda p: None,
                        titles_fn=lambda: ["*.env - Notepad", "*Untitled - Notepad", "notes.txt - Notepad"])
    np.pids_before = set()
    np.cleanup()
    out = capsys.readouterr().out
    assert "WARNING" in out and ".env" in out and "notes.txt" not in out and "Untitled" not in out


def test_logs_gitignored():
    import pathlib
    gi = (pathlib.Path(__file__).parent.parent / ".gitignore").read_text()
    assert "logs/" in gi
