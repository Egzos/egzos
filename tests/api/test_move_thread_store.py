# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A person moves a thread into another project in the store (rest.md §4.8, "Moving a thread",
v0.7 §AS): the node alone is written, with its new parent and nothing else, beside `node.move` and
the gate's entry; every rule that refuses writes nothing; who newly sees it is the gate's own
delta; and the write reads everything again under its lock."""

from __future__ import annotations

from dataclasses import replace

import pytest
import test_remove_place as base

from egzos import places
from egzos.store.items import StoreError

c, door, sign, KW = base.c, base.door, base.sign, base.KW


def _person(c, sub):
    return next(t for t in c.trust.principals()
                if t.owner == f"user:{sub}" and t.principal == "interactive")


def _agent(c, client_id):
    return next(t for t in c.trust.principals() if t.client == client_id)


def _register(c, client_id, scopes, kind="agent", sub="alice"):
    c.backend.put_agent_registration({
        "client_id": client_id, "sub": sub, "name": client_id, "kind": kind, "scopes": scopes,
        "capabilities": ["fetch", "remember", "organize"],
        "created_at": "2026-10-23T00:00:00Z", "revoked": False})


def _mint(c, scopes, principal="client"):
    return c.auth.mint(principal=principal, owner=KW["actor"], client="cli", role="operator",
                       scopes=scopes, actor=KW["actor"], by_principal="interactive")


@pytest.fixture
def w(c, sign):
    """Alice's two projects and a thread in the first holding one note of hers."""
    a = _person(c, "alice")
    mine = {"token": a, "actor": a.owner, "principal": "interactive"}
    root = c.nodes.user_root()
    p1 = c.nodes.create("project", "one", root, **mine)
    p2 = c.nodes.create("project", "two", root, **mine)
    t = c.nodes.create("thread", "t", p1, **mine)
    note = c.store.add(body="a note", scope=t, **mine)
    return {"a": a, "mine": mine, "p1": p1, "p2": p2, "t": t, "note": note}


def _written(c):
    nodes = sorted((n.id, n.parent) for n in c.backend.list_nodes())
    return nodes, c.ledger.tail(1)[0]["seq"]


def _since(c, seq):
    return [e for e in c.ledger.tail(200) if e["seq"] > seq]


def test_a_move_nobody_new_sees_writes_the_node_alone_its_parent_changed(c, w):
    before = c.backend.get_node(w["t"].id).to_dict()
    seq = c.ledger.tail(1)[0]["seq"]
    result, found = places.move(c, w["a"], w["t"].id, w["p2"].id)
    assert result == "moved" and found["newly"] == [] and found["from"] == w["p1"].id
    after = c.backend.get_node(w["t"].id).to_dict()
    assert after == {**before, "parent": w["p2"].id}
    entries = _since(c, seq)
    assert [e["event"] for e in entries] == ["gate.pass.silent", "node.move"]
    assert (entries[0]["subject"], entries[0]["scope"], entries[0]["details"]["reset"]) == (
        w["t"].id, w["p2"].id, [])  # events.md §1: the silent entry says what it reset, nothing
    assert {k: entries[1]["details"][k] for k in ("type", "name", "from", "to")} == {
        "type": "thread", "name": "t", "from": w["p1"].id, "to": w["p2"].id}
    note = c.store.get(w["note"].id)
    assert note.scope == w["t"].id and note.lifecycle == w["note"].lifecycle


def test_the_destination_its_own_parent_is_a_read_and_writes_nothing(c, w):
    seen = _written(c)
    result, found = places.move(c, w["a"], w["t"].id, w["p1"].id)
    assert result == "same" and found["node"].id == w["t"].id and _written(c) == seen


def _refused(c, w, to, token=None):
    seen = _written(c)
    result, _ = places.move(c, token or w["a"], w["t"].id, to.id)
    assert _written(c) == seen
    return result


def test_each_rule_refuses_with_one_answer_and_writes_nothing(c, w, monkeypatch):
    c.identity.grant_user("bob", name="bob", role="operator", scopes=["*"], **KW)
    bob = _person(c, "bob")
    root, inbox = c.nodes.user_root(), c.nodes.inbox()
    other = c.nodes.create("thread", "o", w["p2"], **w["mine"])
    assert _refused(c, w, w["p2"], bob) == "cannot_move"  # not the maker
    for to in (other, inbox, root):
        assert _refused(c, w, to) == "cannot_move"  # not a project
    monkeypatch.setattr(places, "REMOVE_MAX_ITEMS", 0)
    assert _refused(c, w, w["p2"]) == "cannot_move"  # past the bound
    monkeypatch.undo()
    c.store.add(body="his", scope=w["t"], token=bob, actor=bob.owner, principal="interactive")
    assert _refused(c, w, w["p2"]) == "cannot_move"  # another person's item


def test_a_quarantined_item_and_a_place_under_it_refuse(c, w):
    note = c.store.get(w["note"].id)
    note.trust = {**note.trust, "status": "quarantined"}
    c.backend.put(note)
    assert _refused(c, w, w["p2"]) == "cannot_move"
    note.trust = {**note.trust, "status": "unverified"}
    c.backend.put(note)
    c.nodes.create("thread", "sub", w["t"], **w["mine"])
    assert _refused(c, w, w["p2"]) == "cannot_move"


def test_a_project_and_a_thread_outside_a_project_or_the_inbox_do_not_move(c, w):
    loose = c.nodes.create("thread", "loose", c.nodes.user_root(), **w["mine"])
    for node in (w["p1"], loose):
        seen = _written(c)
        assert places.move(c, w["a"], node.id, w["p2"].id) == ("cannot_move", None)
        assert _written(c) == seen


def test_a_cycle_built_by_hand_refuses(c, w):
    c.backend.put_node(replace(w["p2"], parent=w["t"].id))
    assert _refused(c, w, c.backend.get_node(w["p2"].id)) == "cannot_move"


def test_a_destination_gone_or_not_covered_is_absent(c, w):
    assert places.remove(c, w["a"], w["p2"].id) == "removed"
    assert _refused(c, w, w["p2"]) == "absent"
    c.identity.grant_user("carol", name="carol", role="operator", scopes=[w["p1"].id], **KW)
    carol = _person(c, "carol")
    t = c.nodes.create("thread", "c", w["p1"], token=carol, actor=carol.owner,
                       principal="interactive")
    p3 = c.nodes.create("project", "three", c.nodes.user_root(), **w["mine"])
    seen = _written(c)
    assert places.move(c, carol, t.id, p3.id) == ("absent", None) and _written(c) == seen


def _examine(c, w, to=None, token=None):
    node = c.backend.get_node(w["t"].id)
    return places.examine(c, token or w["a"], node, to or w["p2"])


@pytest.mark.parametrize("where, newly, lost", [
    ("p1", False, True), ("p2", True, False), ("t", False, False), ("*", False, False)])
def test_who_newly_sees_it_for_a_token_on_each_place(c, w, where, newly, lost):
    t = _mint(c, ["*"] if where == "*" else [w[where].id])
    found = _examine(c, w)
    assert ([a["token"] for a in found["newly"]] == [t.id]) is newly
    assert ([a["token"] for a in found["lost"]] == [t.id]) is lost
    assert found["loses"] == 0  # a container token is not a grant nor a registration


def test_a_persons_grant_an_agent_and_a_terminal(c, w):
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    c.identity.grant_user("erin", name="erin", role="operator", scopes=[w["p1"].id], **KW)
    _register(c, "a2", [w["p2"].id])
    _register(c, "a3", [w["p1"].id])
    _register(c, "t2", [w["p2"].id], kind="terminal")
    found = _examine(c, w)
    assert sorted(a["token"] for a in found["newly"]) == sorted(
        [_person(c, "dave").id, _agent(c, "a2").id])
    assert sorted(a["token"] for a in found["lost"]) == sorted(
        [_person(c, "erin").id, _agent(c, "a3").id])
    assert found["loses"] == 1  # she sees her own agent; another's grant only an admin sees
    c.identity.grant_user("alice", name="alice", role="admin", scopes=["*"], **KW)
    assert _examine(c, w, token=_person(c, "alice"))["loses"] == 2


def test_a_caller_without_publish_moves_only_where_nobody_new_sees_it(c, w):
    c.identity.grant_user("alice", name="alice", capabilities=["fetch", "remember", "organize"],
                          scopes=["*"], **KW)
    a = _person(c, "alice")
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    assert _refused(c, w, w["p2"], a) == "short"
    p3 = c.nodes.create("project", "three", c.nodes.user_root(), **w["mine"])
    assert places.move(c, a, w["t"].id, p3.id)[0] == "moved"


@pytest.mark.parametrize("held, answer", [(["fetch", "organize"], "short"),
                                          (["fetch", "publish"], "absent"),
                                          (["organize", "publish"], "absent")])
def test_publish_organize_and_fetch_are_read_again_under_the_lock(c, w, held, answer):
    assert _widening(c, w)
    c.identity.grant_user("alice", name="alice", capabilities=held, scopes=["*"], **KW)
    assert _refused(c, w, w["p2"]) == answer


def _widening(c, w):
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    first = _examine(c, w)
    assert first["newly"]
    return lambda found: None if found["binding"] == first["binding"] else "mismatch"


def test_a_widening_move_writes_nothing_until_confirmed_then_appends_the_gate_first(c, w):
    conclude = _widening(c, w)
    seen = _written(c)
    assert places.move(c, w["a"], w["t"].id, w["p2"].id)[0] == "confirm" and _written(c) == seen
    result, found = places.move(c, w["a"], w["t"].id, w["p2"].id, conclude=conclude)
    assert result == "moved" and c.backend.get_node(w["t"].id).parent == w["p2"].id
    assert [e["event"] for e in _since(c, seen[1])] == ["gate.pass.confirmed", "node.move"]


def test_an_item_added_or_the_thread_moved_since_the_first_read_concludes_unconfirmed(c, w):
    conclude = _widening(c, w)
    c.store.add(body="another", scope=w["t"], **w["mine"])
    seen = _written(c)
    result, found = places.move(c, w["a"], w["t"].id, w["p2"].id, conclude=conclude)
    assert (result, found["reason"]) == ("unconfirmed", "mismatch") and _written(c) == seen
    conclude = _widening(c, w)
    p3 = c.nodes.create("project", "three", c.nodes.user_root(), **w["mine"])
    c.backend.put_node(replace(c.backend.get_node(w["t"].id), parent=p3.id))
    seen = _written(c)
    assert places.move(c, w["a"], w["t"].id, w["p2"].id, conclude=conclude)[0] == "unconfirmed"
    assert _written(c) == seen


def test_a_grant_added_on_the_destination_since_the_first_read_asks_first(c, w):
    assert _examine(c, w)["newly"] == []
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    seen = _written(c)
    assert places.move(c, w["a"], w["t"].id, w["p2"].id)[0] == "confirm" and _written(c) == seen


def test_the_callers_grant_ended_since_the_first_read_moves_nothing(c, w):
    assert _examine(c, w)["newly"] == []
    c.identity.revoke_user("alice", **KW)
    seen = _written(c)
    assert places.move(c, w["a"], w["t"].id, w["p2"].id) == ("absent", None)
    assert _written(c) == seen


def test_a_thread_her_agent_or_she_opened_in_the_inbox_moves_out_and_never_back(c, door, w, sign):
    inbox = c.nodes.inbox()
    for who, body in ((sign("alice", "a1"), "no place named"), (sign("alice"), "nor here")):
        r = door.post("/v1/items", headers=who, json={"body": body})
        thread = r.json()["item"]["scope"]
        assert c.backend.get_node(thread).parent == inbox.id
        assert places.move(c, w["a"], thread, w["p2"].id)[0] == "moved"
        assert c.backend.get_node(thread).parent == w["p2"].id
        assert places.move(c, w["a"], thread, inbox.id) == ("cannot_move", None)


def test_access_ticked_on_the_thread_itself_stays_and_its_new_project_is_not_removed(c, w):
    c.identity.grant_user("bob", name="bob", role="operator", scopes=["*"], **KW)
    _register(c, "b2", [w["t"].id], sub="bob")
    assert places.move(c, w["a"], w["t"].id, w["p2"].id)[0] == "moved"
    assert c.trust.covers(_agent(c, "b2"), c.backend.get_node(w["t"].id))
    assert places.survey(c, w["a"], c.backend.get_node(w["p2"].id)) is None


def test_after_a_move_a_save_lands_only_for_a_writer_covering_the_new_project(c, w):
    old = _mint(c, [w["p1"].id])
    assert places.move(c, w["a"], w["t"].id, w["p2"].id)[0] == "moved"
    new = _mint(c, [w["p2"].id])
    t = c.backend.get_node(w["t"].id)
    with pytest.raises(StoreError):
        c.store.add(body="x", scope=t, token=old, actor="bot", principal="client")
    assert c.store.add(body="x", scope=t, token=new, actor="bot", principal="client").scope == t.id


@pytest.mark.parametrize("name", ["t", "T", "  t ", "\u3000t"])
def test_a_thread_of_its_name_in_the_destination_refuses_by_case_and_ends(c, w, name):
    c.nodes.create("thread", name, w["p2"], **w["mine"])
    assert _refused(c, w, w["p2"]) == "name_taken"


def test_a_name_the_same_in_composed_form_refuses(c, w):
    composed, decomposed = "café", "café"
    c.backend.put_node(replace(c.backend.get_node(w["t"].id), name=composed))
    c.nodes.create("thread", decomposed.upper(), w["p2"], **w["mine"])
    assert _refused(c, w, w["p2"]) == "name_taken"


def test_a_thread_of_its_name_in_another_project_or_removed_does_not_refuse(c, w):
    p3 = c.nodes.create("project", "three", c.nodes.user_root(), **w["mine"])
    c.nodes.create("thread", "t", p3, **w["mine"])
    gone = c.nodes.create("thread", "T", w["p2"], **w["mine"])
    assert places.remove(c, w["a"], gone.id) == "removed"
    assert places.move(c, w["a"], w["t"].id, w["p2"].id)[0] == "moved"


def test_the_threads_own_name_does_not_refuse_its_move(c, w):
    assert places.move(c, w["a"], w["t"].id, w["p2"].id)[0] == "moved"
    assert places.move(c, w["a"], w["t"].id, w["p1"].id)[0] == "moved"


def test_a_grant_without_fetch_as_read_is_answered_cannot_move(c, w):
    c.nodes.create("thread", "t", w["p2"], **w["mine"])
    c.identity.grant_user("alice", name="alice", capabilities=["organize", "publish"],
                          scopes=["*"], **KW)
    node = c.backend.get_node(w["t"].id)
    assert places.examine(c, w["a"], node, w["p2"], holds=_person(c, "alice")) == "cannot_move"
    assert places.examine(c, w["a"], node, w["p2"]) == "name_taken"


@pytest.mark.parametrize("widens", [False, True])
def test_a_thread_of_its_name_made_between_the_legs_refuses_the_second(c, w, widens):
    conclude = _widening(c, w) if widens else None
    assert isinstance(_examine(c, w), dict)
    c.nodes.create("thread", "t", w["p2"], **w["mine"])
    seen = _written(c)
    assert places.move(c, w["a"], w["t"].id, w["p2"].id, conclude=conclude) == (
        "name_taken", None)
    assert _written(c) == seen and c.backend.get_node(w["t"].id).parent == w["p1"].id
