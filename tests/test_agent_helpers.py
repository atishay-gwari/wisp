import pytest
from ai.coords import _COORD_KEYS, _normalize_coords, _args_to_screen, _result_to_image
from ai.history import _compress_history, _prune_old_screenshots
from ai.loop import _args_summary


def img_msg(tag, text="shot"):
    content = [{"type": "image_url", "image_url": {"url": tag}}]
    if text is not None:
        content.append({"type": "text", "text": text})
    return {"role": "user", "content": content}


def has_image(m):
    return isinstance(m, dict) and isinstance(m.get("content"), list) and \
        any(c.get("type") == "image_url" for c in m["content"])


@pytest.fixture
def cs(restore_coord_space):
    restore_coord_space.update({"left": 0, "top": 0, "width": 2048, "height": 1152}, 1024, 576)
    return restore_coord_space


# ---- _normalize_coords ----

def test_normalize_scales_all_fractions():
    out = _normalize_coords({"x": 0.5, "y": 0.25, "reason": "r"}, 1000, 800)
    assert out == {"x": 500, "y": 200, "reason": "r"}


def test_normalize_drag_fractions():
    out = _normalize_coords({"x1": 0.1, "y1": 0.2, "x2": 0.3, "y2": 0.4}, 1000, 500)
    assert out == {"x1": 100, "y1": 100, "x2": 300, "y2": 200}


def test_normalize_lone_x_equal_one_not_scaled():
    args = {"x": 1, "y": 0.5}
    assert _normalize_coords(args, 1000, 800) == args


def test_normalize_mixed_untouched():
    args = {"x": 0.5, "y": 300}
    assert _normalize_coords(args, 1000, 800) == args


def test_normalize_pixel_values_untouched():
    args = {"x": 100, "y": 200}
    assert _normalize_coords(args, 1000, 800) == args


def test_normalize_no_coords_untouched():
    args = {"text": "hi"}
    assert _normalize_coords(args, 1000, 800) == args


def test_normalize_preserves_non_coord_args():
    out = _normalize_coords({"x": 0.5, "y": 0.5, "direction": "up", "amount": 3}, 100, 100)
    assert out["direction"] == "up" and out["amount"] == 3


def test_normalize_zero_zero_is_scaled_to_zero():
    assert _normalize_coords({"x": 0, "y": 0}, 100, 100) == {"x": 0, "y": 0}


def test_normalize_ignores_non_numeric_for_decision():
    out = _normalize_coords({"x": 0.5, "y": "abc"}, 100, 100)
    assert out["x"] == 50 and out["y"] == "abc"


# ---- _args_to_screen ----

def test_args_to_screen_xy(cs):
    assert _args_to_screen({"x": 100, "y": 50, "reason": "r"}) == {"x": 200, "y": 100, "reason": "r"}


def test_args_to_screen_drag(cs):
    out = _args_to_screen({"x1": 10, "y1": 20, "x2": 30, "y2": 40})
    assert out == {"x1": 20, "y1": 40, "x2": 60, "y2": 80}


def test_args_to_screen_no_coords_same_object(cs):
    args = {"text": "hello"}
    assert _args_to_screen(args) is args


def test_args_to_screen_non_numeric_left_alone(cs):
    assert _args_to_screen({"x": "abc", "y": 5}) == {"x": "abc", "y": 5}


def test_args_to_screen_lone_x_left_alone(cs):
    assert _args_to_screen({"x": 10}) == {"x": 10}


def test_args_to_screen_applies_offset(cs):
    cs.update({"left": -1920, "top": 0, "width": 1920, "height": 1080}, 960, 540)
    assert _args_to_screen({"x": 10, "y": 10}) == {"x": -1900, "y": 20}


def test_args_to_screen_does_not_mutate_input(cs):
    args = {"x": 1, "y": 2}
    _args_to_screen(args)
    assert args == {"x": 1, "y": 2}


# ---- _result_to_image ----

def test_result_find_element(cs):
    out = _result_to_image("find_element", {"ok": True, "x": 200, "y": 100, "name": "OK"})
    assert out == {"ok": True, "x": 100, "y": 50, "name": "OK"}


def test_result_find_element_without_xy_untouched(cs):
    r = {"ok": False, "error": "nope"}
    assert _result_to_image("find_element", r) == r


def test_result_get_ui_controls(cs):
    r = {"ok": True, "controls": [{"name": "a", "x": 200, "y": 100}, {"name": "b", "x": 400, "y": 200}]}
    out = _result_to_image("get_ui_controls", r)
    assert out["controls"] == [{"name": "a", "x": 100, "y": 50}, {"name": "b", "x": 200, "y": 100}]
    assert r["controls"][0]["x"] == 200  # input not mutated


def test_result_get_ui_controls_empty(cs):
    r = {"ok": True, "controls": []}
    assert _result_to_image("get_ui_controls", r) == r


def test_result_other_tools_untouched(cs):
    r = {"ok": True, "x": 200, "y": 100}
    assert _result_to_image("click", r) == {"ok": True, "x": 200, "y": 100}


def test_result_non_dict_passthrough(cs):
    assert _result_to_image("find_element", "oops") == "oops"
    assert _result_to_image("find_element", None) is None


# ---- _compress_history ----

def test_compress_replaces_middle_with_summary():
    messages = [
        {"role": "system", "content": "sys"},
        img_msg("first", "Task: t"),
        {"role": "assistant", "content": "a"},
        {"role": "tool", "content": "b"},
    ]
    _compress_history(messages, ["click(x=1)", "type_text(text='a')"], "do it")
    assert messages[0]["role"] == "system"
    assert messages[1]["content"][1]["text"] == "Task: t"
    assert len(messages) == 3
    summary = messages[2]["content"]
    assert "Task: do it" in summary and "2 actions" in summary and "• click(x=1)" in summary


def test_compress_reappends_latest_image_message():
    latest = img_msg("latest", "Current screen")
    messages = [
        {"role": "system", "content": "sys"},
        img_msg("first"),
        img_msg("older"),
        {"role": "tool", "content": "x"},
        latest,
        {"role": "tool", "content": "y"},
    ]
    _compress_history(messages, ["a"], "q")
    assert len(messages) == 4
    assert messages[-1] is latest


def test_compress_does_not_keep_initial_image_as_latest():
    messages = [{"role": "system", "content": "s"}, img_msg("first"), {"role": "tool", "content": "x"}]
    _compress_history(messages, ["a"], "q")
    assert len(messages) == 3 and not has_image(messages[-1])


def test_compress_short_history_noop():
    messages = [{"role": "system", "content": "s"}, img_msg("first")]
    before = list(messages)
    _compress_history(messages, ["a"], "q")
    assert messages == before


# ---- _prune_old_screenshots ----

def test_prune_keeps_two_most_recent():
    messages = [{"role": "system", "content": "s"}]
    messages += [img_msg(f"i{n}", f"t{n}") for n in range(4)]
    _prune_old_screenshots(messages)
    assert [has_image(m) for m in messages[1:]] == [False, False, True, True]
    assert messages[1]["content"] == [{"type": "text", "text": "t0"}]


def test_prune_drops_image_only_messages():
    messages = [img_msg("a", None), img_msg("b", None), img_msg("c", None)]
    _prune_old_screenshots(messages)
    assert len(messages) == 2
    assert messages[0]["content"][0]["image_url"]["url"] == "b"


def test_prune_noop_when_two_or_fewer():
    messages = [img_msg("a"), {"role": "tool", "content": "x"}, img_msg("b")]
    before = list(messages)
    _prune_old_screenshots(messages)
    assert messages == before


def test_prune_ignores_non_dict_messages():
    obj = object()
    messages = [obj, img_msg("a"), img_msg("b"), img_msg("c")]
    _prune_old_screenshots(messages)
    assert messages[0] is obj
    assert sum(has_image(m) for m in messages) == 2


# ---- _args_summary ----

def test_args_summary_skips_reason():
    assert _args_summary({"x": 1, "y": 2, "reason": "because"}) == "x=1, y=2"


def test_args_summary_quotes_strings():
    assert _args_summary({"text": "hi"}) == "text='hi'"


def test_args_summary_truncates_long_strings():
    out = _args_summary({"text": "a" * 40})
    assert out == "text='" + "a" * 27 + "…'"


def test_args_summary_30_chars_not_truncated():
    assert _args_summary({"text": "a" * 30}) == f"text='{'a' * 30}'"


def test_args_summary_empty():
    assert _args_summary({}) == ""
