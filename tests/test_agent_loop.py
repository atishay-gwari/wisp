import json
from types import SimpleNamespace as NS

import pytest

import config
from ai import llm, loop, prompts
from context.detector import ContextInfo


def tc(name, args=None, id="c1"):
    return NS(id=id, function=NS(name=name, arguments=json.dumps(args or {})))


def reply(tool_calls=None, content=None):
    msg = NS(tool_calls=tool_calls, content=content)
    return NS(choices=[NS(message=msg)])


class FakeClient:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.chat = NS(completions=NS(create=self._create))

    def _create(self, **kw):
        # snapshot the message list as it was at call time
        kw = dict(kw, messages=list(kw["messages"]))
        self.calls.append(kw)
        return self.responses.pop(0)


@pytest.fixture
def ctx():
    return ContextInfo(app_name="Notepad", process_name="notepad.exe",
                       window_title="Untitled", domain="generic")


@pytest.fixture
def setup(monkeypatch, restore_coord_space):
    restore_coord_space.update({"left": 0, "top": 0, "width": 2048, "height": 1152}, 1024, 576)
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "AUTO_VERIFY_SCREENSHOT", False)

    def install(responses):
        client = FakeClient(responses)
        monkeypatch.setattr(llm, "_get_client", lambda: client)
        return client
    return install


class Rec:
    def __init__(self, tool_result=None):
        self.tools, self.statuses, self.errors = [], [], []
        self.tool_result = tool_result or (lambda n, a: {"ok": True})

    def on_tool_call(self, n, a):
        self.tools.append((n, a))
        return self.tool_result(n, a)

    def run(self, ctx, query="open it", cancelled=lambda: False, **kw):
        return loop.run_agent(
            "B64IMG", query, ctx, 2048, 1152,
            on_tool_call=self.on_tool_call,
            on_status=self.statuses.append,
            is_cancelled=cancelled,
            on_error=self.errors.append, **kw)


def test_click_then_done(setup, ctx):
    client = setup([
        reply([tc("click", {"x": 100, "y": 50, "reason": "btn"})]),
        reply([tc("done", {"summary": "ok"})]),
    ])
    rec = Rec()
    rec.run(ctx)
    assert rec.tools == [
        ("click", {"x": 200, "y": 100, "reason": "btn"}),
        ("done", {"summary": "ok"}),
    ]
    assert len(client.calls) == 2


def test_tool_results_appended_with_call_id(setup, ctx):
    client = setup([
        reply([tc("click", {"x": 1, "y": 2, "reason": "r"}, id="abc")]),
        reply([tc("done", {"summary": "s"})]),
    ])
    Rec().run(ctx)
    second = client.calls[1]["messages"]
    tool_msgs = [m for m in second if isinstance(m, dict) and m.get("role") == "tool"]
    assert tool_msgs[0]["tool_call_id"] == "abc"
    assert json.loads(tool_msgs[0]["content"]) == {"ok": True}


def test_first_call_messages(setup, ctx):
    client = setup([reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx, query="make tea")
    msgs = client.calls[0]["messages"]
    assert msgs[0] == {"role": "system", "content": prompts.SYSTEM_PROMPT}
    user = msgs[1]
    assert user["role"] == "user"
    kinds = [c["type"] for c in user["content"]]
    assert kinds == ["image_url", "text"]
    assert user["content"][0]["image_url"]["url"] == "data:image/jpeg;base64,B64IMG"
    text = user["content"][1]["text"]
    assert "Task: make tea" in text and "App: Notepad" in text
    assert "Resolution: 1024×576" in text


def test_first_call_passes_tools_and_model(setup, ctx):
    client = setup([reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx)
    kw = client.calls[0]
    assert kw["model"] == config.AI_MODEL
    assert kw["tools"] is llm.TOOLS and kw["tool_choice"] == "auto"


def test_memory_prefix_and_selection_in_prompt(setup, ctx):
    ctx.selection_text = "SEL"
    ctx.browser_url = "http://x"
    client = setup([reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx, memory_prefix="MEMORY")
    text = client.calls[0]["messages"][1]["content"][1]["text"]
    assert "Selected text: SEL" in text and "Browser URL: http://x" in text and "MEMORY" in text


def test_three_text_only_replies_stall(setup, ctx):
    client = setup([reply(None, "plan 1"), reply(None, "plan 2"), reply(None, "plan 3")])
    rec = Rec()
    rec.run(ctx)
    assert len(client.calls) == 3
    assert len(rec.errors) == 1 and "stalled" in rec.errors[0]
    assert rec.tools == []
    assert "Stalled — no action taken" in rec.statuses


def test_text_reply_adds_nudge_message(setup, ctx):
    client = setup([reply(None, "plan"), reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx)
    last = client.calls[1]["messages"][-1]
    assert last["role"] == "user" and "did not call a tool" in last["content"]


def test_text_streak_resets_after_tool_call(setup, ctx):
    client = setup([
        reply(None, "a"), reply(None, "b"),
        reply([tc("click", {"x": 1, "y": 1, "reason": "r"})]),
        reply(None, "c"), reply(None, "d"),
        reply([tc("done", {"summary": "s"})]),
    ])
    rec = Rec()
    rec.run(ctx)
    assert rec.errors == [] and len(client.calls) == 6


def test_cancelled_makes_no_calls(setup, ctx):
    client = setup([])
    rec = Rec()
    rec.run(ctx, cancelled=lambda: True)
    assert client.calls == [] and rec.tools == []


def test_cancel_mid_tool_loop_stops(setup, ctx):
    client = setup([reply([tc("click", {"x": 1, "y": 1, "reason": "r"})])])
    state = {"n": 0}

    def cancelled():
        state["n"] += 1
        return state["n"] > 1  # false at loop top, true inside tool loop
    rec = Rec()
    rec.run(ctx, cancelled=cancelled)
    assert rec.tools == [] and len(client.calls) == 1


def test_auto_verify_off_no_screenshot(setup, ctx, monkeypatch):
    import tools.screen
    spy = []
    monkeypatch.setattr(tools.screen, "screenshot", lambda: spy.append(1) or {"ok": True, "b64": "X"})
    monkeypatch.setattr(config, "AUTO_VERIFY_SCREENSHOT", False)
    client = setup([
        reply([tc("click", {"x": 1, "y": 1, "reason": "r"})]),
        reply([tc("done", {"summary": "s"})]),
    ])
    Rec().run(ctx)
    assert spy == []
    second = client.calls[1]["messages"]
    imgs = [m for m in second if isinstance(m, dict) and isinstance(m.get("content"), list)
            and any(c["type"] == "image_url" for c in m["content"])]
    assert len(imgs) == 1  # only the initial screenshot


def test_auto_verify_on_takes_screenshot(setup, ctx, monkeypatch):
    import tools.screen
    spy = []
    monkeypatch.setattr(tools.screen, "screenshot", lambda: spy.append(1) or {"ok": True, "b64": "NEWSHOT"})
    monkeypatch.setattr(config, "AUTO_VERIFY_SCREENSHOT", True)
    client = setup([
        reply([tc("click", {"x": 1, "y": 1, "reason": "r"})]),
        reply([tc("done", {"summary": "s"})]),
    ])
    Rec().run(ctx)
    assert spy == [1]
    last = client.calls[1]["messages"][-1]
    assert last["content"][0]["type"] == "image_url"
    assert last["content"][0]["image_url"]["url"].endswith("NEWSHOT")


def test_auto_verify_on_skipped_for_find_element_only(setup, ctx, monkeypatch):
    import tools.screen
    spy = []
    monkeypatch.setattr(tools.screen, "screenshot", lambda: spy.append(1) or {"ok": True, "b64": "X"})
    monkeypatch.setattr(config, "AUTO_VERIFY_SCREENSHOT", True)
    setup([reply([tc("find_element", {"text": "OK"})]), reply([tc("done", {"summary": "s"})])])
    Rec().run(ctx)
    assert spy == []


def test_screenshot_tool_result_b64_becomes_image_message(setup, ctx):
    client = setup([
        reply([tc("screenshot")]),
        reply([tc("done", {"summary": "s"})]),
    ])
    rec = Rec(lambda n, a: {"ok": True, "b64": "SHOT2"} if n == "screenshot" else {"ok": True})
    rec.run(ctx)
    second = client.calls[1]["messages"]
    assert second[-1]["content"][0]["image_url"]["url"].endswith("SHOT2")
    tool_msg = [m for m in second if isinstance(m, dict) and m.get("role") == "tool"][0]
    assert "SHOT2" not in tool_msg["content"]


def test_api_failure_reports_status_and_returns(setup, ctx, monkeypatch):
    client = setup([])
    monkeypatch.setattr(llm, "_call_with_retry", lambda *a, **k: None)
    rec = Rec()
    rec.run(ctx)
    assert "API error — could not reach AI" in rec.statuses
    assert rec.tools == [] and client.calls == []


def test_find_element_result_converted_to_image_space(setup, ctx):
    client = setup([
        reply([tc("find_element", {"text": "OK"})]),
        reply([tc("done", {"summary": "s"})]),
    ])
    rec = Rec(lambda n, a: {"ok": True, "x": 200, "y": 100} if n == "find_element" else {"ok": True})
    rec.run(ctx)
    tool_msg = [m for m in client.calls[1]["messages"] if isinstance(m, dict) and m.get("role") == "tool"][0]
    assert json.loads(tool_msg["content"]) == {"ok": True, "x": 100, "y": 50}


def test_fractional_coords_normalized_then_scaled(setup, ctx):
    setup([reply([tc("click", {"x": 0.5, "y": 0.5, "reason": "r"})]),
           reply([tc("done", {"summary": "s"})])])
    rec = Rec()
    rec.run(ctx)
    assert rec.tools[0][1]["x"] == 1024 and rec.tools[0][1]["y"] == 576


def test_bad_json_arguments_become_empty_args(setup, ctx):
    bad = NS(id="c", function=NS(name="done", arguments="{not json"))
    setup([reply([bad])])
    rec = Rec()
    rec.run(ctx)
    assert rec.tools == [("done", {})]


def test_multiple_tool_calls_in_one_response(setup, ctx):
    client = setup([
        reply([tc("click", {"x": 1, "y": 1, "reason": "r"}, id="a"),
               tc("type_text", {"text": "hi"}, id="b")]),
        reply([tc("done", {"summary": "s"})]),
    ])
    rec = Rec()
    rec.run(ctx)
    assert [t[0] for t in rec.tools] == ["click", "type_text", "done"]
    tool_msgs = [m for m in client.calls[1]["messages"] if isinstance(m, dict) and m.get("role") == "tool"]
    assert [m["tool_call_id"] for m in tool_msgs] == ["a", "b"]


def test_max_steps_reached(setup, ctx):
    client = setup([reply([tc("click", {"x": 1, "y": 1, "reason": "r"})]) for _ in range(2)])
    rec = Rec()
    rec.run(ctx, max_steps=2)
    assert len(client.calls) == 2
    assert rec.statuses[-1] == "Max steps reached"


def test_on_step_called_per_step(setup, ctx):
    setup([reply([tc("click", {"x": 1, "y": 1, "reason": "r"})]),
           reply([tc("done", {"summary": "s"})])])
    steps = []
    Rec().run(ctx, on_step=steps.append)
    assert steps == [1, 2]


def test_done_returns_without_further_calls(setup, ctx):
    client = setup([reply([tc("done", {"summary": "s"})]), reply([tc("done", {"summary": "x"})])])
    Rec().run(ctx)
    assert len(client.calls) == 1


# ---- _call_with_retry ----

def test_call_with_retry_returns_first_success(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    client = FakeClient(["R"])
    assert llm._call_with_retry(client, [{"role": "user", "content": "x"}], lambda s: None) == "R"
    assert client.calls[0]["model"] == config.AI_MODEL


def test_call_with_retry_falls_back_on_api_error(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    models = []

    def create(**kw):
        models.append(kw["model"])
        if len(models) < 3:
            raise llm.APIError("boom", request=None, body=None)
        return "OK"
    client = NS(chat=NS(completions=NS(create=create)))
    statuses = []
    assert llm._call_with_retry(client, [], statuses.append) == "OK"
    assert models[0] == models[1] == config.AI_MODEL
    if config.MODEL_FALLBACKS:
        assert models[2] == config.MODEL_FALLBACKS[0]


def test_call_with_retry_returns_none_when_all_fail(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)

    def create(**kw):
        raise llm.APIError("boom", request=None, body=None)
    client = NS(chat=NS(completions=NS(create=create)))
    assert llm._call_with_retry(client, [], lambda s: None) is None


# ---- permanent model errors ----

def _status_err(cls, code, msg):
    import httpx
    req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
    return cls(msg, response=httpx.Response(code, request=req), body=None)


def _client_with(handler):
    return NS(chat=NS(completions=NS(create=handler)))


def test_404_skips_retry_and_remembers(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    models = []

    def create(**kw):
        models.append(kw["model"])
        if kw["model"] == config.AI_MODEL:
            raise _status_err(llm.NotFoundError, 404, "model is no longer available")
        return "OK"
    client = _client_with(create)
    assert llm._call_with_retry(client, [], lambda s: None) == "OK"
    assert models == [config.AI_MODEL, config.MODEL_FALLBACKS[0]]
    assert config.AI_MODEL in llm._UNAVAILABLE_MODELS
    models.clear()
    assert llm._call_with_retry(client, [], lambda s: None) == "OK"
    assert models == [config.MODEL_FALLBACKS[0]]        # primary not requested again


def test_400_invalid_model_is_permanent(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    models = []

    def create(**kw):
        models.append(kw["model"])
        if kw["model"] == config.AI_MODEL:
            raise _status_err(llm.BadRequestError, 400, "x/y is not a valid model ID")
        return "OK"
    assert llm._call_with_retry(_client_with(create), [], lambda s: None) == "OK"
    assert models.count(config.AI_MODEL) == 1


def test_5xx_switches_to_fallback_without_retrying_primary(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)
    models = []

    def create(**kw):
        models.append(kw["model"])
        if len(models) < 2:
            raise _status_err(__import__("openai").InternalServerError, 503, "overloaded")
        return "OK"
    assert llm._call_with_retry(_client_with(create), [], lambda s: None) == "OK"
    assert models == [config.AI_MODEL, config.MODEL_FALLBACKS[0]]
    assert not llm._UNAVAILABLE_MODELS


def test_all_models_unavailable_raises_clear_error(monkeypatch):
    monkeypatch.setattr(llm.time, "sleep", lambda s: None)

    def create(**kw):
        raise _status_err(llm.NotFoundError, 404, "gone")
    client = _client_with(create)
    with pytest.raises(RuntimeError, match="no configured model is available"):
        llm._call_with_retry(client, [], lambda s: None)
    with pytest.raises(RuntimeError, match="update AI_MODEL"):   # now short-circuits
        llm._call_with_retry(client, [], lambda s: None)
