"""Characterization of the tool table: schemas, labels, voice, detail, Safe Mode, steps, cursor behaviour."""
import hashlib
import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

import config
from ai import coords, llm
from ui.confirm_dialog import DESTRUCTIVE
from executor import runner as runner_mod
from executor.runner import AgentRunner

EXPECTED = json.loads(Path(__file__).with_name("tool_registry_expected.json").read_text("utf-8"))

LEGACY_NAMES = ["screenshot", "find_element", "get_ui_controls", "click", "double_click",
                "right_click", "type_text", "press_keys", "open_app", "open_url", "ask_user", "scroll", "hover", "drag", "done"]
ELEMENT_NAMES = ["click_element", "double_click_element", "right_click_element", "toggle_element",
                 "type_into", "set_value", "select_option", "find_elements", "refresh_elements",
                 "screenshot", "find_element", "click", "double_click", "right_click", "type_text",
                 "press_keys", "open_app", "open_url", "ask_user", "scroll", "hover", "drag", "done"]
ALL_NAMES = list(EXPECTED["tools"])
ALL_NAMES.remove("bogus")

# sha256 of json.dumps(list) — key order preserved / sorted
LEGACY_HASH = ("7a9a637320c345a4aac172d332b8463f84384547d31a89acb47f53189fcec44f",
               "078418238f43558980c5686cbd03aee2e970b89092952a3d76c3cca66aacf35b")
ELEMENT_HASH = ("33a741996f461543e61b4b277857101986e6c86ab591722d084c55ad20d649be",
                "00dca5746b397c9e4edb0beb30ec32feff5345fd67185d505611141c5d6bed37")


def _legacy():
    return llm.TOOLS


def _element():
    from ai import tools
    return tools.schemas("element") if hasattr(tools, "schemas") else None


def _digest(obj):
    return (hashlib.sha256(json.dumps(obj).encode()).hexdigest(),
            hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest())


def _names(lst):
    return [t["function"]["name"] for t in lst]


def test_legacy_schemas_unchanged():
    assert _names(_legacy()) == LEGACY_NAMES
    assert _digest(_legacy()) == LEGACY_HASH


def test_element_mode_schemas_unchanged():
    old_style = llm.ELEMENT_TOOLS + [t for t in llm.TOOLS
                                       if t["function"]["name"] != "get_ui_controls"]
    assert _names(old_style) == ELEMENT_NAMES
    assert _digest(old_style) == ELEMENT_HASH
    assert _digest(_element()) == ELEMENT_HASH


@pytest.mark.parametrize("name", ALL_NAMES + ["bogus"])
def test_label_voice_detail_unchanged(name):
    exp = EXPECTED["tools"][name]
    assert runner_mod._TOOL_LABELS.get(name) == exp["label"]
    voice = runner_mod._TTS_TEMPLATES.get(name)
    got = [voice(s) if voice else None for s in EXPECTED["samples"]]
    assert got == exp["voice"]
    assert [AgentRunner._tool_detail(name, s) for s in EXPECTED["samples"]] == exp["detail"]


def test_destructive_unchanged():
    assert sorted(DESTRUCTIVE) == ["click", "click_element", "double_click", "double_click_element",
                                   "drag", "open_app", "open_url", "press_keys", "right_click", "right_click_element",
                                   "scroll", "select_option", "set_value", "toggle_element",
                                   "type_into", "type_text"]


class _Obs:
    def element(self, i):
        from a11y.tree import Element
        return Element(id=i, ref="r", role="textfield", name="OK", value=None, states=[],
                       bounds=(0, 0, 10, 10), index=0)
    def target_point(self, i): return (300, 400)
    def label(self, i): return "lbl"
    def perform(self, i, a, t=None): return {"ok": True}
    def find(self, t): return []


def _probe(monkeypatch, name):
    monkeypatch.setattr(runner_mod.time, "sleep", lambda s: None)
    monkeypatch.setattr(config, "SAFE_MODE", True)
    monkeypatch.setattr(runner_mod.tts, "speak", lambda *a, **k: None)
    cursor = MagicMock()
    cursor._visible = True
    cursor.move_to.side_effect = lambda x, y, on_done=None: on_done and on_done()
    r = AgentRunner(MagicMock(), cursor, MagicMock(), 1920, 1080)
    r._show_tooltip = MagicMock()
    r._confirm = MagicMock()
    r._confirm.ask.return_value = "confirm"
    r._observer = _Obs()
    r._dispatch = lambda n, a: {"ok": True}
    AgentRunner._cancelled_flag.clear()
    AgentRunner._paused.clear()
    args = {"x": 11, "y": 12, "x1": 21, "y1": 22, "x2": 31, "y2": 32, "id": "e1", "text": "t",
            "keys": "k", "summary": "s", "reason": "r", "target": "OK"}
    r._handle_tool(name, args, lambda m: None)
    return {"asked": r._confirm.ask.called,
            "step": r._steps,
            "moved": (list(r._cursor.move_to.call_args.args[:2]) if r._cursor.move_to.called else None),
            "burst": r._cursor.burst.called}


BEHAVIOUR = {
    "screenshot": (False, 0, None, False),
    "find_element": (False, 0, None, False),
    "get_ui_controls": (False, 0, None, False),
    "click": (True, 1, [11.0, 12.0], True),
    "double_click": (True, 1, [11.0, 12.0], True),
    "right_click": (True, 1, [11.0, 12.0], True),
    "type_text": (True, 1, None, False),
    "press_keys": (True, 1, None, False),
    "open_app": (True, 1, None, False),
    "open_url": (True, 1, None, False),
    "ask_user": (False, 0, None, False),
    "scroll": (True, 1, [11.0, 12.0], False),
    "hover": (False, 1, [11.0, 12.0], False),
    "drag": (True, 1, [21.0, 22.0], False),
    "done": (False, 0, None, False),
    "click_element": (True, 1, [300.0, 400.0], True),
    "double_click_element": (True, 1, [300.0, 400.0], True),
    "right_click_element": (True, 1, [300.0, 400.0], True),
    "toggle_element": (True, 1, [300.0, 400.0], True),
    "type_into": (True, 1, [300.0, 400.0], False),
    "set_value": (True, 1, [300.0, 400.0], False),
    "select_option": (True, 1, [300.0, 400.0], True),
    "find_elements": (False, 0, None, False),
    "refresh_elements": (False, 0, None, False),
}


@pytest.mark.parametrize("name", sorted(BEHAVIOUR))
def test_runner_behaviour_unchanged(monkeypatch, name):
    asked, step, moved, burst = BEHAVIOUR[name]
    assert _probe(monkeypatch, name) == {"asked": asked, "step": step, "moved": moved, "burst": burst}


def test_unknown_tool_counts_as_step(monkeypatch):
    assert _probe(monkeypatch, "bogus")["step"] == 1


def test_normalize_coords_keys():
    assert coords._COORD_KEYS == ("x", "y", "x1", "y1", "x2", "y2")


def test_behaviour_table_covers_every_tool():
    assert set(BEHAVIOUR) == set(ALL_NAMES)


# ---- completeness of the registry itself ----

def test_every_tool_has_label_and_description():
    from ai import tools
    for t in tools.REGISTRY.values():
        assert t.label and t.description, t.name


def test_destructive_tools_count_as_steps():
    from ai import tools
    assert all(t.counts_as_step for t in tools.REGISTRY.values() if t.destructive)


def test_element_tools_have_action_and_animate():
    from ai import tools
    acting = [t for t in tools.REGISTRY.values() if t.element_action]
    assert len(acting) == 7 and all(t.animates and t.destructive for t in acting)
    assert tools.element_lookups() == ("find_elements", "refresh_elements")


def test_registry_matches_runner_dispatch_names():
    from ai import tools
    assert set(tools.REGISTRY) == set(ALL_NAMES) == set(runner_mod._TOOL_LABELS)


def test_aliases_built_from_registry():
    from ai import tools
    from executor.observer import ELEMENT_ACTIONS
    assert DESTRUCTIVE == tools.destructive_names()
    assert ELEMENT_ACTIONS == tools.element_actions()
    assert llm.TOOLS == tools.schemas("legacy")
