# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 1's bound on an agent's kept bytes, counted per agent over the uploads its
`Token.id` opened, on every backend, with the place for deleted bytes there and without it (a store
whose owner has not run the schema step): the same count in both, from a fixed number of reads.
It drops an index of the place through a backend's own connection or the owner's, so
`test_backend_agnostic.py` exempts it."""

from __future__ import annotations

import dataclasses
import hashlib
import logging

import pytest

from egzos._ids import ulid
from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import ContextItem, Node, Token
from egzos.store.blobs import BlobStore
from egzos.store.items import Store
from egzos.store.nodes import NodeService
from egzos.store.uploads import UPLOAD_TTL_SECONDS, TooManyBytes, Uploads

PLACE = Node(id=ulid(), type="project", name="p", parent=None)
ALICE = Token(id=principal_id(None, "alice"), principal="interactive", owner="user:alice",
              client="box", capabilities=["remember"], scopes=["*"])
AGENT = Token(id=principal_id("a1", "alice"), principal="client", owner="agent:a1", client="a1",
              capabilities=["remember"], scopes=["*"])
OTHER = dataclasses.replace(AGENT, id=principal_id("a2", "alice"), owner="agent:a2", client="a2")


@pytest.fixture(params=["present", "absent"])
def uploads(request, backend_name, where, make_backend, tmp_path):
    """The container's wiring on a store with the place there, or with its index of items by
    address dropped, as on a database whose owner has not run the schema step."""
    backend = make_backend()
    if request.param == "absent":
        if backend_name == "postgres":
            from psycopg.sql import SQL, Identifier

            where.owner.execute(SQL("DROP INDEX {}.items_sha256").format(Identifier(where.schema)))
        else:
            backend.db.execute("DROP INDEX items_sha256")
    assert backend.deleted_ready() is (request.param == "present")
    blobs = BlobStore(tmp_path / "blobs")
    ledger = Ledger(backend)
    now = [1_800_000_000.0]
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)
    # this fixture stands in for the trust engine: every caller covers every place
    store.covers = lambda token, node: True
    up = Uploads(backend, ledger, blobs, store, clock=lambda: now[0])
    up.now = now
    backend.put_node(PLACE)
    return up


def _open(uploads, token=AGENT, size=10, most=None):
    return uploads.open(token, scope=PLACE, name="n", mime="a/b", size=size, sha256="0" * 64,
                        kept_max=most)


def _add(uploads, token=AGENT, data=b"twelve bytes"):
    return uploads.add_file(token, scope=PLACE, name="n.txt", mime="text/plain", data=data,
                            key=None, tags=[])


def _copy(uploads, of, kind="artifact", **change):
    """A copy names its source's address and drops its approval (`trust._do_copy`)."""
    item = ContextItem(id=ulid(), kind=kind, scope=PLACE.id, content=dict(of.content),
                       provenance={"derived_from": of.id}, **change)
    uploads.backend.put(item)
    return item


def _set(uploads, item, **change):
    uploads.backend.put(dataclasses.replace(uploads.backend.get(item.id) or item, **change))


def test_an_open_or_orphaned_upload_counts_its_declared_size_until_it_is_discarded(uploads):
    record = _open(uploads)
    assert uploads.kept_bytes(AGENT) == 10
    uploads.backend.put_upload({**record, "staged": True})
    uploads.now[0] += UPLOAD_TTL_SECONDS  # an orphan still counts, a byteless one no longer
    _open(uploads, size=5)
    assert uploads.kept_bytes(AGENT) == 15
    uploads.now[0] += UPLOAD_TTL_SECONDS
    assert uploads.kept_bytes(AGENT) == 10
    assert uploads.discard(AGENT, record["id"], admin=False)
    assert uploads.kept_bytes(AGENT) == 0


def test_a_written_file_counts_while_it_or_a_live_copy_is_neither_removed_quarantined_nor_promoted(
        uploads):
    written = _add(uploads)
    assert uploads.kept_bytes(AGENT) == 12
    copy = _copy(uploads, written)
    again = _copy(uploads, copy)
    assert uploads.kept_bytes(AGENT) == 12  # a copy adds nothing of its own
    uploads.backend.tombstone(written.id)
    uploads.backend.tombstone(copy.id)
    assert uploads.kept_bytes(AGENT) == 12  # a live copy behind a removed one still counts
    _set(uploads, again, trust={"status": "quarantined"})
    assert uploads.kept_bytes(AGENT) == 0
    _set(uploads, again, trust={"status": "unverified"})
    _set(uploads, copy, provenance={**copy.provenance, "approved_by": "user:alice"})
    assert uploads.kept_bytes(AGENT) == 0  # a person's approval on the way ends the walk


def test_a_promoted_or_removed_file_makes_room(uploads):
    first, second = _add(uploads), _add(uploads, data=b"another file")
    assert uploads.kept_bytes(AGENT) == 24  # kept where the place is there, else staged
    assert {r["promoted"] for r in uploads.backend.list_uploads()} == {uploads._place()}
    _set(uploads, first, provenance={**first.provenance, "approved_by": "user:alice"},
         trust={"status": "verified"})
    uploads.backend.tombstone(second.id)
    assert uploads.kept_bytes(AGENT) == 0


def test_the_bound_is_per_agent_across_its_registrations_and_a_person_counts_toward_none(uploads):
    _add(uploads)
    _add(uploads, ALICE, b"a persons file")
    _open(uploads, ALICE, size=7)
    again = dataclasses.replace(AGENT, client="a1-again")  # a later registration: the same id
    assert uploads.kept_bytes(again) == 12
    assert uploads.kept_bytes(OTHER) == 0
    assert uploads.kept_bytes(ALICE) == 0
    _open(uploads, ALICE, size=1 << 40, most=1)  # a person's open is never bounded


def test_an_open_or_a_file_past_the_bound_is_refused_and_records_nothing(uploads):
    _add(uploads)
    _open(uploads, size=8, most=20)
    held = uploads.backend.list_uploads()
    with pytest.raises(TooManyBytes):
        _open(uploads, size=1, most=20)
    with pytest.raises(TooManyBytes):
        uploads.add_file(AGENT, scope=PLACE, name="n", mime="a/b", data=b"x", key=None, tags=[],
                         kept_max=20)
    assert uploads.backend.list_uploads() == held
    _open(uploads, OTHER, size=20, most=20)  # another agent's bound is its own


def test_the_count_reads_the_same_number_of_times_however_many_uploads_it_counts(
        uploads, monkeypatch):
    calls: list[str] = []
    for name in ("list_uploads", "items_naming_any", "query", "list_nodes", "get", "get_upload",
                 "items_naming", "upload_of", "copy_entry"):
        read = getattr(uploads.backend, name)
        monkeypatch.setattr(uploads.backend, name,
                            lambda *a, _n=name, _r=read, **k: calls.append(_n) or _r(*a, **k))
    _open(uploads)
    counts, added = [], 0
    for n in (10, 200):
        while added < n:  # written as an agent's file is, past what its person's 16 would let in
            added += 1
            item = ContextItem(id=ulid(), kind="artifact", scope=PLACE.id,
                               content={"sha256": hashlib.sha256(b"%d" % added).hexdigest()})
            uploads.backend.put(item)
            _copy(uploads, item)
            uploads.backend.put_upload({**_open(uploads, size=32), "staged": True,
                                        "item": item.id, "sha256": item.content["sha256"]})
        calls.clear()
        assert uploads.kept_bytes(AGENT) == 10 + 32 * n
        counts.append(list(calls))
    assert counts[0] == counts[1] and len(counts[0]) <= 4, counts  # NotIndexed reads nothing


def test_the_same_agent_for_another_person_counts_toward_a_bound_of_its_own(uploads):
    _add(uploads)
    for_bob = dataclasses.replace(AGENT, id=principal_id("a1", "bob"))
    assert uploads.kept_bytes(for_bob) == 0
    _open(uploads, for_bob, size=20, most=20)


def test_only_an_artifact_naming_the_address_keeps_it_counted(uploads):
    written = _add(uploads)
    _copy(uploads, written, kind="note")
    uploads.backend.tombstone(written.id)
    assert uploads.kept_bytes(AGENT) == 0


def test_a_file_in_another_place_is_counted_too(uploads):
    elsewhere = Node(id=ulid(), type="project", name="q", parent=None)
    uploads.backend.put_node(elsewhere)
    uploads.add_file(AGENT, scope=elsewhere, name="n.txt", mime="text/plain", data=b"twelve bytes",
                     key=None, tags=[])
    assert uploads.kept_bytes(AGENT) == 12


def test_a_long_chain_of_copies_is_walked_once(uploads, monkeypatch):
    reads = [0]

    class Counted(dict):
        def get(self, *a):
            reads[0] += 1
            return super().get(*a)

    chain = [_add(uploads)]
    for _ in range(2000):  # a copy of a copy of ..., each naming the one before
        chain.append(ContextItem(id=ulid(), kind="artifact", scope=PLACE.id, content={},
                                 provenance=Counted(derived_from=chain[-1].id)))
    monkeypatch.setattr(uploads.backend, "items_naming_any", lambda shas: chain[::-1])
    assert uploads.kept_bytes(AGENT) == 12
    assert reads[0] <= 3 * len(chain)


@pytest.mark.parametrize("spoiled", ["a copy of its file", "its own file", "another's note"])
def test_where_what_names_its_files_cannot_be_read_every_file_it_wrote_counts(
        uploads, backend_name, caplog, spoiled):
    """rest.md §4.4 item 1: one stored item whose document cannot be read never stops an agent's
    open; the bound counts every upload it wrote, which is never less than the true count."""
    first, second = _add(uploads), _add(uploads, data=b"another file")
    _add(uploads, OTHER, data=b"the other agent's")
    _set(uploads, first, trust={"status": "quarantined"})  # counted no longer, while it can be read
    assert (uploads.kept_bytes(AGENT), uploads.kept_bytes(OTHER)) == (12, 17)
    note = ContextItem(id=ulid(), kind="memory", scope=PLACE.id, content={"body": "a note"})
    uploads.backend.put(note)
    row = {"a copy of its file": _copy(uploads, second), "its own file": second,
           "another's note": note}[spoiled]
    mark = "%s" if backend_name == "postgres" else "?"
    with uploads.backend.atomic():
        uploads.backend.db.execute(f"UPDATE items SET doc = {mark} WHERE id = {mark}",
                                   ('{"a secret", "content": ' + second.content["sha256"], row.id))
    if spoiled == "another's note" and not uploads._place():
        # With no index of items by address the read is of every artifact, and a note is none.
        assert uploads.kept_bytes(AGENT) == 12
        return
    with caplog.at_level(logging.WARNING, logger="egzos.store.uploads"):
        assert uploads.kept_bytes(AGENT) == 24  # both files it wrote, the quarantined one too
        assert uploads.kept_bytes(AGENT) == 24
        _open(uploads, size=10, most=34)  # under the bound as counted: the open goes on
        with pytest.raises(TooManyBytes):
            _open(uploads, size=1, most=34)  # and past it: refused, never a failure
    said = [r.getMessage() for r in caplog.records]
    assert said == ["an agent's bound counted every file it wrote: what names their addresses "
                    "could not be read (JSONDecodeError)"]  # once, by its kind alone
    assert "secret" not in caplog.text and second.content["sha256"] not in caplog.text
    assert uploads.kept_bytes(ALICE) == 0  # a person's is still none


def test_a_store_that_does_not_answer_is_not_counted_as_everything(uploads, monkeypatch, caplog):
    """Only a document that cannot be read counts every file: a read the store failed stays that
    failure, so it is never answered as a refusal on the agent's bytes."""
    _add(uploads)
    name = "items_naming_any" if uploads._place() else "query"
    monkeypatch.setattr(uploads.backend, name,
                        lambda *a, **k: (_ for _ in ()).throw(ConnectionError("gone")))
    with caplog.at_level(logging.WARNING, logger="egzos.store.uploads"):
        with pytest.raises(ConnectionError):
            uploads.kept_bytes(AGENT)
        with pytest.raises(ConnectionError):
            _open(uploads, size=1, most=1)  # past the bound however counted: still that failure
    assert not caplog.records
