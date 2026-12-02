# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A person moves a thread into another project at the door (rest.md §4.8, "Moving a thread",
v0.7 §AS): `POST /v1/scopes/{id}/move` checks the caller before the body, the thread before the
body and the project as soon as `to` is read, answers §3's one refusal and `409 cannot_move` each
with one body, moves at once where nobody new sees the thread, and otherwise in two requests whose
second concludes only on what the first found."""

from __future__ import annotations

import pytest
import test_move_thread_store as store

from egzos import _types as t
from egzos import places
from egzos.serving import in_force
from egzos.trust import TrustError

c, door, sign, w, KW = store.c, store.door, store.sign, store.w, store.KW
NOT_FOUND = b'{"error":"not_found"}'
CANNOT = b'{"error":"cannot_move"}'


def _mv(door, who, node_id, to, confirm=None):
    body = {"to": to} if confirm is None else {"to": to, "confirm": {
        "challenge": confirm["challenge"], "proof": "button"}}
    return door.post(f"/v1/scopes/{node_id}/move", headers=who, json=body)


def _last(c):
    e = c.ledger.tail(1)[0]
    return e["event"], e.get("subject"), dict(e["details"])


def _events(c, seq):
    return [e["event"] for e in store._since(c, seq)]


def test_one_who_may_not_move_a_place_is_refused_before_the_body_is_read(c, door, sign, w):
    seen = store._written(c)
    cases = [(sign("alice", "a1"), w["t"].id), (sign("alice"), "nothing"),
             ({"Authorization": f"Bearer {store._mint(c, ['*']).secret}"}, w["t"].id)]
    c.identity.grant_user("bob", name="bob", capabilities=["fetch"], scopes=["*"], **KW)
    for who, node_id in [*cases, (sign("bob"), w["t"].id)]:
        r = door.post(f"/v1/scopes/{node_id}/move", headers=who, content=b"not a body")
        assert (r.status_code, r.content) == (404, NOT_FOUND)
        assert _last(c)[0] == "context.fetch"
    assert store._written(c)[0] == seen[0]


def test_absent_uncovered_and_a_widening_without_publish_answer_one_refusal_and_probe(
        c, door, sign, w):
    alice = sign("alice")
    c.identity.grant_user("carol", name="carol", role="operator", scopes=[w["p1"].id], **KW)
    carol = sign("carol")
    u = c.nodes.create("thread", "u", w["p2"], **w["mine"])
    gone = c.nodes.create("project", "gone", c.nodes.user_root(), **w["mine"])
    assert places.remove(c, w["a"], gone.id) == "removed"
    cases = [(alice, "nothing", w["p2"].id), (carol, u.id, w["p1"].id),
             (alice, w["t"].id, "nothing"), (alice, w["t"].id, gone.id),
             (alice, w["t"].id, "one"), (carol, w["t"].id, w["p2"].id)]
    probes = []
    nodes = store._written(c)[0]
    for who, node_id, to in cases:
        seq = store._written(c)[1]
        r = _mv(door, who, node_id, to)
        assert (r.status_code, r.content, len(_events(c, seq))) == (404, NOT_FOUND, 1)
        event, subject, details = _last(c)
        assert (event, subject, details.pop("ref")) == ("context.fetch", None, node_id)
        probes.append(details)
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    c.identity.grant_user("alice", name="alice", capabilities=["fetch", "remember", "organize"],
                          scopes=["*"], **KW)
    r = _mv(door, sign("alice"), w["t"].id, w["p2"].id)
    assert (r.status_code, r.content) == (404, NOT_FOUND)
    event, subject, details = _last(c)
    assert (event, subject, details.pop("ref")) == ("context.fetch", None, w["t"].id)
    assert all(p == details for p in probes)
    assert store._written(c)[0] == nodes


def test_every_rule_that_refuses_a_covered_thread_answers_one_409(c, door, sign, w, monkeypatch):
    c.identity.grant_user("bob", name="bob", role="operator", scopes=["*"], **KW)
    alice, other = sign("alice"), c.nodes.create("thread", "o", w["p2"], **w["mine"])
    cases = [(sign("bob"), w["p2"].id), (alice, other.id), (alice, c.nodes.inbox().id)]
    seen, answers = store._written(c)[0], []
    for who, to in cases:
        r = _mv(door, who, w["t"].id, to)
        answers.append((r.status_code, r.content, _last(c)))
    monkeypatch.setattr(places, "REMOVE_MAX_ITEMS", 0)
    r = _mv(door, alice, w["t"].id, w["p2"].id)
    answers.append((r.status_code, r.content, _last(c)))
    monkeypatch.undo()
    sub = c.nodes.create("thread", "sub", w["t"], **w["mine"])
    seen = [*seen, (sub.id, w["t"].id)]
    r = _mv(door, alice, w["t"].id, w["p2"].id)
    answers.append((r.status_code, r.content, _last(c)))
    assert answers[0][:2] == (409, CANNOT) and answers[0][2][:2] == ("context.fetch", w["t"].id)
    assert all(a == answers[0] for a in answers)
    assert store._written(c)[0] == sorted(seen)


def test_a_move_nobody_new_sees_is_done_in_one_request(c, door, sign, w):
    seq = store._written(c)[1]
    r = _mv(door, sign("alice"), w["t"].id, w["p2"].id)
    body = r.json()
    assert (r.status_code, set(body)) == (200, {"result", "node", "from", "loses"})
    assert (body["result"], body["from"], body["loses"]) == ("moved", w["p1"].id, 0)
    assert (body["node"]["id"], body["node"]["parent"]) == (w["t"].id, w["p2"].id)
    assert _events(c, seq) == ["gate.pass.silent", "node.move"]


def test_its_own_parent_answers_the_node_as_a_read(c, door, sign, w):
    seen = store._written(c)
    r = _mv(door, sign("alice"), w["t"].id, w["p1"].id)
    assert (r.status_code, set(r.json()), r.json()["node"]["id"]) == (200, {"node"}, w["t"].id)
    assert store._written(c)[0] == seen[0] and _events(c, seen[1]) == ["context.fetch"]
    assert _last(c)[1] == w["t"].id


def test_a_widening_move_names_who_newly_sees_it_then_moves_on_the_confirm(c, door, sign, w):
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    alice, seq = sign("alice"), store._written(c)[1]
    first = _mv(door, alice, w["t"].id, w["p2"].id).json()
    assert (first["result"], first["newly"]) == ("confirm", ["dave"])
    assert first["moves"] == {"node": w["t"].id, "name": "t", "from": w["p1"].id,
                              "to": w["p2"].id, "items": 1}
    assert _last(c)[2]["moves"] == first["moves"] and _events(c, seq) == ["context.fetch"]
    assert c.backend.get_node(w["t"].id).parent == w["p1"].id
    seq = store._written(c)[1]
    r = _mv(door, alice, w["t"].id, w["p2"].id, first)
    assert (r.json()["result"], r.json()["from"]) == ("moved", w["p1"].id)
    assert _events(c, seq) == ["step_up", "gate.pass.confirmed", "node.move"]
    gate = store._since(c, seq)[1]["details"]
    assert gate["audience_delta"] == [store._person(c, "dave").id]


@pytest.mark.parametrize("change", ["item", "newly", "loses", "nobody"])
def test_a_change_between_the_two_requests_answers_a_fresh_first_request(c, door, sign, w,
                                                                         change):
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    alice = sign("alice")
    first = _mv(door, alice, w["t"].id, w["p2"].id).json()
    if change == "item":
        c.store.add(body="another", scope=w["t"], **w["mine"])
    elif change == "newly":  # a second grant that would newly see it
        c.identity.grant_user("erin", name="erin", role="operator", scopes=[w["p2"].id], **KW)
    elif change == "loses":  # one who would lose sight of it
        c.identity.grant_user("erin", name="erin", role="operator", scopes=[w["p1"].id], **KW)
    else:
        c.identity.revoke_user("dave", **KW)
    seen = store._written(c)[0]
    again = _mv(door, alice, w["t"].id, w["p2"].id, first).json()
    assert again["result"] == "confirm" and again["challenge"] != first["challenge"]
    assert sorted(again["newly"]) == {"newly": ["dave", "erin"], "nobody": []}.get(
        change, ["dave"])
    assert store._written(c)[0] == seen
    assert c.ledger.tail(2)[0]["details"]["reason"] == "mismatch"
    seq = store._written(c)[1]
    assert _mv(door, alice, w["t"].id, w["p2"].id, again).json()["result"] == "moved"
    gate = "gate.pass.silent" if change == "nobody" else "gate.pass.confirmed"
    assert _events(c, seq) == ["step_up", gate, "node.move"]


def test_a_rule_that_refuses_on_the_second_request_leaves_the_challenge_unspent(
        c, door, sign, w, monkeypatch):
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    alice = sign("alice")
    first = _mv(door, alice, w["t"].id, w["p2"].id).json()
    monkeypatch.setattr(places, "REMOVE_MAX_ITEMS", 0)
    r = _mv(door, alice, w["t"].id, w["p2"].id, first)
    assert (r.status_code, r.content) == (409, CANNOT)
    monkeypatch.undo()
    assert _mv(door, alice, w["t"].id, w["p2"].id, first).json()["result"] == "moved"


def test_a_proposal_parked_into_the_thread_is_stale_once_the_move_changed_its_audience(c, w):
    c.identity.grant_user("erin", name="erin", role="operator", scopes=[w["p1"].id], **KW)
    o = c.nodes.create("thread", "o", w["p2"], **w["mine"])
    note = c.store.add(body="elsewhere", scope=o, **w["mine"])
    agent = store._mint(c, ["*"])
    parked = c.trust.move(note, w["t"], token=agent, actor=agent.owner)
    p3 = c.nodes.create("project", "three", c.nodes.user_root(), **w["mine"])
    assert places.move(c, w["a"], w["t"].id, p3.id)[0] == "moved"
    with pytest.raises(TrustError):
        c.trust.execute(parked["proposal"]["id"], token=c.owner, actor=c.owner.owner)
    assert c.backend.get_proposal(parked["proposal"]["id"])["status"] == "stale"


def test_a_proposal_out_of_the_thread_is_stale_once_the_move_changed_its_delta(c, w):
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    c.identity.grant_user("erin", name="erin", role="operator",
                          scopes=[w["p1"].id, w["p2"].id], **KW)
    o = c.nodes.create("thread", "o", w["p2"], **w["mine"])
    note = c.store.add(body="outbound", scope=w["t"], **w["mine"])
    agent = store._mint(c, ["*"])
    parked = c.trust.move(note, o, token=agent, actor=agent.owner)
    assert parked["gate"] == "pending"
    p3 = c.nodes.create("project", "three", c.nodes.user_root(), **w["mine"])
    assert places.move(c, w["a"], w["t"].id, p3.id)[0] == "moved"
    with pytest.raises(TrustError):
        c.trust.execute(parked["proposal"]["id"], token=c.owner, actor=c.owner.owner)
    assert c.backend.get_proposal(parked["proposal"]["id"])["status"] == "stale"
    said = [e["details"]["reason"] for e in c.ledger.tail(3) if e["event"] == "approval.stale"]
    assert said == ["who would newly see it changed since the proposal (TOCTOU)"]  # not "manifest"
    assert c.backend.get(note.id).scope == w["t"].id


def test_a_terminal_asks_both_requests_and_moves_nothing(c, door, sign, w):
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    t1 = sign("alice", "t1")
    first = _mv(door, t1, w["t"].id, w["p2"].id).json()
    again = _mv(door, t1, w["t"].id, w["p2"].id, first).json()
    assert (first["result"], again["result"]) == ("confirm", "confirm")
    assert c.ledger.tail(2)[0]["details"]["reason"] == "terminal"
    assert c.backend.get_node(w["t"].id).parent == w["p1"].id


@pytest.mark.parametrize("ready", [True, False])
def test_the_limits_name_the_move_only_where_the_store_answers_who_made_a_place(c, monkeypatch,
                                                                              ready):
    monkeypatch.setattr(c.backend, "deleted_ready", lambda role=None: ready)
    assert "scopes.move" in t.DOOR_FEATURES
    assert ("scopes.move" in in_force(c)["features"]) is ready


TAKEN = b'{"error":"name_taken"}'


def _heads(r):
    return {k: v for k, v in r.headers.items() if k not in ("content-length", "date")}


def test_a_thread_of_its_name_in_the_project_answers_409_name_taken_as_cannot_move_does(
        c, door, sign, w, monkeypatch):
    alice = sign("alice")
    monkeypatch.setattr(places, "REMOVE_MAX_ITEMS", 0)
    cannot = _mv(door, alice, w["t"].id, w["p2"].id)
    monkeypatch.undo()
    c.nodes.create("thread", " T", w["p2"], **w["mine"])
    seen = store._written(c)
    r = _mv(door, alice, w["t"].id, w["p2"].id)
    assert (r.status_code, r.content) == (409, TAKEN) and _heads(r) == _heads(cannot)
    entries = store._since(c, seen[1])
    assert [(e["event"], e["subject"]) for e in entries] == [("context.fetch", w["t"].id)]
    assert store._written(c)[0] == seen[0]


def test_a_thread_of_its_name_made_after_the_first_request_refuses_the_confirmed_second(
        c, door, sign, w):
    c.identity.grant_user("dave", name="dave", role="operator", scopes=[w["p2"].id], **KW)
    alice = sign("alice")
    first = _mv(door, alice, w["t"].id, w["p2"].id).json()
    assert first["result"] == "confirm"
    c.nodes.create("thread", "t", w["p2"], **w["mine"])
    seen = store._written(c)
    r = _mv(door, alice, w["t"].id, w["p2"].id, first)
    assert (r.status_code, r.content) == (409, TAKEN)
    assert _events(c, seen[1]) == ["context.fetch"]
    assert store._written(c)[0] == seen[0] and c.backend.get_node(w["t"].id).parent == w["p1"].id
