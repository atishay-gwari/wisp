import json

import pytest

from ai import history, llm, prompts
from tests.test_agent_loop import Rec, ctx, reply, setup, tc  # noqa: F401  (fixtures)

PLACEHOLDER = "[older element list removed — use the latest list]"


class FakeObserver:
    def __init__(self, texts=("e1 button \"OK\"",), images=None):
        self.texts = list(texts)
        self.images = list(images or [])
        self.calls = []
        self.settles = []
        self.kwargs = []

    def observe(self, app_hint=None, image_b64=None, settle=False, is_cancelled=None, **kw):
        self.calls.append((app_hint, image_b64))
        self.settles.append(settle)
        self.kwargs.append(kw)
        i = len(self.calls) - 1
        text = self.texts[min(i, len(self.texts) - 1)]
        img = self.images[i] if i < len(self.images) else None
        if img == "PASSED":
            img = image_b64
        return {"text": text, "image_b64": img, "image_size": (1024, 576) if img else None,
                "snapshot": None}


def parts(msg):
    if not isinstance(msg, dict):
        return []
    c = msg["content"]
    return c if isinstance(c, list) else [{"type": "text", "text": c}]


def text_of(msg):
    return "\n".join(p["text"] for p in parts(msg) if p["type"] == "text")


def has_image(msg):
    return any(p["type"] == "image_url" for p in parts(msg))


def first_user(client):
    return client.calls[0]["messages"][1]


def test_first_message_has_rows_and_no_image(setup, ctx):
    client = setup([reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx, observer=FakeObserver(['e1 button "OK"']))
    m = first_user(client)
    assert "On-screen elements (act on them by id):" in text_of(m)
    assert 'e1 button "OK"' in text_of(m)
    assert "Task: open it" in text_of(m)
    assert not has_image(m)


def test_first_message_image_when_observer_needs_it(setup, ctx):
    client = setup([reply([tc("done", {"summary": "s"})])])
    obs = FakeObserver(images=["PASSED"])
    Rec().run(ctx, observer=obs)
    m = first_user(client)
    assert has_image(m)
    assert obs.calls[0] == ("notepad.exe", "B64IMG")
    assert "Screenshot: 1024x576 px (image coordinates)" in text_of(m)


def test_click_element_reaches_runner_without_coord_conversion(setup, ctx):
    setup([reply([tc("click_element", {"id": "e3", "reason": "btn"})]),
           reply([tc("done", {"summary": "s"})])])
    rec = Rec()
    rec.run(ctx, observer=FakeObserver())
    assert rec.tools[0] == ("click_element", {"id": "e3", "reason": "btn"})


def test_ui_turn_appends_one_list_and_expires_older(setup, ctx):
    client = setup([
        reply([tc("click_element", {"id": "e1", "reason": "r"}, id="a")]),
        reply([tc("toggle_element", {"id": "e2", "reason": "r"}, id="b")]),
        reply([tc("done", {"summary": "s"})]),
    ])
    obs = FakeObserver(["list0", "list1", "list2"])
    Rec().run(ctx, observer=obs)
    assert len(obs.calls) == 3          # initial + one per UI-changing turn
    msgs = client.calls[2]["messages"]
    users = [m for m in msgs if isinstance(m, dict) and m.get("role") == "user"]
    live = [m for m in users if "Elements now:" in text_of(m)]
    expired = [m for m in users if text_of(m) == PLACEHOLDER]
    assert len(live) == 1 and "list2" in text_of(live[0])
    assert len(expired) == 1
    assert not any("list1" in text_of(m) for m in users)
    first = text_of(msgs[1])
    assert "Task: open it" in first and PLACEHOLDER in first and "list0" not in first


def test_older_list_image_dropped(setup, ctx):
    client = setup([
        reply([tc("click_element", {"id": "e1", "reason": "r"})]),
        reply([tc("click_element", {"id": "e1", "reason": "r"})]),
        reply([tc("done", {"summary": "s"})]),
    ])
    obs = FakeObserver(["l0", "l1", "l2"], images=[None, "IMG1", None])
    Rec().run(ctx, observer=obs)
    mid = client.calls[1]["messages"]
    assert any(has_image(m) for m in mid)
    last = client.calls[2]["messages"]
    assert not any(has_image(m) for m in last)


def test_find_elements_does_not_observe(setup, ctx):
    client = setup([
        reply([tc("find_elements", {"text": "x"})]),
        reply([tc("done", {"summary": "s"})]),
    ])
    obs = FakeObserver()
    Rec().run(ctx, observer=obs)
    assert len(obs.calls) == 1
    assert not any("Elements now:" in text_of(m) for m in client.calls[1]["messages"]
                   if isinstance(m, dict) and m.get("role") == "user")


def test_refresh_elements_observes_once(setup, ctx):
    client = setup([
        reply([tc("refresh_elements", {})]),
        reply([tc("done", {"summary": "s"})]),
    ])
    obs = FakeObserver(["l0", "fresh"])
    Rec().run(ctx, observer=obs)
    assert len(obs.calls) == 2
    last = client.calls[1]["messages"][-1]
    assert text_of(last) == "Elements now:\nfresh"


def test_mixed_turn_observes_once(setup, ctx):
    setup([
        reply([tc("find_elements", {"text": "x"}, id="a"),
               tc("click_element", {"id": "e1", "reason": "r"}, id="b")]),
        reply([tc("done", {"summary": "s"})]),
    ])
    obs = FakeObserver()
    Rec().run(ctx, observer=obs)
    assert len(obs.calls) == 2


def names(call):
    return [t["function"]["name"] for t in call["tools"]]


def test_tools_in_element_mode(setup, ctx):
    client = setup([reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx, observer=FakeObserver())
    n = names(client.calls[0])
    for t in llm.ELEMENT_TOOLS:
        assert t["function"]["name"] in n
    assert "get_ui_controls" not in n
    assert {"screenshot", "click", "type_text", "press_keys", "scroll", "done"} <= set(n)
    assert {"click_element", "double_click_element", "right_click_element", "toggle_element",
            "type_into", "set_value", "select_option", "find_elements",
            "refresh_elements"} == {t["function"]["name"] for t in llm.ELEMENT_TOOLS}


def test_tools_in_legacy_mode_unchanged(setup, ctx):
    client = setup([reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx)
    assert client.calls[0]["tools"] is llm.TOOLS


def test_system_prompts(setup, ctx):
    client = setup([reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx, observer=FakeObserver())
    assert client.calls[0]["messages"][0]["content"] == prompts.SYSTEM_PROMPT_ELEMENTS
    client = setup([reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx)
    assert client.calls[0]["messages"][0]["content"] == prompts.SYSTEM_PROMPT


def test_compress_keeps_latest_element_list():
    msgs = [{"role": "system", "content": "s"},
            {"role": "user", "content": [{"type": "text", "text": "ctx"}]},
            {"role": "user", "content": "Elements now:\nold"},
            {"role": "tool", "content": "{}"},
            {"role": "user", "content": "Elements now:\nlatest"}]
    history._compress_history(msgs, ["click_element(id='e1') → ok=True"], "task")
    assert len(msgs) == 4
    assert "Progress so far" in msgs[2]["content"]
    assert msgs[3]["content"] == "Elements now:\nlatest"


def test_compress_legacy_unchanged_without_lists():
    shot = {"role": "user", "content": [{"type": "image_url", "image_url": {"url": "u"}}]}
    msgs = [{"role": "system", "content": "s"}, {"role": "user", "content": "u"},
            {"role": "tool", "content": "{}"}, shot]
    history._compress_history(msgs, ["a"], "task")
    assert msgs[-1] is shot and len(msgs) == 4


def test_element_mode_tool_results_json(setup, ctx):
    client = setup([reply([tc("click_element", {"id": "e1", "reason": "r"}, id="zz")]),
                    reply([tc("done", {"summary": "s"})])])
    Rec(lambda n, a: {"ok": True, "method": "headless"}).run(ctx, observer=FakeObserver())
    tool_msg = [m for m in client.calls[1]["messages"]
                if isinstance(m, dict) and m.get("role") == "tool"][0]
    assert tool_msg["tool_call_id"] == "zz"
    assert json.loads(tool_msg["content"])["method"] == "headless"


def test_settle_only_after_ui_changing_turn(setup, ctx):
    setup([reply([tc("press_keys", {"keys": "win"})]),
           reply([tc("refresh_elements", {})]),
           reply([tc("done", {"summary": "s"})])])
    obs = FakeObserver(['e1 button "OK"'])
    Rec().run(ctx, observer=obs)
    assert obs.settles == [False, True, False]


# ---- open_app: observe the new app, no settle polling; keyboard-only flag ----

def test_open_app_observes_new_app_without_settle(setup, ctx):
    setup([
        reply([tc("open_app", {"name": "Notepad"})]),
        reply([tc("press_keys", {"keys": "ctrl+a"}, id="a"),
               tc("type_text", {"text": "hi"}, id="b")]),
        reply([tc("click", {"x": 10, "y": 10, "reason": "r"})]),
        reply([tc("done", {"summary": "s"})]),
    ])
    obs = FakeObserver()
    rec = Rec(lambda n, a: {"ok": True, "app": "notepad.exe", "title": "Untitled"}
              if n == "open_app" else {"ok": True})
    rec.run(ctx, observer=obs)
    assert [c[0] for c in obs.calls] == [ctx.process_name, "notepad.exe", "notepad.exe", "notepad.exe"]
    assert obs.settles[1] is False and obs.kwargs[1]["opened_app"] is True
    assert obs.kwargs[2] == {"keyboard_only": True, "opened_app": False, "force": False, "acted": True}
    assert obs.settles[2] is True
    assert obs.kwargs[3]["keyboard_only"] is False and obs.settles[3] is True


def test_failed_open_app_keeps_old_hint_and_settles(setup, ctx):
    setup([
        reply([tc("open_app", {"name": "Nope"})]),
        reply([tc("done", {"summary": "s"})]),
    ])
    obs = FakeObserver()
    Rec(lambda n, a: {"ok": False, "error": "did not open"}).run(ctx, observer=obs)
    assert obs.calls[1][0] == ctx.process_name
    assert obs.settles[1] is True and obs.kwargs[1]["opened_app"] is False


def test_refresh_elements_forces_fresh_snapshot(setup, ctx):
    setup([reply([tc("refresh_elements", {})]), reply([tc("done", {"summary": "s"})])])
    obs = FakeObserver()
    Rec().run(ctx, observer=obs)
    assert obs.kwargs[1]["force"] is True and obs.kwargs[1]["keyboard_only"] is False
