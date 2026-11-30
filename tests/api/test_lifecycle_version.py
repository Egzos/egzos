# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""`lifecycle.version` goes up by one and `updated_at` moves on each mutation of an item
(context-item.md §6; #305): a move, a quarantine, a tombstone, one at a time or by a place's
removal. A refused, parked or repeated act moves neither. On sqlite, and on PostgreSQL when
`EGZOS_TEST_POSTGRES` names a database."""

from __future__ import annotations

import json

import pytest
import test_copy_entry as at_door

from egzos.backends.sqlite import SqliteBackend
from egzos.container import OWNER
from egzos.trust import TrustError

KW = {"actor": OWNER, "principal": "interactive"}
OLD = "2000-01-01T00:00:00Z"
c, door, sign = at_door.c, at_door.door, at_door.sign


def _stored(c, item_id):
    """The item's record as stored, a tombstoned one included (`get` reads it as absent)."""
    if isinstance(c.backend, SqliteBackend):
        rows = list(c.backend.db.execute("SELECT doc FROM items WHERE id = ?", (item_id,)))
    else:
        rows = c.backend._all("SELECT doc FROM items WHERE id = %s", (item_id,))
    return json.loads(rows[0][0])["lifecycle"]


def _aged(c, *bodies, scope=None):
    """Items saved at version 1, their `updated_at` set back so a move of it shows."""
    made = []
    for body in bodies:
        item = c.store.add(body=body, scope=scope, token=c.owner, **KW)
        item.lifecycle["updated_at"] = OLD
        c.backend.put(item)
        made.append(item.id)
    return made


def _project(c, name):
    return c.nodes.create("project", name, c.nodes.user_root(), token=c.owner, **KW)


def test_a_move_bumps_once_and_a_refused_one_not_at_all(c):
    a, b = _project(c, "a"), _project(c, "b")
    (note,) = _aged(c, "a note", scope=a)
    assert c.trust.move(c.store.get(note), b, token=c.owner, actor=OWNER)["gate"] == "silent"
    after = _stored(c, note)
    assert after["version"] == 2 and after["updated_at"] != OLD
    c.trust.quarantine(c.store.get(note), token=c.owner, actor=OWNER, reason="x")
    with pytest.raises(TrustError):
        c.trust.move(c.store.get(note), a, token=c.owner, actor=OWNER)
    assert _stored(c, note)["version"] == 3  # the quarantine's bump, and none for the refusal


def test_a_parked_move_bumps_nothing_and_its_approval_bumps_once(c):
    a, b = _project(c, "a"), _project(c, "b")
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[b.id], **KW)
    (note,) = _aged(c, "a note", scope=a)
    parked = c.trust.move(c.store.get(note), b, token=c.owner, actor=OWNER)
    still = _stored(c, note)
    assert parked["gate"] == "pending" and (still["version"], still["updated_at"]) == (1, OLD)
    c.trust.execute(parked["proposal"]["id"], token=c.owner, actor=OWNER)
    assert _stored(c, note)["version"] == 2 and _stored(c, note)["updated_at"] != OLD


def test_a_quarantine_bumps_the_item_and_each_derived_copy_once(c):
    a, b = _project(c, "a"), _project(c, "b")
    (note,) = _aged(c, "a note", scope=a)
    copy = c.trust.copy(c.store.get(note), b, token=c.owner, actor=OWNER)["item"].id
    assert _stored(c, note)["version"] == 1 and _stored(c, copy)["version"] == 1
    c.trust.quarantine(c.store.get(note), token=c.owner, actor=OWNER, reason="x")
    assert [_stored(c, i)["version"] for i in (note, copy)] == [2, 2]
    assert _stored(c, note)["updated_at"] != OLD
    with pytest.raises(TrustError):
        c.trust.quarantine(c.store.get(note), token=c.owner, actor=OWNER, reason="again")
    assert [_stored(c, i)["version"] for i in (note, copy)] == [2, 2]


def test_a_tombstone_bumps_once_and_a_second_bumps_nothing(c):
    (note,) = _aged(c, "a note")
    assert c.uploads.tombstone(c.owner, note) is not None
    after = _stored(c, note)
    assert (after["version"], after["tombstoned"]) == (2, True) and after["updated_at"] != OLD
    assert c.uploads.tombstone(c.owner, note) is None and c.backend.tombstone(note) is False
    assert _stored(c, note) == after


def test_a_place_removal_bumps_each_item_once(c, door, sign):
    alice = sign()
    top = door.post("/v1/scopes", headers=alice, json={"type": "project", "name": "top"})
    top = top.json()["node"]["id"]
    items = [door.post("/v1/items", headers=alice, json={"body": b, "scope": top}).json()
             ["item"]["id"] for b in ("one", "two")]
    first = door.request("DELETE", f"/v1/scopes/{top}", headers=alice).json()
    proof = {"confirm": {"challenge": first["challenge"], "proof": "button"}}
    assert door.request("DELETE", f"/v1/scopes/{top}", headers=alice, json=proof).json() == {
        "result": "removed"}
    assert [(_stored(c, i)["version"], _stored(c, i)["tombstoned"]) for i in items] == [
        (2, True), (2, True)]
