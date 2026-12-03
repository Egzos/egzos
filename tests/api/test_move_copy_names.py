# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "A move and a copy of a file are held to it" (v0.7 §AV), at the door: a move or a
copy of a file onto a name a file its caller is shown already has there answers `409`
`name_taken` with §4's probe, and moves or copies nothing. A person names the file to replace,
and a copy takes another `name`; the confirm shows and is bound to both (§4.2 item 3)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.container import OWNER, Container
from egzos.identity import principal_id
from egzos.model import Token

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path / "home")
    box.owner = box.init()
    root = box.nodes.user_root()
    box.a, box.b = (box.nodes.create("project", n, root, token=box.owner, **KW) for n in "ab")
    box.dir = tmp_path
    return box


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


def _h(token):
    return {"Authorization": f"Bearer {token.secret}"}


def _file(c, scope, name="a.pdf"):
    (c.dir / name).write_bytes(b"one")
    return c.store.add(file=Path(c.dir / name), scope=scope, token=c.owner, **KW)


def _since(c, seq):
    return [e for e in c.backend.audit_iter() if e["seq"] > seq]


def _events(c, name):
    return [e for e in c.backend.audit_iter() if e["event"] == name]


def _taken(replace):
    return 409, json.dumps({"error": "name_taken", "replace": replace},
                           separators=(",", ":")).encode()


@pytest.mark.parametrize("act", ["move", "copy"])
@pytest.mark.parametrize("who", ["person", "agent"])
def test_a_silent_act_onto_a_taken_name_answers_409_and_moves_nothing(c, door, act, who):
    item, there = _file(c, c.a), _file(c, c.b)
    token = c.owner if who == "person" else c.auth.mint(
        principal="client", owner=OWNER, client="bot", role="operator", scopes=["*"],
        actor=OWNER, by_principal="interactive")
    seq = c.ledger.tail(1)[0]["seq"]
    r = door.post(f"/v1/items/{item.id}/{act}", headers=_h(token), json={"to": c.b.id})
    assert (r.status_code, r.content) == _taken(there.id if who == "person" else None)
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]
    assert c.store.get(item.id).scope == c.a.id


def test_a_move_that_no_longer_widens_by_the_second_leg_answers_409_and_moves_nothing(c, door):
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[c.b.id], **KW)
    item = _file(c, c.a)
    url, body = f"/v1/items/{item.id}/move", {"to": c.b.id}
    first = door.post(url, headers=_h(c.owner), json=body).json()
    there = _file(c, c.b)
    c.identity.revoke_user("bob", **KW)  # nobody new would see it now: the silent pass is due
    seq = c.ledger.tail(1)[0]["seq"]
    proof = {"challenge": first["challenge"], "proof": "button"}
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": proof})
    assert (r.status_code, r.content) == _taken(there.id)
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch"]
    assert c.store.get(item.id).scope == c.a.id


# -- the confirmed move and copy, `replace` and a copy's `name` (rest.md §4.4, §4.2) -------------
def _widens(c):
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[c.b.id], **KW)


def _confirm(r):
    assert r.status_code == 200 and r.json()["result"] == "confirm", r.content
    return {"challenge": r.json()["challenge"], "proof": "button"}


def _kept(c, scope, name="a.pdf"):
    """A file an agent's own upload wrote, kept, with the bytes `_file` writes."""
    agent = Token(id=principal_id("a1", "alice"), principal="client", owner="agent:a1",
                  client="a1", capabilities=["fetch", "remember", "organize"], scopes=["*"])
    c.backend.put_token(agent)
    return c.uploads.add_file(agent, scope=scope, name=name, mime="application/pdf",
                              data=b"one", key=None, tags=[])


@pytest.mark.parametrize("act", ["move", "copy"])
def test_a_widening_act_checks_the_name_before_the_challenge(c, door, act):
    _widens(c)
    item, there = _file(c, c.a), _file(c, c.b)
    url, body = f"/v1/items/{item.id}/{act}", {"to": c.b.id}
    seq = c.ledger.tail(1)[0]["seq"]
    r = door.post(url, headers=_h(c.owner), json=body)
    assert (r.status_code, r.content) == _taken(there.id)
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]
    c.backend.tombstone(there.id)
    proof = _confirm(door.post(url, headers=_h(c.owner), json=body))
    again = _file(c, c.b)  # taken between the legs
    seq = c.ledger.tail(1)[0]["seq"]
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": proof})
    assert (r.status_code, r.content) == _taken(again.id)
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch"]  # no `step_up`
    c.backend.tombstone(again.id)
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": proof})  # still unspent
    assert r.status_code == 200 and r.json()["result"] in ("moved", "copied"), r.content


@pytest.mark.parametrize("act", ["move", "copy"])
def test_a_widening_act_with_replace_names_it_on_the_first_leg_and_lands(c, door, act):
    _widens(c)
    item, there = _file(c, c.a), _file(c, c.b)
    url, body = f"/v1/items/{item.id}/{act}", {"to": c.b.id, "replace": there.id}
    first = door.post(url, headers=_h(c.owner), json=body)
    shown = {"item": there.id, "name": "a.pdf"}
    assert first.json()["replaces_file"] == shown
    assert [e for e in c.ledger.tail(5) if e["event"] == "context.fetch"][-1][
        "details"]["replaces_file"] == shown
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": _confirm(first)})
    assert r.status_code == 200, r.content
    landed = r.json()["item"]["id"]
    assert _events(c, f"item.{act}")[-1]["details"]["replaces"] == there.id
    assert _events(c, "item.tombstone")[-1]["details"]["replaced_by"] == landed
    assert c.store.get(there.id) is None


def test_a_replace_named_on_the_second_leg_only_concludes_mismatch(c, door):
    _widens(c)
    item = _file(c, c.a)
    url = f"/v1/items/{item.id}/move"
    proof = _confirm(door.post(url, headers=_h(c.owner), json={"to": c.b.id}))
    there = _file(c, c.b)
    r = door.post(url, headers=_h(c.owner),
                  json={"to": c.b.id, "replace": there.id, "confirm": proof})
    assert r.json()["result"] == "confirm" and r.json()["replaces_file"]["item"] == there.id
    step = _events(c, "step_up")[-1]["details"]
    assert (step["outcome"], step["reason"]) == ("refused", "mismatch")
    assert c.store.get(item.id).scope == c.a.id and c.store.get(there.id) is not None


def test_a_name_changed_on_the_second_leg_concludes_mismatch(c, door):
    _widens(c)
    c.store.add(body="Plan\n\nthere", scope=c.b, token=c.owner, **KW)
    note = c.store.add(body="Plan\n\nhere", scope=c.a, token=c.owner, **KW)
    url = f"/v1/items/{note.id}/copy"
    first = door.post(url, headers=_h(c.owner), json={"to": c.b.id, "name": "Plan"})
    assert first.json()["copies_as"] == "Plan (2)"  # the number a save would give
    r = door.post(url, headers=_h(c.owner),
                  json={"to": c.b.id, "name": "Other", "confirm": _confirm(first)})
    assert r.json()["result"] == "confirm" and r.json()["copies_as"] == "Other"
    assert _events(c, "step_up")[-1]["details"]["reason"] == "mismatch"
    assert not _events(c, "item.copy")
    r = door.post(url, headers=_h(c.owner),
                  json={"to": c.b.id, "name": "Other", "confirm": _confirm(r)})
    copy = r.json()["item"]
    assert (copy["content"]["auto_title"], copy["content"]["title_engine"]) == ("Other", "person")


def test_a_copy_under_another_name_lands_under_it_and_the_source_keeps_its_own(c, door):
    item = _file(c, c.a)
    body = {"to": c.a.id}
    assert door.post(f"/v1/items/{item.id}/copy", headers=_h(c.owner),
                     json=body).content == _taken(None)[1]  # its own source: no replace
    r = door.post(f"/v1/items/{item.id}/copy", headers=_h(c.owner),
                  json={**body, "name": "b.pdf", "replace": item.id})
    assert r.status_code == 200 and r.json()["item"]["content"]["filename"] == "b.pdf"
    assert c.store.get(item.id).content["filename"] == "a.pdf"
    assert _events(c, "item.copy")[-1]["details"]["filename"] == "b.pdf"


def test_a_widening_copy_with_replace_same_bytes_are_kept(c, door):
    _widens(c)
    item, there = _file(c, c.a), _kept(c, c.b)
    url, body = f"/v1/items/{item.id}/copy", {"to": c.b.id, "replace": there.id}
    first = door.post(url, headers=_h(c.owner), json=body)
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": _confirm(first)})
    sha = r.json()["item"]["content"]["sha256"]
    assert c.store.get(there.id) is None and c.blobs.get(sha) == b"one"
    assert c.backend.get_deleted(sha) is None and not _events(c, "blob.delete")


@pytest.mark.parametrize("act, extra, who", [
    ("copy", {"name": ""}, "person"), ("copy", {"name": "a\u202eb.pdf"}, "person"),
    ("copy", {"name": 7}, "person"), ("move", {"name": "b.pdf"}, "person"),
    ("copy", {"replace": ""}, "person"), ("copy", {"name": "b.pdf"}, "agent")])
def test_a_name_shaped_wrong_a_name_on_a_move_and_an_agents_name_are_400_first(
        c, door, act, extra, who):
    token = c.owner if who == "person" else c.auth.mint(
        principal="client", owner=OWNER, client="bot", role="operator", scopes=["*"],
        actor=OWNER, by_principal="interactive")
    seq = c.ledger.tail(1)[0]["seq"]
    r = door.post(f"/v1/items/absent/{act}", headers=_h(token), json={"to": c.b.id, **extra})
    assert r.status_code == 400 and not _since(c, seq)


def test_one_that_may_not_move_gets_the_refusal_not_the_409(c, door):
    item, _there = _file(c, c.a), _file(c, c.b)
    reader = c.auth.mint(principal="client", owner=OWNER, client="bot", role="reader",
                         scopes=["*"], actor=OWNER, by_principal="interactive")
    r = door.post(f"/v1/items/{item.id}/move", headers=_h(reader), json={"to": c.b.id})
    assert r.status_code == 404


def test_the_second_legs_name_check_reads_under_the_lock_and_one_lands(c, door, monkeypatch):
    _widens(c)
    one, two = _file(c, c.a), _file(c, c.nodes.create("thread", "t", c.a, token=c.owner, **KW))
    depths, held = [], c.trust.held

    def under_the_lock(*a, **kw):
        depths.append(c.backend._depth)
        return held(*a, **kw)

    monkeypatch.setattr(c.trust, "held", under_the_lock)
    proofs = [_confirm(door.post(f"/v1/items/{i.id}/move", headers=_h(c.owner),
                                 json={"to": c.b.id})) for i in (one, two)]
    answers = [door.post(f"/v1/items/{i.id}/move", headers=_h(c.owner),
                         json={"to": c.b.id, "confirm": p}).status_code
               for i, p in zip((one, two), proofs, strict=True)]
    assert answers == [200, 409] and depths and all(d > 0 for d in depths)
    assert [i.scope for i in map(c.store.get, (one.id, two.id))] == [c.b.id, two.scope]


@pytest.mark.parametrize("act, extra", [("move", "replace"), ("copy", "name")])
def test_a_second_leg_that_drops_its_field_on_a_taken_name_answers_409_first(c, door, act, extra):
    _widens(c)
    item, there = _file(c, c.a), _file(c, c.b)
    url = f"/v1/items/{item.id}/{act}"
    body = {"to": c.b.id, extra: there.id if extra == "replace" else "b.pdf"}
    first = door.post(url, headers=_h(c.owner), json=body)
    proof = _confirm(first)
    if act == "copy":
        assert [e for e in c.ledger.tail(5) if e["event"] == "context.fetch"][-1][
            "details"]["copies_as"] == first.json()["copies_as"] == "b.pdf"
    seq = c.ledger.tail(1)[0]["seq"]
    r = door.post(url, headers=_h(c.owner), json={"to": c.b.id, "confirm": proof})
    assert (r.status_code, r.content) == _taken(there.id)
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch"]  # no `step_up`
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": proof})  # still unspent
    assert r.status_code == 200 and r.json()["result"] in ("moved", "copied"), r.content
    assert (c.store.get(there.id) is None) == (act == "move")


def test_a_silent_move_with_replace_lands_and_removes_the_other_in_one_step(c, door):
    item, there = _file(c, c.a), _file(c, c.b)
    r = door.post(f"/v1/items/{item.id}/move", headers=_h(c.owner),
                  json={"to": c.b.id, "replace": there.id})
    assert r.status_code == 200 and r.json()["result"] == "moved", r.content
    assert _events(c, "item.move")[-1]["details"]["replaces"] == there.id
    assert _events(c, "item.tombstone")[-1]["details"]["replaced_by"] == item.id
    assert c.store.get(there.id) is None and c.store.get(item.id).scope == c.b.id


def test_a_move_that_no_longer_widens_by_the_second_leg_lands_with_its_replace(c, door):
    _widens(c)
    item = _file(c, c.a)
    url, body = f"/v1/items/{item.id}/move", {"to": c.b.id}
    proof = _confirm(door.post(url, headers=_h(c.owner), json=body))
    there = _file(c, c.b)
    c.identity.revoke_user("bob", **KW)  # nobody new would see it now: the silent pass is due
    r = door.post(url, headers=_h(c.owner), json={**body, "replace": there.id, "confirm": proof})
    assert r.status_code == 200 and r.json()["result"] == "moved", r.content
    assert _events(c, "item.move")[-1]["details"]["replaces"] == there.id
    assert _events(c, "item.tombstone")[-1]["details"]["replaced_by"] == item.id


def test_a_persons_copy_with_a_good_name_of_an_absent_item_gets_the_refusal(c, door):
    r = door.post("/v1/items/absent/copy", headers=_h(c.owner),
                  json={"to": c.b.id, "name": "b.pdf", "replace": "x"})
    assert r.status_code == 404
