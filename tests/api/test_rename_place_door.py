# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A person renames a project or a thread at the door (rest.md §4.5, v0.7 §AK, §AQ):
`PATCH /v1/scopes/{id}` tests the caller first, then the body's shape and the name's, then the
node, answers §3's one refusal with one probe for each, `409 name_taken` only after them, and
renames in two requests whose second concludes only on what the first showed."""

from __future__ import annotations

import pytest
import test_rename_place_store as store

from egzos import _types as t
from egzos._ids import ulid
from egzos.serving import in_force

c, door, sign, w, KW = store.c, store.door, store.sign, store.w, store.KW
NOT_FOUND = b'{"error":"not_found"}'
TAKEN = b'{"error":"name_taken"}'
INVALID = b'{"error":"invalid_request"}'


def _rn(door, who, node_id, name, confirm=None):
    body = {"name": name} if confirm is None else {"name": name, "confirm": {
        "challenge": confirm["challenge"], "proof": "button"}}
    return door.patch(f"/v1/scopes/{node_id}", headers=who, json=body)


def _events(c, seq):
    return [e["event"] for e in store._since(c, seq)]


def _heads(r):
    return {k: v for k, v in r.headers.items() if k not in ("content-length", "date")}


def _challenges(c):
    return [e for e in c.ledger.tail(200) if e["event"] == "context.fetch"
            and e["details"].get("confirm_for") == "rename"]


def test_the_first_leg_names_what_it_renames_and_writes_nothing(c, door, sign, w):
    seen = store._written(c)
    first = _rn(door, sign("alice"), w["t"].id, "new").json()
    renames = {"node": w["t"].id, "type": "thread", "from": "t", "to": "new"}
    assert (first["result"], first["newly"], first["renames"]) == ("confirm", [], renames)
    entries = store._since(c, seen[1])
    assert [(e["event"], e["subject"]) for e in entries] == [("context.fetch", w["t"].id)]
    assert entries[0]["details"]["renames"] == renames and entries[0]["details"]["newly"] == []
    assert store._written(c)[0] == seen[0]


def test_the_second_leg_renames_and_a_path_names_the_place_by_its_new_name(c, door, sign, w):
    alice = sign("alice")
    first = _rn(door, alice, w["t"].id, "new").json()
    seq = store._written(c)[1]
    r = _rn(door, alice, w["t"].id, "new", first)
    assert (r.status_code, set(r.json())) == (200, {"node"})
    assert (r.json()["node"]["id"], r.json()["node"]["name"]) == (w["t"].id, "new")
    assert _events(c, seq) == ["step_up", "node.rename"]
    assert c.nodes.resolve_ref("one/new").id == w["t"].id and not c.nodes.resolve_ref("one/t")
    project = _rn(door, alice, w["p1"].id, "uno").json()
    assert _rn(door, alice, w["p1"].id, "uno", project).json()["node"]["name"] == "uno"


@pytest.mark.parametrize("body", [b"not a body", b"[]", b'{"name": "x", "other": 1}', b"{}",
                                  b'{"name": ""}', b'{"name": "a/b"}', b'{"name": "a:b"}',
                                  b'{"name": "*"}', b'{"name": 5}',
                                  b'{"name": "x", "confirm": {"proof": "none"}}'])
def test_a_bad_body_or_name_is_400_before_any_lookup(c, door, sign, w, body):
    seen = store._written(c)
    for node_id in (w["t"].id, "nothing"):
        r = door.patch(f"/v1/scopes/{node_id}", headers=sign("alice"), content=body)
        assert (r.status_code, r.content) == (400, INVALID)
    assert store._written(c) == seen


def _absent(c, door, sign):
    r = _rn(door, sign("alice"), ulid(), "x")
    probe = store._since(c, c.ledger.tail(2)[0]["seq"])[-1]
    return r, probe


def _same_refusal(c, door, r, node_id, absent):
    entry = c.ledger.tail(1)[0]
    assert (r.status_code, r.content, _heads(r)) == (404, NOT_FOUND, _heads(absent[0]))
    assert (entry["event"], entry["subject"], entry["details"]["ref"]) == (
        "context.fetch", None, node_id)
    read = ("items", "layers", "withheld")  # what the probe read; the rest names its caller
    assert {k: entry["details"][k] for k in read} == {k: absent[1]["details"][k] for k in read}


def _refused_callers(c, sign, w):
    token = c.auth.mint(principal="interactive", owner=KW["actor"], client="cli", role="admin",
                        scopes=["*"], actor=KW["actor"], by_principal="interactive")
    c.identity.grant_user("bob", name="bob", role="operator", scopes=["*"], **KW)
    c.identity.grant_user("carol", name="carol", role="admin", scopes=[w["p1"].id], **KW)
    return [sign("bob"), sign("carol"), sign("alice", "a1"), sign("alice", "t1"),
            {"Authorization": f"Bearer {token.secret}"}]


def test_every_caller_short_of_an_admin_over_everything_answers_one_refusal(c, door, sign, w):
    absent = _absent(c, door, sign)
    callers = _refused_callers(c, sign, w)
    seen = store._written(c)[0]
    for who in callers:
        seq = store._written(c)[1]
        r = _rn(door, who, w["t"].id, "x")
        assert len(_events(c, seq)) == 1
        _same_refusal(c, door, r, w["t"].id, absent)
    assert store._written(c)[0] == seen and not _challenges(c)


@pytest.mark.parametrize("body", [b"not a body", b"[]", b"{}", b'{"name": "x", "other": 1}',
                                  b'{"name": ""}', b'{"name": "a/b"}', b'{"name": 5}'])
def test_a_refused_caller_gets_the_refusal_whatever_its_body_holds(c, door, sign, w, body):
    absent = _absent(c, door, sign)
    callers = _refused_callers(c, sign, w)
    seen = store._written(c)[0]
    for who in callers:
        seq = store._written(c)[1]
        r = door.patch(f"/v1/scopes/{w['t'].id}", headers=who, content=body)
        assert len(_events(c, seq)) == 1 and r.headers.keys() == absent[0].headers.keys()
        _same_refusal(c, door, r, w["t"].id, absent)
    assert store._written(c)[0] == seen and not _challenges(c)


def test_a_terminal_concludes_no_second_leg_and_leaves_the_challenge_unspent(c, door, sign, w):
    absent = _absent(c, door, sign)
    first = _rn(door, sign("alice"), w["t"].id, "x").json()
    seq = store._written(c)[1]
    r = _rn(door, sign("alice", "t1"), w["t"].id, "x", first)
    _same_refusal(c, door, r, w["t"].id, absent)
    assert _events(c, seq) == ["context.fetch"]
    assert _rn(door, sign("alice"), w["t"].id, "x", first).json()["node"]["name"] == "x"


def test_every_node_that_is_not_a_project_or_a_thread_answers_one_refusal(c, door, sign, w):
    absent = _absent(c, door, sign)
    seen = store._written(c)[0]
    for node in (w["note"].id, c.nodes.inbox().id, c.nodes.user_root().id,
                 c.nodes.global_root().id, "nothing"):
        _same_refusal(c, door, _rn(door, sign("alice"), node, "x"), node, absent)
    assert store._written(c)[0] == seen


def test_the_same_name_answers_the_node_as_a_read_and_writes_nothing(c, door, sign, w):
    seen = store._written(c)
    r = _rn(door, sign("alice"), w["t"].id, "t")
    assert (r.status_code, set(r.json()), r.json()["node"]["name"]) == (200, {"node"}, "t")
    entries = store._since(c, seen[1])
    assert [(e["event"], e["subject"], e["details"]["items"]) for e in entries] == [
        ("context.fetch", w["t"].id, [])]
    assert store._written(c)[0] == seen[0] and not _challenges(c)


@pytest.mark.parametrize(("made", "name"), [("t2", "T2"), ("t2", " t2 "),
                                            ("é", "é")])
def test_a_name_taken_beside_it_is_409_after_every_refusal(c, door, sign, w, made, name):
    absent = _absent(c, door, sign)
    c.nodes.create("thread", made, w["p1"], **w["mine"])
    c.identity.grant_user("bob", name="bob", role="operator", scopes=["*"], **KW)
    _same_refusal(c, door, _rn(door, sign("bob"), w["t"].id, name), w["t"].id, absent)
    seen = store._written(c)
    r = _rn(door, sign("alice"), w["t"].id, name)
    assert (r.status_code, r.content) == (409, TAKEN)
    assert _heads(r) == _heads(absent[0]) and r.headers.keys() == absent[0].headers.keys()
    assert [(e["event"], e["subject"]) for e in store._since(c, seen[1])] == [
        ("context.fetch", None)]
    assert store._written(c)[0] == seen[0] and not _challenges(c)


def test_its_own_name_in_other_capitals_is_a_confirmed_rename(c, door, sign, w):
    alice = sign("alice")
    first = _rn(door, alice, w["t"].id, "T").json()
    assert first["renames"]["to"] == "T"
    assert _rn(door, alice, w["t"].id, "T", first).json()["node"]["name"] == "T"


@pytest.mark.parametrize("change", ["other name", "renamed meanwhile"])
def test_a_second_leg_on_another_name_answers_a_fresh_first_leg(c, door, sign, w, change):
    alice = sign("alice")
    first = _rn(door, alice, w["t"].id, "new").json()
    sent, now = "other", "t"
    if change == "renamed meanwhile":
        assert store._rename(c, w, "moved on")[0] == "renamed"
        sent, now = "new", "moved on"
    seen = store._written(c)
    again = _rn(door, alice, w["t"].id, sent, first).json()
    assert again["result"] == "confirm" and again["challenge"] != first["challenge"]
    assert again["renames"] == {"node": w["t"].id, "type": "thread", "from": now, "to": sent}
    assert _events(c, seen[1]) == ["step_up", "context.fetch"]
    assert c.ledger.tail(2)[0]["details"]["reason"] == "mismatch"
    assert store._written(c)[0] == seen[0]


def test_a_name_renamed_away_and_back_between_the_legs_concludes(c, door, sign, w):
    alice = sign("alice")
    first = _rn(door, alice, w["t"].id, "new").json()
    assert store._rename(c, w, "away")[0] == "renamed" and store._rename(c, w, "t")[0] == "renamed"
    assert _rn(door, alice, w["t"].id, "new", first).json()["node"]["name"] == "new"


def test_a_thread_of_the_name_made_between_the_legs_is_409_on_the_second(c, door, sign, w):
    alice = sign("alice")
    first = _rn(door, alice, w["t"].id, "new").json()
    c.nodes.create("thread", "new", w["p1"], **w["mine"])
    seen = store._written(c)
    r = _rn(door, alice, w["t"].id, "new", first)
    assert (r.status_code, r.content) == (409, TAKEN)
    assert _events(c, seen[1]) == ["context.fetch"] and store._written(c)[0] == seen[0]


def test_a_confirm_used_twice_concludes_once(c, door, sign, w):
    alice = sign("alice")
    first = _rn(door, alice, w["t"].id, "new").json()
    assert _rn(door, alice, w["t"].id, "new", first).status_code == 200
    seen = store._written(c)
    again = _rn(door, alice, w["t"].id, "newer", first).json()
    assert again["result"] == "confirm" and c.ledger.tail(2)[0]["details"]["outcome"] == "refused"
    assert store._written(c)[0] == seen[0] and c.backend.get_node(w["t"].id).name == "new"


@pytest.mark.parametrize("ready", [True, False])
def test_the_limits_name_the_rename_whatever_the_store_answers_of_who_made_a_place(
        c, monkeypatch, ready):
    monkeypatch.setattr(c.backend, "deleted_ready", lambda role=None: ready)
    assert "scopes.rename" in t.DOOR_FEATURES and "scopes.rename" in in_force(c)["features"]
    assert "items.rename" not in in_force(c)["features"]
