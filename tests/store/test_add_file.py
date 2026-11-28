# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.7's `egzos_add_file` on every backend and blob store: open, bytes and item commit in
one block, a person's bytes promoted in it, and a call that fails at any point leaves no upload, no
item, no entry, nothing staged and no copy in the promoted store that nothing holds."""

from __future__ import annotations

import contextlib
import hashlib
from collections.abc import Callable
from typing import Any

import pytest

from egzos._ids import ulid
from egzos._types import StorageBusy
from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import Node, Token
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


@pytest.mark.parametrize("who", sorted(WHO))
@pytest.mark.parametrize("removed", [False, True])
def test_a_copy_an_item_holds_by_the_short_block_stays(make_backend, blobs, fail_commit,
                                                       monkeypatch, tmp_path, who, removed):
    uploads = _uploads(make_backend, blobs)
    (tmp_path / "n.txt").write_bytes(DATA)
    release = uploads.release

    def name_it(sha):  # committed between the failed block and the short block
        release(sha)
        item = _add(uploads, AGENT) if who == "an agent" else uploads.store.add(
            file=tmp_path / "n.txt", scope=PLACE, token=ALICE, actor=ALICE.owner,
            principal="interactive")
        if removed:
            uploads.backend.tombstone(item.id)

    monkeypatch.setattr(uploads, "release", name_it)
    fail_commit(uploads.backend)
    with pytest.raises(ConnectionError):
        _add(uploads, ALICE)
    # storage.md §4: a removed item holds the address unless it is an agent's file unpromoted.
    assert (blobs.get(SHA) == DATA) is (who == "a person" or not removed)


@pytest.mark.parametrize("who", sorted(WHO))
def test_one_call_writes_the_upload_staged_and_spent_its_item_and_their_entries(
        make_backend, blobs, staged, who):
    uploads = _uploads(make_backend, blobs)
    head = _seq(uploads)
    item = _add(uploads, WHO[who])
    (record,) = uploads.backend.list_uploads()
    person = who == "a person"
    assert record["staged"] and record["item"] == item.id and record["promoted"] is person
    assert not any(uploads.backend.spend_upload(record["id"], step) for step in ("bytes", "item"))
    events = [e["event"] for e in uploads.backend.audit_iter() if e["seq"] > head]
    assert events == (["upload.put", "blob.put", "item.add"] if person
                      else ["upload.put", "item.add"])
    assert uploads.put(WHO[who], record["id"], DATA) == "already"  # the route's bytes step
    assert item.status == "unverified" and item.content["sha256"] == SHA
    # A person's bytes are in the promoted store; an agent's stay staged, holding a slot.
    assert (blobs.get(SHA) == DATA) is person and (staged(blobs, SHA) == DATA) is not person
    assert uploads.holds(record) is not person


def test_an_agents_file_counts_among_its_persons_sixteen_and_its_own_four(make_backend, blobs):
    uploads = _uploads(make_backend, blobs)
    for _ in range(AGENT_BYTELESS_MAX):
        uploads.open(AGENT, scope=PLACE, name="n", mime="a/b", size=1, sha256="0" * 64)
    head = _seq(uploads)
    with pytest.raises(TooManyUploads):
        _add(uploads, AGENT)  # its 4 byteless held, as the route's open counts them
    for record in uploads.backend.list_uploads():
        uploads.discard(AGENT, record["id"], admin=False)
    for i in range(MAX_HELD - 1):
        _add(uploads, AGENT, b"%d" % i)
    _add(uploads, AGENT)  # the 16th
    with pytest.raises(TooManyUploads):
        _add(uploads, ALICE, b"one more")  # its person holds 16, one call each
    assert _seq(uploads) == head + 4 + 2 * MAX_HELD
