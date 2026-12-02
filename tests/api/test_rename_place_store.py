# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A person renames a project or a thread in the store (rest.md §4.5, v0.7 §AK): the node alone is
written, its name changed and nothing else, beside `node.rename`; a name a place of its type beside
it has is refused (v0.7 §AQ); and the confirm is bound to the raw names, read under the lock."""

from __future__ import annotations

from dataclasses import replace

import pytest
import test_remove_place as base

from egzos import places
from egzos._ids import ulid
from egzos.store.nodes import InvalidName

c, door, sign, KW = base.c, base.door, base.sign, base.KW


def _person(c, sub):
    return next(t for t in c.trust.principals()
                if t.owner == f"user:{sub}" and t.principal == "interactive" and not t.terminal)


@pytest.fixture
def w(c, sign):
    """Alice, an admin over everything; her two projects; a thread in the first with a note."""
    c.identity.grant_user("alice", name="alice", role="admin", scopes=["*"], **KW)
    a = _person(c, "alice")
    mine = {"token": a, "actor": a.owner, "principal": "interactive"}
    root = c.nodes.user_root()
    p1 = c.nodes.create("project", "one", root, **mine)
    p2 = c.nodes.create("project", "two", root, **mine)
    t = c.nodes.create("thread", "t", p1, **mine)
    note = c.store.add(body="a note", scope=t, **mine)
    return {"a": a, "mine": mine, "p1": p1, "p2": p2, "t": t, "note": note}


def _written(c):
    nodes = sorted((n.id, n.name) for n in c.backend.list_nodes())
    return nodes, c.ledger.tail(1)[0]["seq"]


def _since(c, seq):
    return [e for e in c.ledger.tail(200) if e["seq"] > seq]


def _yes(c, w):
    """A second leg's check that concludes, appending its `step_up` as the confirm does."""
    def conclude(found):
        c.ledger.append("step_up", actor=w["a"].owner, principal="interactive",
                        subject=found["node"].id, via="confirm", act="rename", proof="webauthn",
                        outcome="confirmed")
        return None
    return conclude


def _rename(c, w, name, node=None, token=None):
    """Both legs: the first's answer, then, where it asks, the second's."""
    node_id = (node or w["t"]).id
    first, found = places.rename(c, token or w["a"], node_id, name)
    if first != "confirm":
        return first, found
    return places.rename(c, token or w["a"], node_id, name, conclude=_yes(c, w))


def _refused(c, w, name, node=None, token=None):
    seen = _written(c)
    result, _ = places.rename(c, token or w["a"], (node or w["t"]).id, name)
    assert _written(c) == seen
    return result


def test_a_rename_writes_the_name_alone_after_the_step_up_with_node_rename(c, w):
    before = c.backend.get_node(w["t"].id).to_dict()
    seen = _written(c)
    assert places.rename(c, w["a"], w["t"].id, "new")[0] == "confirm" and _written(c) == seen
    result, found = places.rename(c, w["a"], w["t"].id, "new", conclude=_yes(c, w))
    assert result == "renamed"
    assert found["renames"] == {"node": w["t"].id, "type": "thread", "from": "t", "to": "new"}
    assert c.backend.get_node(w["t"].id).to_dict() == {**before, "name": "new"}
    entries = _since(c, seen[1])
    assert [e["event"] for e in entries] == ["step_up", "node.rename"]
    assert entries[1]["subject"] == w["t"].id and entries[1]["scope"] == w["p1"].id
    assert {k: entries[1]["details"][k] for k in ("type", "from", "name")} == {
        "type": "thread", "from": "t", "name": "new"}
    note = c.store.get(w["note"].id)
    assert note.scope == w["t"].id and note.lifecycle == w["note"].lifecycle
    assert c.backend.get_node(w["p1"].id).name == "one"


@pytest.mark.parametrize("name", ["T2", " t2", "t2 ", "é"])
def test_a_name_taken_beside_it_by_case_ends_or_composed_form_writes_nothing(c, w, name):
    c.nodes.create("thread", "é" if name == "é" else "t2", w["p1"], **w["mine"])
    assert _refused(c, w, name) == "name_taken"


def test_a_project_name_taken_beside_it_writes_nothing(c, w):
    assert _refused(c, w, "TWO", node=w["p1"]) == "name_taken"


def test_its_own_name_in_other_capitals_is_a_full_confirmed_rename(c, w):
    assert _rename(c, w, "T")[0] == "renamed" and c.backend.get_node(w["t"].id).name == "T"
    assert _rename(c, w, "T ")[0] == "renamed"


def test_the_same_name_as_given_is_same_and_writes_nothing_even_beside_a_twin(c, w):
    assert _refused(c, w, "t") == "same"
    c.backend.put_node(replace(w["t"], id=ulid()))  # a twin made before the name rule
    assert _refused(c, w, "t") == "same"
    assert places.rename(c, w["a"], w["t"].id, "t")[1]["node"].id == w["t"].id


def test_a_thread_takes_a_projects_name_and_a_name_in_another_project(c, w):
    c.nodes.create("thread", "elsewhere", w["p2"], **w["mine"])
    assert _rename(c, w, "one")[0] == "renamed"
    assert _rename(c, w, "elsewhere")[0] == "renamed"


def test_a_removed_siblings_name_is_free(c, w):
    gone = c.nodes.create("thread", "gone", w["p1"], **w["mine"])
    assert places.remove(c, w["a"], gone.id) == "removed"
    assert _rename(c, w, "gone")[0] == "renamed"


def test_the_inbox_the_personal_root_global_and_an_item_are_absent(c, w):
    inbox = c.nodes.inbox()
    assert inbox is not None
    for node in (inbox, c.nodes.user_root(), c.nodes.global_root(), w["note"]):
        assert _refused(c, w, "renamed", node=node) == "absent"
    assert places.rename(c, w["a"], ulid(), "x") == ("absent", None)


def test_a_grant_short_of_admin_over_everything_an_agent_and_a_token_are_absent(c, w):
    c.identity.grant_user("bob", name="bob", role="operator", scopes=["*"], **KW)
    assert _refused(c, w, "x", token=_person(c, "bob")) == "absent"
    c.identity.grant_user("bob", name="bob", role="admin", scopes=[w["p1"].id], **KW)
    assert _refused(c, w, "x", token=_person(c, "bob")) == "absent"
    agent = next(t for t in c.trust.principals() if t.client == "a1")
    assert _refused(c, w, "x", token=agent) == "absent"
    token = c.auth.mint(principal="interactive", owner=KW["actor"], client="cli", role="admin",
                        scopes=["*"], actor=KW["actor"], by_principal="interactive")
    assert _refused(c, w, "x", token=token) == "absent"
    c.identity.grant_user("bob", name="bob", role="admin", scopes=["*"], **KW)
    assert _rename(c, w, "x", token=_person(c, "bob"))[0] == "renamed"
    c.identity.grant_user("alice", name="alice", role="curator", scopes=["*"], **KW)
    assert _refused(c, w, "y") == "absent"  # her grant read again under the lock


def test_a_bad_shape_raises_before_any_read(c, w):
    for name in ("", "a/b", "a:b", "*", "x" * 256):
        with pytest.raises(InvalidName):
            places.rename(c, w["a"], w["t"].id, name)


def test_the_binding_holds_the_raw_names_and_matches_again_away_and_back(c, w):
    first = places.rename(c, w["a"], w["t"].id, "Foo")[1]["binding"]
    got = []
    result, _ = places.rename(c, w["a"], w["t"].id, "FOO", conclude=lambda f: got.append(
        f["binding"]) or (None if f["binding"] == first else "mismatch"))
    assert result == "unconfirmed" and got[0] != first and c.backend.get_node(w["t"].id).name == "t"
    assert _rename(c, w, "away")[0] == "renamed" and _rename(c, w, "t")[0] == "renamed"
    assert places.rename(c, w["a"], w["t"].id, "Foo")[1]["binding"] == first


def test_a_thread_of_the_name_made_between_the_legs_refuses_the_second(c, w):
    assert places.rename(c, w["a"], w["t"].id, "x")[0] == "confirm"
    c.nodes.create("thread", "x", w["p1"], **w["mine"])
    seen = _written(c)
    assert places.rename(c, w["a"], w["t"].id, "x", conclude=_yes(c, w)) == ("name_taken", None)
    assert _written(c) == seen


def test_two_renames_to_one_name_the_second_is_name_taken(c, w):
    t2 = c.nodes.create("thread", "t2", w["p1"], **w["mine"])
    assert _rename(c, w, "x")[0] == "renamed"
    assert _rename(c, w, "x", node=t2) == ("name_taken", None)
