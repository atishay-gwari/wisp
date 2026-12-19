"""Offline tests for a11y.tree — pure data, no desktop."""
import config
from a11y.tree import Element, Snapshot, from_agent_desktop, from_uia_rows, to_rows


def node(i, role, name, x=0, y=0, w=10, h=10, states=None, value=None, snap="s1"):
    d = {"ref_id": f"@{snap}:e{i}", "role": role, "name": name,
         "bounds": {"x": x, "y": y, "width": w, "height": h}}
    if states:
        d["states"] = states
    if value is not None:
        d["value"] = value
    return d


def data(nodes, **kw):
    d = {"app": "Notepad.exe", "window": {"title": "Untitled"}, "complete": True,
         "snapshot_id": "s1", "tree": {"role": "window", "children": nodes}}
    d.update(kw)
    return d


def test_filters_zero_offscreen_and_dupes():
    snap = from_agent_desktop(data([
        node(1, "button", "OK", 0, 0, 10, 10),
        node(2, "button", "Zero", 0, 0, 0, 10),
        node(3, "button", "Flat", 0, 0, 10, 0),
        node(4, "button", "Hidden", 5, 5, states=["offscreen"]),
        node(5, "button", "Invis", 5, 5, states=["Invisible"]),
        node(6, "button", "OK", 0, 0, 10, 10),          # duplicate of 1
        node(7, "button", "OK", 50, 0, 10, 10),         # same name, other place: kept
        {"ref_id": "@s1:e8", "role": "button", "name": "NoBounds"},
    ]))
    assert [(e.name, e.bounds[0]) for e in snap.elements] == [("OK", 0), ("OK", 50)]


def test_ids_sequential_in_tree_order_and_metadata():
    snap = from_agent_desktop(data([node(1, "button", "A"), node(2, "button", "B", w=0),
                                    node(3, "link", "C")]))
    assert [e.id for e in snap.elements] == ["e1", "e2"]
    assert [e.index for e in snap.elements] == [0, 1]
    assert snap.elements[1].ref == "@s1:e3"
    assert (snap.app, snap.title, snap.complete, snap.source, snap.snapshot_id) == \
        ("Notepad.exe", "Untitled", True, "agent-desktop", "s1")
    assert snap.get("e2").name == "C" and snap.get("e9") is None


def test_negative_x_is_valid_and_center_rounds():
    snap = from_agent_desktop(data([node(1, "button", "L", x=-1920, y=10, w=6, h=5)]))
    assert snap.elements[0].center() == (-1917, 12)
    el = Element("e1", None, "button", "x", None, [], (0, 0, 11, 11), 0)
    assert el.center() == (6, 6)


def test_incomplete_flag_passes_through():
    assert from_agent_desktop(data([node(1, "button", "A")], complete=False)).complete is False


def test_switch_and_checkbox_implicit_off_states():
    snap = from_agent_desktop(data([
        node(1, "switch", "Night light"),
        node(2, "switch", "Wifi", states=["checked"]),
        node(3, "checkbox", "Remember"),
        node(4, "checkbox", "Agree", states=["checked"]),
    ]))
    rows = to_rows(snap).splitlines()
    assert rows[1] == 'e1 switch "Night light" [off]'
    assert rows[2] == 'e2 switch "Wifi" [on]'
    assert rows[3] == 'e3 checkbox "Remember" [unchecked]'
    assert rows[4] == 'e4 checkbox "Agree" [checked]'


def test_rows_format_states_value_and_header():
    snap = from_agent_desktop(data([
        node(1, "textfield", "Search", states=["focused", "weird"], value="x" * 60),
        node(2, "menuitem", "File", states=["collapsed"]),
        node(3, "button", "Save", states=["disabled"]),
        node(4, "button", 'Say "hi"\nnow'),
    ]))
    rows = to_rows(snap).splitlines()
    assert rows[0] == "Window: Notepad.exe — Untitled (4 elements)"
    assert rows[1] == 'e1 textfield "Search" [focused] value="' + "x" * 39 + '…"'
    assert rows[2] == 'e2 menuitem "File" [collapsed]'
    assert rows[3] == 'e3 button "Save" [disabled]'
    assert rows[4] == "e4 button \"Say 'hi' now\""


def test_unnamed_textfield_kept_unnamed_container_hidden():
    snap = from_agent_desktop(data([
        node(1, "textfield", "", value="hello"),
        node(2, "group", ""),
        node(3, "button", ""),
    ]))
    rows = to_rows(snap).splitlines()
    assert rows[0].endswith("(2 elements)")
    assert rows[1] == 'e1 textfield "" value="hello"'
    assert rows[2] == 'e3 button ""'


def test_partial_snapshot_marked_in_header():
    snap = from_agent_desktop(data([node(1, "button", "A")], complete=False))
    assert "partial" in to_rows(snap).splitlines()[0]


def test_over_limit_keeps_non_list_then_fills_list_items():
    nodes = [node(1, "button", "Back"), node(2, "option", "f1"), node(3, "option", "f2"),
             node(4, "textfield", "Address"), node(5, "option", "f3"), node(6, "option", "f4"),
             node(7, "button", "Close")]
    snap = from_agent_desktop(data(nodes))
    out = to_rows(snap, limit=5).splitlines()
    assert out[0] == "Window: Notepad.exe — Untitled (7 elements, showing 5)"
    # non-list: Back, Address, Close (3) + 2 list items in tree order, output in tree order
    assert [l.split()[0] for l in out[1:6]] == ["e1", "e2", "e3", "e4", "e7"]
    assert out[-1] == "(+2 more list items not shown — use find_element(text) to locate one)"


def test_over_limit_never_drops_non_list_even_past_limit():
    nodes = [node(i, "button", f"b{i}") for i in range(1, 8)] + [node(8, "option", "f")]
    out = to_rows(from_agent_desktop(data(nodes)), limit=3).splitlines()
    assert len(out) == 1 + 7 + 1 and "+1 more list items" in out[-1]


def test_default_limit_comes_from_config(monkeypatch):
    monkeypatch.setattr(config, "A11Y_MAX_ROWS", 2)
    nodes = [node(i, "option", f"f{i}") for i in range(1, 6)]
    out = to_rows(from_agent_desktop(data(nodes))).splitlines()
    assert len(out) == 1 + 2 + 1 and "+3 more" in out[-1]


def test_explorer_rename_editors_inside_options_count_as_list_items():
    nodes = []
    for i in range(4):
        nodes.append(node(10 + 2 * i, "option", f"file{i}", 0, 100 * i, 200, 50))
        nodes.append(node(11 + 2 * i, "textfield", "Name", 5, 100 * i + 5, 100, 20, value=f"file{i}"))
    nodes.append(node(99, "textfield", "Address Bar", 0, 900, 300, 20))
    out = to_rows(from_agent_desktop(data(nodes)), limit=3).splitlines()
    assert any("Address Bar" in l for l in out)
    assert sum('"Name"' in l for l in out) + sum("option" in l for l in out) == 2
    assert out[-1].startswith("(+6 more")


def test_find_name_before_value_case_insensitive():
    snap = from_agent_desktop(data([
        node(1, "textfield", "Name", value="night notes"),
        node(2, "switch", "Night light"),
        node(3, "button", "Other"),
    ]))
    assert [e.id for e in snap.find("NIGHT")] == ["e2", "e1"]
    assert snap.find("zzz") == [] and snap.find("") == []


def test_private_use_glyphs_removed_from_names():
    snap = from_agent_desktop(data([node(1, "button", "\ue71a Close")]))
    assert to_rows(snap).splitlines()[1] == 'e1 button "Close"'


def test_from_uia_rows_maps_roles_and_filters():
    rows = [
        {"name": "Text editor", "type": "Document", "left": 0, "top": 0, "right": 100,
         "bottom": 50, "value": "", "offscreen": False},
        {"name": "Q", "type": "Edit", "left": 0, "top": 60, "right": 50, "bottom": 80,
         "value": "v", "offscreen": False},
        {"name": "Gone", "type": "Button", "left": 0, "top": 0, "right": 5, "bottom": 5,
         "value": "", "offscreen": True},
        {"name": "Zero", "type": "Button", "left": 3, "top": 3, "right": 3, "bottom": 9,
         "value": "", "offscreen": False},
        {"name": "Tab1", "type": "TabItem", "left": 0, "top": 0, "right": 5, "bottom": 5,
         "value": "", "offscreen": False},
        {"name": "Tab1", "type": "TabItem", "left": 0, "top": 0, "right": 5, "bottom": 5,
         "value": "", "offscreen": False},
        {"name": "Vol", "type": "Slider", "left": 0, "top": 0, "right": 5, "bottom": 5,
         "value": "", "offscreen": False},
        {"name": "C", "type": "CheckBox", "left": 0, "top": 9, "right": 5, "bottom": 15,
         "value": "", "offscreen": False},
    ]
    snap = from_uia_rows(rows, "notepad.exe", "Untitled")
    assert [(e.role, e.name) for e in snap.elements] == [
        ("textfield", "Text editor"), ("textfield", "Q"), ("tab", "Tab1"),
        ("slider", "Vol"), ("checkbox", "C")]
    assert snap.source == "uia" and all(e.ref is None for e in snap.elements)
    assert snap.elements[0].bounds == (0, 0, 100, 50)
    assert snap.app == "notepad.exe" and snap.title == "Untitled"


def test_secret_fields_have_no_value():
    snap = from_agent_desktop(data([
        node(1, "passwordfield", "Pw", value="hunter2"),
        node(2, "textfield", "Token", states=["protected"], value="abc"),
        node(3, "textfield", "Enter password", value="zzz"),
        node(4, "textfield", "Name", value="visible"),
    ]))
    assert [e.value for e in snap.elements] == [None, None, None, "visible"]
    assert "hunter2" not in to_rows(snap) and "abc" not in to_rows(snap)
    assert snap.find("hunter2") == []


def test_uia_password_named_field_value_dropped():
    rows = [{"name": "Password", "type": "Edit", "left": 0, "top": 0, "right": 9, "bottom": 9,
             "value": "s3cret", "offscreen": False}]
    assert from_uia_rows(rows).elements[0].value is None
