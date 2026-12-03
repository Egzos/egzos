# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""What holds an address in the promoted store, and which removed file is an agent's (storage.md
§4 (a), (b), (c)), each file and copy made through the door, on sqlite and, when
`EGZOS_TEST_POSTGRES` names a database, on postgres, with `test_copy_entry.py`'s container, door
and sign-ins. An agent's file is kept by the door itself (rest.md §4.4 item 3): its bytes
promoted with its item and its upload's record saying so."""

from __future__ import annotations

import hashlib
import itertools
import logging

import pytest
import test_copy_entry as at_door

from egzos.container import OWNER
from egzos.model import ContextItem
from egzos.store import deleted
from egzos.store.deleted import agent_file, deletable, held

c, door, sign, places = at_door.c, at_door.door, at_door.sign, at_door.places
_confirmed, _copy, KW = at_door._confirmed, at_door._copy, at_door.KW

DATA = b"an agent's file\n"
SHA = hashlib.sha256(DATA).hexdigest()
#: rest.md §4.4: two files in one place do not have the same name; each file here has its own.
NAMES = itertools.count()


def _file(c, door, headers, scope, *, keep=False):
    """An artifact written from an upload through the door, its record saying it was kept where
    `keep` says."""
    opened = door.post("/v1/uploads", headers=headers, json={
        "scope": scope, "name": f"f{next(NAMES)}.txt", "mime": "text/plain", "size": len(DATA),
        "sha256": SHA})
    upload = opened.json()["upload"]
    assert door.put(f"/v1/uploads/{upload}", headers=headers, content=DATA).status_code == 200
    item = door.post("/v1/items", headers=headers, json={"upload": upload, "scope": scope,
                                                          "kind": "artifact"})
    item_id = item.json()["item"]["id"]
    assert not keep or c.backend.upload_of(item_id)["promoted"] is True
    return item_id


def _apart(c, place):
    """A thread of its own under `place`, for one copy: two files in one place do not have the
    same name (rest.md §4.4), and a copy keeps its source's."""
    parent = c.backend.get_node(getattr(place, "id", place))
    return c.nodes.create("thread", f"t{next(NAMES)}", parent, token=c.owner, **KW).id


def _naming(c):
    return {i.id: i for i in c.backend.items_naming(SHA)}


def _remove(door, sign, *ids):
    for item_id in ids:
        assert door.delete(f"/v1/items/{item_id}", headers=sign()).status_code == 200


class _Bounded(dict):
    """The items naming an address, failing the test where a walk reads more than ten sources."""

    reads = 0

    def get(self, key, default=None):
        self.reads += 1
        if self.reads > 10:
            pytest.fail("the walk did not end")
        return super().get(key, default)


def _container_token(c):
    token = c.auth.mint(principal="client", owner="agent:helper", client="helper",
                        role="operator", scopes=["*"], actor=OWNER, by_principal="interactive")
    return {"Authorization": f"Bearer {token.secret}"}


def _case(name, c, door, sign, places, older_agent_file):
    """The removed item each case names, made through the door; an agent's file no one kept is
    one written before agents' files were kept."""
    a, b, _ = places
    agent, alice = sign("helper"), sign()
    if name == "a person's own file":
        return _file(c, door, alice, a.id)
    if name == "an agent's file no one kept":
        token = c.identity.verify(agent["Authorization"].removeprefix("Bearer "))
        return older_agent_file(c.uploads, token, a, DATA).id
    if name == "a client container token's kept file":
        return _file(c, door, _container_token(c), a.id, keep=True)
    kept = _file(c, door, agent, a.id, keep=True)
    if name == "an agent's kept file":
        return kept
    if name == "an agent's kept file a person promoted":
        _confirmed(door, f"/v1/items/{kept}/promote", alice)
        return kept
    copy = _copy(door, agent, kept, _apart(c, a.id))["item"]["id"]
    if name == "an agent's copy of it":
        return copy
    if name == "an agent's copy of it after a person promoted it":
        _confirmed(door, f"/v1/items/{kept}/promote", alice)
        return copy
    if name == "a person's copy of an agent's copy of it":
        return _copy(door, alice, copy, _apart(c, a.id))["item"]["id"]
    persons = _copy(door, alice, kept, _apart(c, a.id))["item"]["id"]
    if name == "a person's copy of it":
        return persons
    if name == "an agent's copy of a person's copy of it":
        return _copy(door, agent, persons, _apart(c, a.id))["item"]["id"]
    parked = _copy(door, agent, kept, b.id)  # it widens, so a person approves it
    return _confirmed(door, f"/v1/pending/{parked['proposal']}/approve", alice)["item"]["id"]


AGENTS = ["an agent's kept file", "an agent's copy of it",
          "an agent's copy of a person's copy of it"]
NOT = ["a person's own file", "an agent's file no one kept", "a client container token's kept file",
       "an agent's kept file a person promoted", "an agent's copy of it after a person promoted it",
       "a person's copy of it", "a person's copy of an agent's copy of it",
       "a copy an agent proposed and a person approved"]


@pytest.mark.parametrize("name", AGENTS + NOT)
def test_a_removed_file_is_an_agents_where_an_agent_kept_or_copied_it_and_no_person_promoted(
        c, door, sign, places, name, older_agent_file):
    removed = _case(name, c, door, sign, places, older_agent_file)
    if name != "an agent's kept file a person promoted":  # that one takes the confirm
        _remove(door, sign, removed)
    assert agent_file(c.backend, _naming(c)[removed], _naming(c)) is (name in AGENTS)
    assert name in AGENTS or not deletable(c.backend, SHA, removing=_naming(c)[removed])


@pytest.mark.parametrize("shape", ["no copy entry", "a source outside the set",
                                   "a source at another address", "a cycle"])
def test_a_copy_with_no_entry_of_its_own_or_whose_chain_leaves_the_set_or_loops_is_no_agents(
        c, door, sign, places, shape):
    kept = _file(c, door, sign("helper"), places[0].id, keep=True)
    made = _copy(door, sign("helper"), kept, _apart(c, places[0].id))["item"]["id"]
    item = _naming(c)[made]
    if shape == "no copy entry":  # an item naming a source, which no copy of the door made
        item = ContextItem.from_dict({**item.to_dict(), "id": "i-hand"})
        c.backend.put(item)
    elif shape == "a source at another address":  # it is there, but not among the address's items
        source = _naming(c)[kept]
        c.backend.put(ContextItem.from_dict({**source.to_dict(), "content": {
            **source.content, "sha256": "b" * 64}}))
    else:
        source = {"a source outside the set": "i-gone", "a cycle": made}[shape]
        c.backend.put(ContextItem.from_dict({**item.to_dict(), "provenance": {
            **item.provenance, "derived_from": source}}))
        assert deleted.agent_copy(c.backend.copy_entry(made))  # its own entry is an agent's
    assert agent_file(c.backend, _naming(c)[item.id], _Bounded(_naming(c))) is False


def test_only_items_hold_an_address_and_a_removed_agents_file_holds_nothing(
        c, door, sign, places):
    a, _, _ = places
    kept = _file(c, door, sign("helper"), a.id, keep=True)
    copy = _copy(door, sign("helper"), kept, _apart(c, a.id))["item"]["id"]
    assert held(c.backend, SHA, but=kept) is True  # a live copy
    _remove(door, sign, copy)
    assert held(c.backend, SHA, but=kept) is False and held(c.backend, SHA) is True
    assert deletable(c.backend, SHA, removing=_naming(c)[kept]) is True  # it does not hold itself
    _remove(door, sign, kept)
    door.post("/v1/uploads", headers=sign(), json={  # an upload declaring the address
        "scope": a.id, "name": "g.txt", "mime": "text/plain", "size": len(DATA), "sha256": SHA})
    assert held(c.backend, SHA) is False and deletable(c.backend, SHA) is True
    quarantined = ContextItem.from_dict({**_naming(c)[kept].to_dict(), "id": "i-q",
                                         "status": "quarantined", "lifecycle": {}})
    c.backend.put(quarantined)
    assert held(c.backend, SHA) is True
    c.backend.tombstone("i-q")
    persons = _file(c, door, sign(), a.id)  # a person's file, removed, keeps its bytes
    _remove(door, sign, persons)
    assert held(c.backend, SHA, but="i-q") is True and deletable(c.backend, SHA) is False


def test_the_move_asks_of_the_removed_artifact_and_reads_only_the_places_lookups(
        c, door, sign, places, monkeypatch):
    a = places[0].id
    kept = _file(c, door, sign("helper"), a, keep=True)
    copy = _copy(door, sign("helper"), kept, _apart(c, a))["item"]["id"]
    again = _copy(door, sign("helper"), copy, _apart(c, a))["item"]["id"]
    _remove(door, sign, kept, copy, again)
    item, reads, upload_of = _naming(c)[again], [], c.backend.upload_of
    monkeypatch.setattr(c.backend, "upload_of", lambda i: reads.append(i) or upload_of(i))
    for name in ("get", "query", "list_nodes", "list_uploads", "get_upload", "audit_iter"):
        monkeypatch.setattr(c.backend, name, lambda *a, **k: pytest.fail("not a lookup"))
    for name in ("exists", "get", "_staged_names", "_deleted_names"):
        monkeypatch.setattr(c.blobs, name, lambda *a, **k: pytest.fail("not a lookup"))
    assert deletable(c.backend, SHA, removing=item) is True
    assert sorted(reads) == sorted([kept, copy, again])  # each item's upload is read once
    assert deletable(c.backend, "b" * 64, removing=item) is False  # not the address it names
    note = ContextItem.from_dict({**item.to_dict(), "kind": "note"})
    assert deletable(c.backend, SHA, removing=note) is False  # only an artifact sends bytes


@pytest.mark.parametrize("fails", ["items_naming", "upload_of", "copy_entry", "a document",
                                   "a record"])
def test_a_lookup_that_fails_keeps_the_bytes_and_is_logged_once_by_its_kind_alone(
        c, door, sign, places, caplog, monkeypatch, fails):
    a, _, _ = places
    kept = _file(c, door, sign("helper"), a.id, keep=True)
    copy = _copy(door, sign("helper"), kept, _apart(c, a.id))["item"]["id"]
    _remove(door, sign, kept, copy)
    item = _naming(c)[copy]
    assert deletable(c.backend, SHA, removing=item) is True
    if fails == "a document":  # one item naming the address whose text is not JSON
        mark = "%s" if type(c.backend).__name__ == "PostgresBackend" else "?"
        c.backend.db.execute(f"UPDATE items SET doc = {mark} WHERE id = {mark}",
                             ('{"secret text", "content": ' + SHA, kept))
        kind = "JSONDecodeError"
    elif fails == "a record":  # an upload record the walk cannot read
        monkeypatch.setattr(c.backend, "upload_of", lambda _: ["not", "a", "record"])
        kind = "AttributeError"
    else:  # any error of a lookup is raised as `Unread`, naming its kind
        monkeypatch.setattr(c.backend, fails, lambda _: (_ for _ in ()).throw(RuntimeError("x")))
        kind = "RuntimeError"
        with pytest.raises(deleted.Unread, match="^RuntimeError$"):
            held(c.backend, SHA)
    with caplog.at_level(logging.WARNING, logger=deleted.__name__):
        assert deletable(c.backend, SHA, removing=item) is False
        assert deletable(c.backend, SHA) is False
    assert [r.getMessage() for r in caplog.records] == [
        f"bytes were kept: what holds their address could not be read ({kind})"] * 2
    assert "secret" not in caplog.text and SHA not in caplog.text
