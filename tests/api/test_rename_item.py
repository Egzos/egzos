# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.5, "Renaming an item", at the door: `PATCH /v1/items/{id}` renames an unverified
item at once and a verified or promoted one behind the confirm, bound to the name as given, the
file it replaces and the item's version, scope and status (§4.2 item 3); a file name another
file there has answers `409` `name_taken` with the replace a save would get (v0.7 §AV (g)); and
a rename moves the version, so a confirm on the item opened before it concludes `mismatch`."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.container import OWNER, Container

KW = {"actor": OWNER, "principal": "interactive"}
NOT_FOUND = b'{"error":"not_found"}'


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path / "home")
    box.owner = box.init()
    root = box.nodes.user_root()
    box.a, box.b = (box.nodes.create("project", n, root, token=box.owner, **KW) for n in "ab")
    box.identity.grant_user("bob", name="Bob", role="reader", scopes=[box.b.id], **KW)
    box.dir = tmp_path
    return box


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


def _h(token):
    return {"Authorization": f"Bearer {token.secret}"}


def _file(c, name="a.pdf", data=b"one", scope=None):
    (c.dir / name).write_bytes(data)
    return c.store.add(file=Path(c.dir / name), scope=scope or c.a, token=c.owner, **KW)


def _note(c, body):
    return c.store.add(body=body, scope=c.a, token=c.owner, **KW)


def _promote(c, item):
    item = c.backend.get(item.id)
    item.provenance["approved_by"] = OWNER
    item.trust = {"status": "verified"}
    c.backend.put(item)
    return item


def _seq(c):
    return c.ledger.tail(1)[0]["seq"]


def _since(c, seq):
    return [e for e in c.backend.audit_iter() if e["seq"] > seq]


def _rn(door, item, body, token=None):
    return door.patch(f"/v1/items/{item.id}", headers=_h(token or door.owner), json=body)


def _confirm(r):
    assert r.status_code == 200 and r.json()["result"] == "confirm", r.content
    return {"challenge": r.json()["challenge"], "proof": "button"}


@pytest.fixture(autouse=True)
def _owner(c, door):
    door.owner = c.owner


def test_a_person_renames_an_unverified_file_at_once(c, door):
    item = _file(c)
    seq = _seq(c)
    r = _rn(door, item, {"name": "b.pdf", "confirm": {"challenge": "x", "proof": "button"}})
    assert r.status_code == 200
    assert r.json()["item"]["content"]["filename"] == "b.pdf"
    assert r.json()["item"]["lifecycle"]["version"] == item.lifecycle["version"] + 1
    assert [e["event"] for e in _since(c, seq)] == ["item.rename"]  # its confirm is ignored


def test_a_promoted_item_takes_the_confirm_and_names_what_it_renames(c, door):
    item = _promote(c, _file(c))
    seq = _seq(c)
    first = _rn(door, item, {"name": "b.pdf"})
    renames = {"item": item.id, "kind": "artifact", "from": "a.pdf", "to": "b.pdf"}
    assert first.json()["renames"] == renames and first.json()["newly"] == []
    [fetch] = _since(c, seq)
    assert fetch["details"]["confirm_for"] == "rename"
    assert fetch["details"]["renames"] == renames
    assert c.store.get(item.id).content["filename"] == "a.pdf"
    r = _rn(door, item, {"name": "b.pdf", "confirm": _confirm(first)})
    assert r.status_code == 200 and r.json()["item"]["content"]["filename"] == "b.pdf"
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch", "step_up", "item.rename"]


def test_a_rename_after_the_first_leg_saw_another_version_concludes_mismatch(c, door):
    item = _promote(c, _file(c))
    proof = _confirm(_rn(door, item, {"name": "b.pdf"}))
    bumped = c.backend.get(item.id)
    bumped.lifecycle["version"] += 1
    c.backend.put(bumped)
    again = _rn(door, item, {"name": "b.pdf", "confirm": proof})
    assert again.json()["result"] == "confirm"
    assert c.ledger.tail(2)[0]["details"]["outcome"] == "refused"
    assert c.store.get(item.id).content["filename"] == "a.pdf"


def test_a_second_leg_naming_another_name_concludes_mismatch(c, door):
    item = _promote(c, _file(c))
    proof = _confirm(_rn(door, item, {"name": "b.pdf"}))
    again = _rn(door, item, {"name": "c.pdf", "confirm": proof})
    assert again.json()["result"] == "confirm" and again.json()["renames"]["to"] == "c.pdf"
    assert c.store.get(item.id).content["filename"] == "a.pdf"


def _first(c, door, act, item):
    """The first leg of another confirmed act on `item`, and how its second leg is sent."""
    if act == "promote":
        url, body = f"/v1/items/{item.id}/promote", {}
        return _confirm(door.post(url, headers=_h(c.owner), json=body)), (url, body, "post")
    if act == "tombstone":
        url, body = f"/v1/items/{item.id}", {}
        r = door.request("DELETE", url, headers=_h(c.owner), json=body)
        return _confirm(r), (url, body, "delete")
    if act == "move":
        url, body = f"/v1/items/{item.id}/move", {"to": c.b.id}
        return _confirm(door.post(url, headers=_h(c.owner), json=body)), (url, body, "post")
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    pid = c.trust.move(item, c.b, token=agent, actor="bot")["proposal"]["id"]
    url, body = f"/v1/pending/{pid}/approve", {}
    return _confirm(door.post(url, headers=_h(c.owner), json=body)), (url, body, "post")


@pytest.mark.parametrize("act", ["promote", "tombstone", "move", "approve"])
def test_a_rename_between_the_legs_of_another_act_concludes_mismatch(c, door, act):
    # §4.6: the version a rename moves is bound by every confirm on an item.
    item = _file(c)
    if act == "tombstone":
        item = _promote(c, item)
    proof, (url, body, method) = _first(c, door, act, item)
    renamed = _rn(door, item, {"name": "b.pdf"})
    if renamed.json().get("result") == "confirm":
        renamed = _rn(door, item, {"name": "b.pdf", "confirm": _confirm(renamed)})
    assert renamed.status_code == 200
    seen = c.store.get(item.id)
    r = door.request(method.upper(), url, headers=_h(c.owner), json={**body, "confirm": proof})
    assert r.status_code == 200 and r.json()["result"] == "confirm", r.content
    assert c.ledger.tail(2)[0]["details"]["outcome"] == "refused"
    assert c.store.get(item.id).to_dict() == seen.to_dict()


def test_an_agent_gets_the_one_refusal(c, door):
    item = _file(c)
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    seq = _seq(c)
    r = door.patch(f"/v1/items/{item.id}", headers=_h(agent), content=b"not json")
    assert (r.status_code, r.content) == (404, NOT_FOUND)  # no body read
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]
    assert c.store.get(item.id).content["filename"] == "a.pdf"


def test_an_absent_or_quarantined_item_gets_the_same_refusal(c, door):
    item = _file(c)
    c.trust.quarantine(item, token=c.owner, actor=OWNER, reason="x")
    for target in (item.id, "01ABSENTABSENTABSENTABSENT"):
        r = door.patch(f"/v1/items/{target}", headers=_h(c.owner), json={"name": "b.pdf"})
        assert (r.status_code, r.content) == (404, NOT_FOUND)


def test_one_whose_grant_does_not_cover_the_place_gets_the_refusal_not_the_409(c, door):
    item, _other = _file(c), _file(c, "b.pdf", b"two")
    narrow = c.auth.mint(principal="interactive", owner=OWNER, client="tab", role="admin",
                         scopes=[c.b.id], actor=OWNER, by_principal="interactive")
    seq = _seq(c)
    r = door.patch(f"/v1/items/{item.id}", headers=_h(narrow), json={"name": "b.pdf"})
    assert (r.status_code, r.content) == (404, NOT_FOUND)
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]


def test_an_item_a_read_does_not_serve_its_caller_gets_the_refusal_as_its_read_does(c, door):
    tab = c.auth.mint(principal="interactive", owner=OWNER, client="tab", role="operator",
                      scopes=["*"], actor=OWNER, by_principal="interactive")
    item = _file(c, scope=c.nodes.user_root())
    seen = c.store.get(item.id).to_dict()
    for name in ("a.pdf", "b.pdf"):
        seq = _seq(c)
        read = door.get(f"/v1/items/{item.id}", headers=_h(tab))
        r = _rn(door, item, {"name": name}, tab)
        assert (read.status_code, read.content) == (r.status_code, r.content) == (404, NOT_FOUND)
        assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [
            ("context.fetch", []), ("context.fetch", [])]
    assert c.store.get(item.id).to_dict() == seen


def test_a_replace_of_an_agents_kept_file_with_the_same_bytes_keeps_them(c, door):
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    item = _file(c, "a.pdf", b"one")
    kept = c.uploads.add_file(agent, scope=c.a, name="b.pdf", mime="application/pdf",
                              data=b"one", key=None, tags=[])
    sha = item.content["sha256"]
    assert kept.content["sha256"] == sha
    r = _rn(door, item, {"name": "b.pdf", "replace": kept.id})
    assert r.status_code == 200 and c.store.get(kept.id) is None
    assert c.blobs.get(sha) == b"one" and c.backend.get_deleted(sha) is None
    assert not [e for e in c.backend.audit_iter() if e["event"] == "blob.delete"]


def test_the_same_name_reads_the_item(c, door):
    item = _file(c)
    seq = _seq(c)
    r = _rn(door, item, {"name": "a.pdf"})
    assert r.status_code == 200 and r.json()["item"]["id"] == item.id
    [read] = _since(c, seq)
    assert (read["event"], read["subject"], read["details"]["items"]) == (
        "context.fetch", item.id, [item.id])
    assert c.store.get(item.id).lifecycle == item.lifecycle


def test_a_rename_onto_a_taken_file_name_offers_the_replace(c, door):
    item, other = _file(c), _file(c, "b.pdf", b"two")
    seq = _seq(c)
    r = _rn(door, item, {"name": "B.pdf"})
    assert (r.status_code, r.content) == (409, json.dumps(
        {"error": "name_taken", "replace": other.id}, separators=(",", ":")).encode())
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]
    promoted = _promote(c, _file(c, "c.pdf", b"three"))
    proof = _confirm(_rn(door, promoted, {"name": "d.pdf"}))
    _file(c, "d.pdf", b"four")  # taken between the legs: 409, the challenge unspent
    seq = _seq(c)
    r = _rn(door, promoted, {"name": "d.pdf", "confirm": proof})
    assert r.status_code == 409 and [e["event"] for e in _since(c, seq)] == ["context.fetch"]


def test_a_rename_with_replace_removes_the_other(c, door):
    item, other = _file(c), _file(c, "b.pdf", b"two")
    seq = _seq(c)
    r = _rn(door, item, {"name": "b.pdf", "replace": other.id})
    assert r.status_code == 200 and r.json()["item"]["content"]["filename"] == "b.pdf"
    events = _since(c, seq)
    assert [e["event"] for e in events][:2] == ["item.rename", "item.tombstone"]
    assert events[0]["details"]["replaces"] == other.id
    assert events[1]["details"]["replaced_by"] == item.id
    assert c.store.get(other.id) is None


def test_a_promoted_items_rename_names_and_is_bound_to_its_replace(c, door):
    item, other = _promote(c, _file(c)), _file(c, "b.pdf", b"two")
    first = _rn(door, item, {"name": "b.pdf", "replace": other.id})
    assert first.json()["renames"]["replaces"] == other.id
    proof = _confirm(first)
    r = _rn(door, item, {"name": "b.pdf", "replace": other.id, "confirm": proof})
    assert r.status_code == 200 and c.store.get(other.id) is None


def test_a_rename_onto_a_taken_title_gets_a_number_and_the_confirm_survives_churn(c, door):
    _rn(door, _note(c, "one"), {"name": "Plan"})
    note = _promote(c, _note(c, "two"))
    first = _rn(door, note, {"name": "Plan"})
    assert first.json()["renames"]["to"] == "Plan (2)"
    _rn(door, _note(c, "three"), {"name": "Plan (2)"})  # another takes it between the legs
    r = _rn(door, note, {"name": "Plan", "confirm": _confirm(first)})
    assert r.status_code == 200 and r.json()["item"]["content"]["auto_title"] == "Plan (3)"
    assert r.json()["item"]["content"]["title_engine"] == "person"


@pytest.mark.parametrize("body", [{"name": "a‮b.pdf"}, {"name": ""}, {"name": 3}, {},
                                  {"name": "b.pdf", "other": 1}])
def test_a_body_or_name_of_the_wrong_shape_is_400_before_any_lookup(c, door, body):
    seq = _seq(c)
    r = door.patch("/v1/items/01ABSENTABSENTABSENTABSENT", headers=_h(c.owner), json=body)
    assert r.status_code == 400 and _since(c, seq) == []


def test_two_renames_onto_one_name_land_one_reading_under_the_lock(c, door, monkeypatch):
    one, two = _file(c, "one.pdf", b"1"), _file(c, "two.pdf", b"2")
    depths, held = [], c.uploads.held

    def under_the_lock(*a, **kw):
        depths.append(c.backend._depth)
        return held(*a, **kw)

    monkeypatch.setattr(c.uploads, "held", under_the_lock)
    answers = [_rn(door, i, {"name": "same.pdf"}).status_code for i in (one, two)]
    assert answers == [200, 409] and depths and all(d > 0 for d in depths)
    assert [c.store.get(i.id).content["filename"] for i in (one, two)] == ["same.pdf", "two.pdf"]
