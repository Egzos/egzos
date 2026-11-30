# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A person removes a place that holds things (rest.md §4.8, v0.7 §AP): the first request names
the counts and removes nothing; the second, with the confirm, removes the place, every place under
it and every item in them in one step, or nothing. Who made a place and whose an item is come from
the entry that made it; a place holding anything that is not the caller's answers `409`."""

from __future__ import annotations

import pytest
import test_remove_place as base

from egzos import places
from egzos.ledger import acting_for

c, door, sign, notes, KW = base.c, base.door, base.sign, base.notes, base.KW
_rm, _events, NOT_EMPTY = base._rm, base._events, base.NOT_EMPTY


@pytest.fixture
def alice(c, sign):
    c.identity.grant_user("bob", name="bob", role="operator", scopes=["*"], **KW)
    return sign("alice")


def _make(door, who, name, parent=None):
    body = {"type": "thread" if parent else "project", "name": name}
    if parent:
        body["parent"] = parent
    return door.post("/v1/scopes", headers=who, json=body).json()["node"]["id"]


def _save(door, who, scope, text="a note"):
    return door.post("/v1/items", headers=who, json={"body": text, "scope": scope}).json()["item"]


def _yes(door, who, node_id, first):
    return _rm(door, who, node_id, {"confirm": {"challenge": first["challenge"],
                                                "proof": "button"}})


def _tree(door, alice):
    top = _make(door, alice, "top")
    sub = _make(door, alice, "sub", top)
    return top, sub, [_save(door, alice, top)["id"], _save(door, alice, sub)["id"]]


def test_the_first_leg_counts_and_the_second_removes_everything_deepest_first(c, door, alice):
    top, sub, items = _tree(door, alice)
    first = _rm(door, alice, top).json()
    assert (first["result"], first["newly"]) == ("confirm", [])
    assert first["removes"] == {"node": top, "type": "project", "name": "top", "places": 1,
                                "items": 2}
    assert _events(c, "context.fetch")[-1]["details"]["removes"] == first["removes"]
    assert c.backend.get_node(top) and all(c.store.get(i) for i in items)  # nothing yet
    r = _yes(door, alice, top, first)
    assert (r.status_code, r.json()) == (200, {"result": "removed"})
    assert [e["subject"] for e in _events(c, "node.remove")] == [sub, top]
    assert sorted(e["subject"] for e in _events(c, "item.tombstone")) == sorted(items)
    assert _events(c, "step_up")[-1]["details"]["outcome"] == "confirmed"
    assert c.backend.get_node(top) is None and not any(c.store.get(i) for i in items)


def test_what_her_terminal_and_her_agent_made_is_hers(c, door, alice, sign):
    top = _make(door, sign("alice", "t1"), "top")
    with acting_for("user:alice"):
        mine = c.nodes.create("thread", "mine", c.backend.get_node(top), token=c.owner,
                              actor="agent:a1", principal="client")
    _save(door, sign("alice", "a1"), mine.id)
    assert places.maker(c.backend, top) == places.maker(c.backend, mine.id) == "user:alice"
    first = _rm(door, alice, top).json()
    assert first["removes"]["places"] == 1 and first["removes"]["items"] == 1
    assert _yes(door, alice, top, first).json() == {"result": "removed"}


def test_copies_are_whose_copy_entry_names(c, door, alice, sign):
    top, _, items = _tree(door, alice)
    theirs = _make(door, sign("bob"), "theirs")
    bobs = _save(door, sign("bob"), theirs)["id"]
    door.post(f"/v1/items/{bobs}/copy", headers=alice, json={"to": top})  # her copy is hers
    assert _rm(door, alice, top).json()["removes"]["items"] == 3
    door.post(f"/v1/items/{items[0]}/copy", headers=sign("bob"), json={"to": top})
    assert _rm(door, alice, top).content == NOT_EMPTY


@pytest.mark.parametrize("case", ["bobs_item", "bobs_place", "no_maker", "quarantined",
                                  "not_hers", "self_made"])
def test_what_is_not_hers_or_not_readable_is_never_removed(c, door, alice, sign, notes, case):
    top, sub, items = _tree(door, alice)
    if case == "bobs_item":
        _save(door, sign("bob"), sub)
    elif case == "bobs_place":
        _make(door, sign("bob"), "b", top)
    elif case == "no_maker":
        c.store.add(body="x", scope=c.backend.get_node(sub), token=c.owner, **KW)
    elif case == "quarantined":
        item = c.store.get(items[1])
        item.trust["status"] = "quarantined"
        c.backend.put(item)
    elif case == "self_made":
        top = notes.id
        _save(door, alice, top)
    r = _rm(door, sign("bob") if case == "not_hers" else alice, top)
    assert (r.status_code, r.content) == (409, NOT_EMPTY)
    assert not any("removes" in e["details"] for e in _events(c, "context.fetch"))


@pytest.mark.parametrize("change", ["add", "remove", "rename", "place", "move_out"])
def test_a_change_between_the_legs_concludes_mismatch_and_removes_nothing(c, door, alice, change):
    top, sub, items = _tree(door, alice)
    first = _rm(door, alice, top).json()
    if change == "add":
        _save(door, alice, sub)
    elif change == "remove":
        door.request("DELETE", f"/v1/items/{items[1]}", headers=alice)
    elif change == "rename":
        item = c.store.get(items[1])
        item.lifecycle["version"] += 1
        c.backend.put(item)
    elif change == "place":
        _make(door, alice, "more", top)
    else:
        other = _make(door, alice, "other")
        door.post(f"/v1/items/{items[1]}/move", headers=alice, json={"to": other})
    again = _yes(door, alice, top, first).json()
    assert again["result"] == "confirm" and again["challenge"] != first["challenge"]
    assert _events(c, "step_up")[-1]["details"]["reason"] == "mismatch"
    assert c.backend.get_node(top) and not _events(c, "node.remove")


def test_bobs_item_between_the_legs_answers_409_and_spends_nothing(c, door, alice, sign):
    top, sub, _ = _tree(door, alice)
    first = _rm(door, alice, top).json()
    _save(door, sign("bob"), sub)
    assert _yes(door, alice, top, first).content == NOT_EMPTY
    assert not _events(c, "step_up") and not c.backend.spend_challenge(first["challenge"])["spent"]


def test_a_terminal_asks_both_legs_and_concludes_none(c, door, alice, sign):
    top, _, _ = _tree(door, alice)
    t1 = sign("alice", "t1")
    first = _rm(door, t1, top).json()
    assert first["result"] == "confirm" and first["webauthn"] is None
    assert _yes(door, t1, top, first).json()["result"] == "confirm"
    assert _events(c, "step_up")[-1]["details"]["reason"] == "terminal"
    assert c.backend.get_node(top)
    assert _rm(door, sign("alice", "a1"), top).status_code == 404  # an agent: never


def test_her_uploads_go_with_it_and_anothers_are_left(c, door, alice, sign):
    top, _, _ = _tree(door, alice)
    mine, theirs = base._upload(door, alice, top), base._upload(door, sign("bob"), top)
    assert _yes(door, alice, top, _rm(door, alice, top).json()).json() == {"result": "removed"}
    assert [e["subject"] for e in _events(c, "upload.discard")] == [mine]
    assert not c.backend.get_upload(theirs)["discarded"]


def test_anothers_access_under_it_answers_409_for_every_caller(c, door, alice):
    top, sub, _ = _tree(door, alice)
    c.identity.grant_user("carol", name="carol", role="reader", scopes=[sub], **KW)
    assert _rm(door, alice, top).content == NOT_EMPTY


def test_the_bound_alone_answers_409_with_the_counts(c, door, alice, sign, monkeypatch):
    top, sub, _ = _tree(door, alice)
    monkeypatch.setattr(places, "REMOVE_MAX_ITEMS", 1)
    r = _rm(door, alice, top)
    assert (r.status_code, r.json()["removes"]["items"]) == (409, 2)
    assert _events(c, "context.fetch")[-1]["details"]["removes"]["items"] == 2
    _save(door, sign("bob"), sub)
    assert _rm(door, alice, top).content == NOT_EMPTY


def test_a_failure_in_the_middle_leaves_everything_as_it_was(c, door, alice, monkeypatch):
    top, sub, items = _tree(door, alice)
    first = _rm(door, alice, top).json()
    before = c.ledger.tail(1)[0]["seq"]

    def broken(*a, **k):
        raise RuntimeError("a write failed")
    monkeypatch.setattr(places, "_mark", broken)
    assert _yes(door, alice, top, first).status_code == 500
    assert c.ledger.tail(1)[0]["seq"] == before
    assert c.backend.get_node(sub) and all(c.store.get(i) for i in items)


def test_past_the_reading_limits_the_409_carries_no_counts_and_appends_nothing(
        c, door, alice, monkeypatch):
    top, sub, _ = _tree(door, alice)
    monkeypatch.setattr(places, "REMOVE_MAX_ITEMS", 0)
    monkeypatch.setattr(places, "REMOVE_READ_ITEMS", 1)
    fetches = len(_events(c, "context.fetch"))
    assert _rm(door, alice, top).content == NOT_EMPTY
    monkeypatch.setattr(places, "REMOVE_READ_ITEMS", 2)
    monkeypatch.setattr(places, "REMOVE_READ_PLACES", 1)
    assert _rm(door, alice, top).content == NOT_EMPTY
    assert len(_events(c, "context.fetch")) == fetches and c.backend.get_node(sub)


def test_a_failure_after_an_agents_file_is_set_aside_takes_its_bytes_back_out(
        c, door, alice, sign, monkeypatch):
    import test_holds as holds

    top = _make(door, alice, "top")
    kept = holds._file(c, door, sign("alice", "a1"), top)
    first = _rm(door, alice, top).json()
    seen = []

    def broken(*a, **k):
        seen.append(c.blobs._deleted_has(holds.SHA))
        raise RuntimeError("a write failed")
    monkeypatch.setattr(places, "_mark", broken)
    assert _yes(door, alice, top, first).status_code == 500
    assert seen == [True]  # the bytes were in the place for deleted bytes when it failed
    assert not c.blobs._deleted_has(holds.SHA) and c.backend.get_deleted(holds.SHA) is None
    assert _events(c, "blob.delete") == [] and c.store.get(kept) and c.backend.get_node(top)
