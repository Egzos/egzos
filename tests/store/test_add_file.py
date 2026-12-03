# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.7's `egzos_add_file` on every backend and blob store: open, bytes and item commit in
one block, a person's bytes promoted in it and a kept agent's too, and a call that fails leaves no
upload, no item, no entry, nothing staged and no copy in the promoted store that nothing holds."""

from __future__ import annotations

import contextlib
import hashlib
import logging
from collections.abc import Callable
from typing import Any

import pytest

from egzos._ids import ulid
from egzos._types import NotIndexed, StorageBusy
from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import ContextItem, Node, Token
from egzos.store.items import Store, StoreError
from egzos.store.nodes import NodeService
from egzos.store.uploads import AGENT_BYTELESS_MAX, MAX_HELD, TooManyUploads, Uploads

DATA = b"a small file"
SHA = hashlib.sha256(DATA).hexdigest()
PLACE = Node(id=ulid(), type="project", name="p", parent=None)
ALICE = Token(id=principal_id(None, "alice"), principal="interactive", owner="user:alice",
              client="box", capabilities=["remember"], scopes=["*"])
AGENT = Token(id=principal_id("a1", "alice"), principal="client", owner="agent:a1", client="a1",
              capabilities=["remember"], scopes=["*"])
WHO = {"a person": ALICE, "an agent": AGENT}


class Boom(BaseException):
    """A write failing inside the call's block, of any kind, an interrupt's included."""


def _raise(*_: Any, **__: Any) -> None:
    raise Boom


def _uploads(make_backend: Callable[[], Any], blobs: Any) -> Uploads:
    """The container's wiring: a staged delete waits for its act's COMMIT, then re-checks."""
    backend = make_backend()
    ledger = Ledger(backend)
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)
    # this fixture stands in for the trust engine: every caller covers every place
    store.covers = lambda token, node: True
    uploads = Uploads(backend, ledger, blobs, store)
    blobs.defer = lambda sha: backend.after_commit(lambda: uploads.release(sha))
    backend.put_node(PLACE)
    return uploads


def _seq(uploads: Uploads) -> int:
    return (uploads.backend.audit_last() or {"seq": 0})["seq"]


def _add(uploads: Uploads, token: Token, data: bytes = DATA):
    return uploads.add_file(token, scope=PLACE, name="n.txt", mime="text/plain", data=data,
                            key=None, tags=[])


def _fail_at(point: str, uploads: Uploads, monkeypatch, fail_commit, hold) -> None:
    """Arms the call to fail at `point`; `hold` takes the write lock on another connection."""
    append = uploads.ledger.append
    stage = uploads.blobs.stage
    if point in ("upload.put", "item.add"):
        monkeypatch.setattr(uploads.ledger, "append",
                            lambda event, **kw: _raise() if event == point else append(event, **kw))
    elif point in ("the record", "the item"):
        monkeypatch.setattr(uploads.backend, {"the record": "put_upload"}.get(point, "put"), _raise)
    elif point == "the stage":
        monkeypatch.setattr(uploads.blobs, "stage", lambda data: _raise(stage(data)))
    elif point == "the COMMIT":
        fail_commit(uploads.backend)
    elif point == "the place":  # gone by the time the block reads it
        monkeypatch.setattr(uploads.backend, "get_node", lambda _: None)
    else:
        hold()


POINTS = [
    "the lock", "the place", "the record", "upload.put", "the stage", "the item", "item.add",
    "the COMMIT"]


@pytest.mark.parametrize("who", sorted(WHO))
@pytest.mark.parametrize("point", POINTS)
def test_a_call_that_fails_at_any_point_leaves_no_upload_no_item_no_entry_and_no_bytes(
        make_backend, blobs, staged, fail_commit, brief_lock, monkeypatch, point, who):
    uploads = _uploads(make_backend, blobs)
    head = uploads.backend.audit_last()
    failures = (Boom, StorageBusy, ConnectionError, StoreError)
    with contextlib.ExitStack() as stack, pytest.raises(failures):
        _fail_at(point, uploads, monkeypatch, fail_commit,
                 lambda: stack.enter_context(make_backend().atomic()))
        _add(uploads, WHO[who])
    monkeypatch.undo()
    assert uploads.backend.list_uploads() == [] and uploads.backend.query([PLACE.id]) == []
    assert uploads.backend.audit_last() == head
    assert staged(blobs, SHA) is None and not blobs.exists(SHA)


@pytest.mark.parametrize("case", ["held before the call", "its short block fails"])
def test_a_copy_held_before_the_call_or_by_a_failing_short_block_stays_with_the_calls_failure(
        make_backend, blobs, staged, monkeypatch, case):
    uploads = _uploads(make_backend, blobs)
    if case == "held before the call":
        blobs.put(DATA)
    else:  # an error of the short block's own is logged, never raised in the call's place
        monkeypatch.setattr(uploads.blobs, "_unpromote", lambda _: (_ for _ in ()).throw(OSError()))
    monkeypatch.setattr(uploads.backend, "put", _raise)
    with pytest.raises(Boom):
        _add(uploads, ALICE)
    assert blobs.get(SHA) == DATA and staged(blobs, SHA) is None


def _keep(uploads: Uploads, item_id: str) -> None:
    """What keep does to an agent's file: its bytes promoted and its record saying so, in one
    block (storage.md §4 (a))."""
    with uploads.backend.atomic():
        record = next(r for r in uploads.backend.list_uploads() if r["item"] == item_id)
        uploads.blobs.promote(record["sha256"])
        uploads.backend.put_upload({**record, "promoted": True})


@pytest.mark.parametrize("ready", [True, False], ids=["the place", "no place"])
@pytest.mark.parametrize("who", ["a person", "an agent", "an agent, kept", "an agent, promoted"])
@pytest.mark.parametrize("removed", [False, True])
def test_a_copy_an_item_holds_by_the_short_block_stays(make_backend, blobs, fail_commit,
                                                       monkeypatch, tmp_path, who, removed, ready,
                                                       older_agent_file):
    uploads = _uploads(make_backend, blobs)
    (tmp_path / "n.txt").write_bytes(DATA)
    release = uploads.release

    def name_it(sha):  # committed between the failed block and the short block
        uploads.release = release  # once
        release(sha)
        if who == "an agent":  # written before agents' files were kept, so never kept
            item = older_agent_file(uploads, AGENT, PLACE, DATA, name="n.txt")
        else:
            item = _add(uploads, AGENT) if who != "a person" else uploads.store.add(
                file=tmp_path / "n.txt", scope=PLACE, token=ALICE, actor=ALICE.owner,
                principal="interactive")
        if who == "an agent, kept":
            _keep(uploads, item.id)
        if who == "an agent, promoted":  # a person approved it
            uploads.backend.put(ContextItem.from_dict({**item.to_dict(), "provenance": {
                **item.provenance, "approved_by": ALICE.id}}))
        _add(uploads, ALICE, b"other bytes")  # a live item naming another address holds nothing
        if removed:
            uploads.backend.tombstone(item.id)

    monkeypatch.setattr(uploads, "release", name_it)
    if not ready:  # a store without the place answers as it did before it
        monkeypatch.setattr(uploads.backend, "deleted_ready", lambda role=None: False)
    fail_commit(uploads.backend)
    with pytest.raises(ConnectionError):
        _add(uploads, ALICE)
    # storage.md §4: a removed item holds the address unless it is an agent's kept file no person
    # promoted; without the place, as before it, unless it is an agent's file no person promoted.
    gone = removed and (who == "an agent, kept" or (not ready and who == "an agent"))
    assert (blobs.get(SHA) == DATA) is not gone


def test_a_copy_whose_holders_cannot_be_read_stays_and_is_logged_once(make_backend, blobs,
                                                                      fail_commit, monkeypatch,
                                                                      caplog):
    uploads = _uploads(make_backend, blobs)
    monkeypatch.setattr(uploads.backend, "items_naming",
                        lambda _: (_ for _ in ()).throw(OSError("x")))
    fail_commit(uploads.backend)
    with caplog.at_level(logging.WARNING), pytest.raises(ConnectionError):
        _add(uploads, ALICE)
    assert blobs.get(SHA) == DATA
    assert [r.getMessage() for r in caplog.records if r.levelno >= logging.WARNING] == [
        "bytes were kept: what holds their address could not be read (OSError)"]


def test_bytes_whose_holders_cannot_be_read_count_as_held(make_backend, blobs, monkeypatch):
    """Where what names an address cannot be read, nothing is decided on a guess: the bytes count
    as held, so no staged delete and no sweep takes them."""
    uploads = _uploads(make_backend, blobs)
    monkeypatch.setattr(uploads.backend, "items_naming",
                        lambda _: (_ for _ in ()).throw(OSError("x")))
    assert uploads._staged_at(SHA) is None and uploads._shared(SHA)


def test_bytes_whose_holders_cannot_be_read_without_the_index_count_as_held(make_backend, blobs,
                                                                            monkeypatch):
    """The same where the index of items by address is not there and the read of every artifact
    is what fails."""
    uploads = _uploads(make_backend, blobs)
    monkeypatch.setattr(uploads.backend, "items_naming",
                        lambda _: (_ for _ in ()).throw(NotIndexed("x")))
    monkeypatch.setattr(uploads.backend, "query",
                        lambda *a, **k: (_ for _ in ()).throw(ValueError("x")))
    assert uploads._staged_at(SHA) is None and uploads._shared(SHA)


def _copies(uploads: Uploads, of: ContextItem, n: int) -> list[ContextItem]:
    """`n` copies in a chain, each of the one before: a copy names its source's address."""
    made, items = of, []
    for _ in range(n):
        made = ContextItem(id=ulid(), kind="artifact", scope=PLACE.id, content=dict(of.content),
                           provenance={"derived_from": made.id})
        items.append(made)
    uploads.backend.put_items(items)
    return items


def test_a_long_chain_of_copies_is_walked_once(make_backend, blobs, monkeypatch):
    """Each item's walk remembers how it ended, so a chain of copies costs its length, not the
    square of it, under the lock that holds every other write."""
    uploads = _uploads(make_backend, blobs)
    written = _add(uploads, AGENT)
    chain = _copies(uploads, written, 300)
    asked, promoted = [0], Uploads.promoted

    def counted(item):
        asked[0] += 1
        return promoted(item)

    monkeypatch.setattr(uploads, "promoted", counted)
    held = uploads._staged_at(SHA)
    staged = not uploads.backend.upload_of(written.id)["promoted"]
    assert held == ({written.id, *(i.id for i in chain)} if staged else set())
    assert asked[0] <= 2 * (len(chain) + 1)  # walked afresh, it is some 45,000


@pytest.mark.parametrize("start", ["in the loop", "leads into it"])
def test_a_chain_that_comes_back_on_itself_is_not_read(make_backend, blobs, start):
    uploads = _uploads(make_backend, blobs)
    first, a, b = (ContextItem(id=ulid(), kind="artifact", scope=PLACE.id,
                               content={"sha256": SHA, "filename": "f"}) for _ in range(3))
    a.provenance, b.provenance = {"derived_from": b.id}, {"derived_from": a.id}
    first.provenance = {"derived_from": a.id}  # the oldest item, so the one walked first
    uploads.backend.put_items([a, b] if start == "in the loop" else [first, a, b])
    assert uploads._staged_at(SHA) is None and uploads._shared(SHA)  # the bytes are kept


@pytest.mark.parametrize("who", [*sorted(WHO), "an agent, no place"])
def test_one_call_writes_the_upload_staged_and_spent_its_item_and_their_entries(
        make_backend, blobs, staged, monkeypatch, who):
    uploads = _uploads(make_backend, blobs)
    if who == "an agent, no place":  # a store whose owner has not run the schema step
        monkeypatch.setattr(uploads.backend, "deleted_ready", lambda role=None: False)
    head = _seq(uploads)
    item = _add(uploads, WHO.get(who, AGENT))
    (record,) = uploads.backend.list_uploads()
    kept = who != "an agent, no place"
    assert record["staged"] and record["item"] == item.id and record["promoted"] is kept
    assert not any(uploads.backend.spend_upload(record["id"], step) for step in ("bytes", "item"))
    events = [e["event"] for e in uploads.backend.audit_iter() if e["seq"] > head]
    assert events == (["upload.put", "blob.put", "item.add"] if kept
                      else ["upload.put", "item.add"])
    assert uploads.put(WHO.get(who, AGENT), record["id"], DATA) == "already"  # the bytes step
    assert item.status == "unverified" and item.content["sha256"] == SHA
    # A kept file's bytes are in the promoted store; without the place an agent's stay staged,
    # holding a slot.
    assert (blobs.get(SHA) == DATA) is kept and (staged(blobs, SHA) == DATA) is not kept
    assert uploads.holds(record) is not kept


def test_an_agents_kept_files_hold_no_slot_of_its_persons_sixteen_and_its_own_four_count(
        make_backend, blobs):
    uploads = _uploads(make_backend, blobs)
    for _ in range(AGENT_BYTELESS_MAX):
        uploads.open(AGENT, scope=PLACE, name="n", mime="a/b", size=1, sha256="0" * 64)
    head = _seq(uploads)
    with pytest.raises(TooManyUploads):
        _add(uploads, AGENT)  # its 4 byteless held, as the route's open counts them
    for record in uploads.backend.list_uploads():
        uploads.discard(AGENT, record["id"], admin=False)
    for i in range(MAX_HELD):
        _add(uploads, AGENT, b"%d" % i)
    _add(uploads, ALICE, b"one more")  # a kept file holds no slot of its person's 16
    assert _seq(uploads) == head + 4 + 3 * (MAX_HELD + 1)


def test_an_agents_staged_files_hold_its_persons_sixteen(make_backend, blobs, older_agent_file):
    uploads = _uploads(make_backend, blobs)
    for i in range(MAX_HELD):
        older_agent_file(uploads, AGENT, PLACE, b"%d" % i)
    head = _seq(uploads)
    with pytest.raises(TooManyUploads):
        _add(uploads, ALICE, b"one more")  # its person holds 16 until a person decides
    assert _seq(uploads) == head
