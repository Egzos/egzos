# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A removed place on both stores (storage.md §3, rest.md §4.8): `get_node`, `list_nodes` and
`find_root` never return it, and an empty place's removal goes through the door the same way on
sqlite and, when `EGZOS_TEST_POSTGRES` names a database, on PostgreSQL."""

from __future__ import annotations

import test_copy_entry as at_door

from egzos.container import OWNER
from egzos.model import Node, now_iso

KW = {"actor": OWNER, "principal": "interactive"}
c, door, sign = at_door.c, at_door.door, at_door.sign


def test_no_reader_returns_a_removed_node(c):
    root = c.nodes.user_root()
    kept = c.nodes.create("project", "kept", root, token=c.owner, **KW)
    gone = c.nodes.create("project", "gone", root, token=c.owner, **KW)
    top = Node(id="01TOPTOPTOPTOPTOPTOPTOPTOP", type="org", name="top", parent=None)
    for node in (gone, top):
        c.backend.put_node(Node.from_dict({**node.to_dict(), "removed_at": now_iso()}))
    assert c.backend.get_node(gone.id) is None and c.backend.get_node(kept.id) == kept
    assert [n.id for n in c.backend.list_nodes(parent=root.id, type="project")] == [kept.id]
    assert gone.id not in {n.id for n in c.backend.list_nodes()}
    assert c.backend.find_root("org") is None and c.backend.find_root("user") == root


def test_an_empty_place_is_removed_through_the_door(c, door):
    notes = c.nodes.create("thread", "notes", c.nodes.user_root(), token=c.owner, **KW)
    r = door.delete(f"/v1/scopes/{notes.id}", headers={"Authorization": f"Bearer {c.owner.secret}"})
    assert (r.status_code, r.json()) == (200, {"result": "removed"})
    assert c.backend.get_node(notes.id) is None
    assert [e["subject"] for e in c.ledger.tail(50) if e["event"] == "node.remove"] == [notes.id]


def _holding(door, alice):
    top = door.post("/v1/scopes", headers=alice, json={"type": "project", "name": "top"})
    top = top.json()["node"]["id"]
    door.post("/v1/items", headers=alice, json={"body": "a note", "scope": top})
    return top


def _leg(door, alice, top, first=None):
    body = None if first is None else {"confirm": {"challenge": first["challenge"],
                                                   "proof": "button"}}
    return door.request("DELETE", f"/v1/scopes/{top}", headers=alice, json=body).json()


def test_a_place_that_holds_things_is_removed_with_them_on_both_stores(c, door, sign):
    top = _holding(door, sign())
    first = _leg(door, sign(), top)
    assert first["removes"]["items"] == 1
    assert _leg(door, sign(), top, first) == {"result": "removed"}
    assert c.backend.get_node(top) is None and c.backend.query([top]) == []


def test_a_change_between_the_legs_concludes_mismatch_on_both_stores(c, door, sign):
    top = _holding(door, sign())
    first = _leg(door, sign(), top)
    door.post("/v1/items", headers=sign(), json={"body": "another", "scope": top})
    again = _leg(door, sign(), top, first)
    assert again["result"] == "confirm" and again["removes"]["items"] == 2
    assert [e["details"].get("reason") for e in c.ledger.tail(50)
            if e["event"] == "step_up"][-1] == "mismatch"
    assert c.backend.get_node(top) is not None
