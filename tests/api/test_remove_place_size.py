# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A removal of a place that holds things (rest.md §4.8) costs a fixed number of store calls
whatever the number of its notes; one removal records at most a fixed number of an agent's files
for the place for deleted bytes, with no storage request, for the pass to copy, and writes at
most a fixed number of bytes of items; and an item quarantined between the two requests stops
it."""

from __future__ import annotations

import hashlib

import test_remove_place as base
import test_remove_place_holds as holds

from egzos import places

c, door, sign, notes, KW = base.c, base.door, base.sign, base.notes, base.KW
alice, _rm, _events, _yes = holds.alice, base._rm, base._events, holds._yes


def _calls(c, monkeypatch):
    """Every call to the backend's public methods, counted, whoever holds the backend."""
    seen = [0]
    for name in dir(type(c.backend)):
        real = getattr(c.backend, name)
        if name.startswith("_") or not callable(real):
            continue

        def counted(*a, _real=real, **k):
            seen[0] += 1
            return _real(*a, **k)
        monkeypatch.setattr(c.backend, name, counted)
    return seen


def _removal_calls(c, door, alice, n, monkeypatch):
    top = c.nodes.create("project", f"top{n}", c.nodes.user_root(), token=c.owner,
                         actor="user:alice", principal="interactive")
    with c.backend.atomic():
        for i in range(n):
            c.store.add(body=f"note {i}", scope=top, token=c.owner, actor="user:alice",
                        principal="interactive")
    first = _rm(door, alice, top.id).json()
    assert first["removes"]["items"] == n
    with monkeypatch.context() as m:
        seen = _calls(c, m)
        assert _yes(door, alice, top.id, first).json() == {"result": "removed"}
    return seen[0]


def test_a_removal_of_notes_makes_the_same_store_calls_whatever_their_number(
        c, door, alice, monkeypatch):
    monkeypatch.setattr(places, "REMOVE_MAX_ITEMS", 200)
    monkeypatch.setattr(places, "REMOVE_READ_ITEMS", 400)
    few, many = (_removal_calls(c, door, alice, n, monkeypatch) for n in (20, 200))
    assert many - few <= 4, (few, many)
    assert len(_events(c, "item.tombstone")) == 220 and c.ledger.verify()["ok"]


def _agent_files(c, door, sign, scope, n, start=0):
    agent = sign("alice", "a1")
    for i in range(start, start + n):
        data = f"an agent's file {i}\n".encode()
        upload = door.post("/v1/uploads", headers=agent, json={
            "scope": scope, "name": f"f{i}.txt", "mime": "text/plain", "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}).json()["upload"]
        assert door.put(f"/v1/uploads/{upload}", headers=agent, content=data).status_code == 200
        assert door.post("/v1/items", headers=agent, json={
            "upload": upload, "scope": scope, "kind": "artifact"}).status_code == 200


def test_one_removal_records_a_bounded_number_of_an_agents_files_and_the_pass_sets_them_aside(
        c, door, alice, sign, monkeypatch):
    top = holds._make(door, alice, "top")
    sub = holds._make(door, alice, "sub", top)
    _agent_files(c, door, sign, top, 30)
    _agent_files(c, door, sign, sub, 1, start=30)
    monkeypatch.setattr(places, "REMOVE_MAX_ASIDE_FILES", 30)
    r = _rm(door, alice, top)
    assert (r.status_code, r.json()["removes"]["items"]) == (409, 31)
    monkeypatch.setattr(places, "REMOVE_MAX_ASIDE_FILES", 31)
    first = _rm(door, alice, top).json()
    assert first["removes"]["items"] == 31
    asked: list[str] = []

    def counted(name, real):
        return lambda *a: asked.append(name) or real(*a)
    for name in ("get", "_intact", "set_aside", "_deleted_has", "_unpromote"):
        monkeypatch.setattr(c.blobs, name, counted(name, getattr(c.blobs, name)))
    assert _yes(door, alice, top, first).json() == {"result": "removed"}
    assert asked == []  # no storage request in the step, and no pass runs without a door's turn
    records = [c.backend.get_deleted(e["subject"]) for e in _events(c, "blob.delete")]
    assert len(records) == 31 and all(r["copied"] is False and not r["settled"] for r in records)
    c._deleted()  # the pass at the next open copies and settles them
    assert asked.count("set_aside") == 31 and asked.count("_unpromote") == 31
    records = [c.backend.get_deleted(r["sha256"]) for r in records]
    assert all(r["copied"] is True and r["settled"] for r in records)
    assert all(c.blobs._deleted_has(r["sha256"]) and c.blobs.get(r["sha256"]) is None
               for r in records)
    assert c.ledger.verify()["ok"]


def test_one_removal_writes_at_most_a_fixed_number_of_bytes_of_items(c, door, alice, monkeypatch):
    top = holds._make(door, alice, "top")
    for i in range(3):
        holds._save(door, alice, top, "x" * 1000 + str(i))
    monkeypatch.setattr(places, "REMOVE_MAX_ITEM_BYTES", 2500)
    r = _rm(door, alice, top)
    assert (r.status_code, r.json()["removes"]["items"]) == (409, 3)
    assert _events(c, "context.fetch")[-1]["details"]["removes"]["items"] == 3
    monkeypatch.setattr(places, "REMOVE_MAX_ITEM_BYTES", 10_000)
    first = _rm(door, alice, top).json()
    assert _yes(door, alice, top, first).json() == {"result": "removed"}
    assert len(_events(c, "item.tombstone")) == 3


def test_the_bytes_of_items_are_those_of_each_document_as_the_store_writes_it(c, door, alice):
    # rest.md §4.8: text outside ASCII counts as the bytes its document takes, never as characters.
    top = holds._make(door, alice, "top")
    item = c.store.get(holds._save(door, alice, top, "\u65e5\u672c\u8a9e \U0001f600 " * 40)["id"])
    counted = places.written_bytes([item])
    with c.backend.atomic():
        c.backend.tombstone(item.id)
    (stored,) = c.backend.db.execute("SELECT doc FROM items WHERE id = ?", (item.id,)).fetchone()
    assert counted == len(stored.encode())
    assert counted > 4 * len(item.content["body"])


def test_an_item_quarantined_between_the_requests_answers_409_and_spends_nothing(c, door, alice):
    top, sub, items = holds._tree(door, alice)
    first = _rm(door, alice, top).json()
    item = c.store.get(items[1])
    c.trust.quarantine(item, token=c.owner, actor="self", reason="a test")
    assert _yes(door, alice, top, first).content == base.NOT_EMPTY
    assert not _events(c, "step_up") and not c.backend.spend_challenge(first["challenge"])["spent"]
    assert c.backend.get_node(top) and not _events(c, "node.remove")
