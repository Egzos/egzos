# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A removal of a place that holds things removes each item as removing that item alone does
(rest.md §4.8): the same decisions about its bytes, the same entries, in one valid chain, with
what the step read once under its lock; the first request reads outside the lock; and the
statements it makes grow by a small constant per item."""

from __future__ import annotations

import dataclasses
import hashlib
import itertools

import test_remove_place_holds as holds

from egzos import places

c, door, sign, alice, KW = holds.c, holds.door, holds.sign, holds.alice, holds.KW
#: rest.md §4.4: two files in one place do not have the same name; each file here has its own.
NAMES = itertools.count()
_make, _save, _rm, _yes, _events = holds._make, holds._save, holds._rm, holds._yes, holds._events


def _file(door, headers, scope, data, *, copy=None):
    sha = hashlib.sha256(data).hexdigest()
    uid = door.post("/v1/uploads", headers=headers, json={
        "scope": scope, "name": f"f{next(NAMES)}.txt", "mime": "text/plain", "size": len(data),
        "sha256": sha}).json()["upload"]
    assert door.put(f"/v1/uploads/{uid}", headers=headers, content=data).status_code == 200
    item = door.post("/v1/items", headers=headers, json={"upload": uid, "scope": scope,
                                                          "kind": "artifact"}).json()["item"]
    if copy:
        r = door.post(f"/v1/items/{item['id']}/copy", headers=headers, json={"to": copy})
        assert r.status_code == 200, r.text
    return sha


def _mixed(c, door, alice, sign, monkeypatch, name):
    """A place holding a note, her file, her agent's kept file, and her agent's staged file with
    its copy (two items naming one staged address), each file's bytes its own."""
    top = _make(door, alice, name)
    agent = sign("alice", "a1")
    _save(door, alice, top)
    shas = {"person": _file(door, alice, top, b"hers " + name.encode()),
            "kept": _file(door, agent, top, b"kept " + name.encode())}
    with monkeypatch.context() as m:  # written as before agents' files were kept: staged
        m.setattr(c.backend, "deleted_ready", lambda *a: False)
        c.uploads.place = None
        shas["staged"] = _file(door, agent, top, b"staged " + name.encode(),
                               copy=_make(door, alice, "copies", parent=top))  # §4.4: a name
    c.uploads.place = None
    return c.backend.get_node(top), {v: k for k, v in shas.items()}


def _shape(c, since, roles):
    """The entries after `since`, each with what names one item, one address or one place left
    out, and each address named by what it is."""
    out = []
    for e in c.ledger.tail(500):
        if e["seq"] <= since or e["event"] == "node.remove":
            continue
        d = {k: roles.get(v, v) for k, v in e["details"].items()
             if k not in ("item", "tombstone", "purge_after")}
        out.append((e["event"], e["actor"], e["principal"],
                    roles.get(e["subject"], "item" if e["event"] == "item.tombstone" else "?"), d))
    return out


def test_a_removal_appends_what_removing_each_item_alone_appends(
        c, door, alice, sign, monkeypatch):
    one, roles1 = _mixed(c, door, alice, sign, monkeypatch, "one")
    two, roles2 = _mixed(c, door, alice, sign, monkeypatch, "two")
    me = dataclasses.replace(c.owner, owner="user:alice")
    found = places.survey(c, me, one)
    assert found["removes"]["items"] == 5 and not found["over"]
    since = c.ledger.tail(1)[0]["seq"]
    with c.backend.atomic():
        places.remove_all(c, me, found)
    together = _shape(c, since, roles1)
    since = c.ledger.tail(1)[0]["seq"]
    for item in places.survey(c, me, two)["items"]:  # the same order, each alone
        assert c.uploads.tombstone(me, item.id) is not None
    alone = _shape(c, since, roles2)
    assert together == alone
    assert [e[0] for e in together].count("blob.delete") == 1  # her agent's kept file, aside
    assert sum("staged_deleted" in e[4] for e in together) == 1  # the last of the two staged
    assert c.ledger.verify()["ok"]


def test_a_rolled_back_removal_leaves_the_head_and_the_next_append_chains(
        c, door, alice, monkeypatch):
    top, _, items = holds._tree(door, alice)
    first = _rm(door, alice, top).json()
    head = c.ledger.tail(1)[0]

    def broken(*a, **k):
        raise RuntimeError("a write failed")
    with monkeypatch.context() as m:
        m.setattr(places, "_mark", broken)
        assert _yes(door, alice, top, first).status_code == 500
    assert c.ledger.tail(1)[0] == head and all(c.store.get(i) for i in items)
    again = _rm(door, alice, top).json()
    assert _yes(door, alice, top, again).json() == {"result": "removed"}
    assert c.ledger.verify()["ok"]


def test_the_first_request_reads_outside_the_lock_and_the_second_inside(
        c, door, alice, monkeypatch):
    import egzos.api.app as app

    top, _, _ = holds._tree(door, alice)
    seen, real = [], places.survey

    def watched(*a, **k):
        seen.append(c.backend._depth)
        return real(*a, **k)
    monkeypatch.setattr(app, "survey", watched)
    first = _rm(door, alice, top).json()
    assert _yes(door, alice, top, first).json() == {"result": "removed"}
    assert seen == [0, 1]


def _statements(c, door, alice, n):
    top = _make(door, alice, f"p{n}")
    sub = _make(door, alice, f"s{n}", top)
    for i in range(n):
        if i % 2:
            _save(door, alice, sub, f"note {i}")
        else:
            _file(door, alice, top, f"file {n} {i}".encode())
    count = []
    c.backend.db.set_trace_callback(lambda q: count.append(q))
    try:
        first = _rm(door, alice, top).json()
        count.clear()
        assert _yes(door, alice, top, first).json() == {"result": "removed"}
    finally:
        c.backend.db.set_trace_callback(None)
    return len(count)


def test_the_statements_of_a_removal_grow_by_a_small_constant_per_item(c, door, alice):
    few, more = _statements(c, door, alice, 4), _statements(c, door, alice, 16)
    assert (more - few) / 12 <= 4  # each item: who made it, its tombstone (read, write), its entry


def test_staged_bytes_another_place_still_names_stay(c, door, alice, sign, monkeypatch):
    top, elsewhere = _make(door, alice, "top"), _make(door, alice, "elsewhere")
    agent = sign("alice", "a1")
    with monkeypatch.context() as m:
        m.setattr(c.backend, "deleted_ready", lambda *a: False)
        c.uploads.place = None
        sha = _file(door, agent, top, b"staged once")
        [item] = c.backend.items_naming(sha)
        r = door.post(f"/v1/items/{item.id}/copy", headers=agent, json={"to": elsewhere})
        assert r.status_code == 200
    c.uploads.place = None
    assert _yes(door, alice, top, _rm(door, alice, top).json()).json() == {"result": "removed"}
    [entry] = _events(c, "item.tombstone")
    assert "staged_deleted" not in entry["details"] and sha in set(c.blobs._staged_names())
