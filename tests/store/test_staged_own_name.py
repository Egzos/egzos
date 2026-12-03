# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""Nothing staged goes untracked (rest.md §4.4 item 2a, on item 2's route; storage.md §3.6, §4),
on every backend and blob store: a transfer's bytes are written before the write lock under a name
of its own, which only that transfer's locked step moves to their address or deletes."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from typing import Any
from unittest.mock import Mock

import pytest

from egzos._ids import ulid
from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import Node, Token
from egzos.store.items import Store
from egzos.store.nodes import NodeService
from egzos.store.uploads import UPLOAD_TTL_SECONDS, Uploads

DATA = b"bytes read before the lock"
SHA = hashlib.sha256(DATA).hexdigest()
SHAPE = {"name": "n", "mime": "a/b", "size": len(DATA), "sha256": SHA}
PLACE = Node(id=ulid(), type="project", name="p", parent=None)
ALICE = Token(id=principal_id(None, "alice"), principal="interactive", owner="user:alice",
              client="box", capabilities=["remember"], scopes=["*"])


def _uploads(make_backend: Callable[[], Any], blobs: Any) -> Uploads:
    ledger = Ledger(backend := make_backend())
    backend.put_node(PLACE)  # an open finds its place under its lock (rest.md §4.4 item 1)
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)
    # this fixture stands in for the trust engine: every caller covers every place
    store.covers = lambda token, node: True
    uploads = Uploads(backend, ledger, blobs, store)
    blobs.defer = lambda sha: backend.after_commit(lambda: uploads.release(sha))  # as Container
    return uploads


def _transfer(uploads: Uploads, data: bytes = DATA) -> tuple[dict, Any]:
    """A new upload of Alice's, and its transfer's bytes staged before the lock."""
    record = uploads.open(ALICE, scope=PLACE, **SHAPE)
    return record, uploads.stage(data, record)


@pytest.fixture
def uploads(make_backend, blobs) -> Uploads:
    return _uploads(make_backend, blobs)


def test_a_transfer_stages_under_its_own_name_and_its_locked_step_moves_it_to_its_address(
        uploads, blobs, staged):
    record, transfer = _transfer(uploads)
    assert blobs._own_names() == [transfer.name] and staged(blobs, SHA) is None
    assert transfer.name not in blobs._staged_names()  # no address takes it
    assert uploads.commit_bytes(ALICE, record["id"], transfer) == "staged"
    assert blobs._own_names() == [] and staged(blobs, SHA) == DATA


@pytest.mark.parametrize("first", ["the discard", "the locked step"])
def test_two_puts_of_the_same_bytes_both_stage_and_one_racing_a_discard_loses_or_wins_whole(
        uploads, blobs, staged, first):
    held = uploads.open(ALICE, scope=PLACE, **SHAPE)
    assert uploads.put(ALICE, held["id"], DATA) == "staged"
    record, transfer = _transfer(uploads)
    if first == "the discard":  # nothing holds the address when its delete runs, so it goes
        assert uploads.discard(ALICE, held["id"], admin=False) is True
        assert staged(blobs, SHA) is None
    assert uploads.commit_bytes(ALICE, record["id"], transfer) == "staged"
    if first == "the locked step":
        assert uploads.discard(ALICE, held["id"], admin=False) is True
    assert staged(blobs, SHA) == DATA and blobs._own_names() == []
    assert uploads.discard(ALICE, record["id"], admin=False) is True
    assert staged(blobs, SHA) is None


def test_a_refused_locked_step_deletes_its_own_copy_and_no_bytes_at_the_address(
        uploads, blobs, staged):
    record, transfer = _transfer(uploads)
    assert uploads.commit_bytes(ALICE, record["id"], transfer) == "staged"
    assert uploads.stage(DATA, uploads.backend.get_upload(record["id"])).name is None  # unwritten
    again = uploads.stage(DATA, record)  # as read before the bytes arrived
    assert uploads.commit_bytes(ALICE, record["id"], again) == "already"
    assert staged(blobs, SHA) == DATA  # the address's bytes are the upload's, and stay
    other = uploads.open(ALICE, scope=PLACE, **SHAPE)
    late = uploads.stage(DATA, other)
    assert uploads.commit_bytes(ALICE, other["id"], late) == "staged"
    gone = uploads.stage(DATA, record)
    assert uploads.discard(ALICE, record["id"], admin=True) is True
    assert uploads.commit_bytes(ALICE, record["id"], gone) is None  # not live: nothing appended
    assert blobs._own_names() == [] and staged(blobs, SHA) == DATA  # still the other's
    wrong = uploads.stage(DATA[::-1], uploads.open(ALICE, scope=PLACE, **SHAPE))
    assert wrong.name is None and blobs._own_names() == []  # bytes that match nothing: unwritten


def test_a_locked_step_that_fails_before_its_move_deletes_its_own_copy_and_spends_nothing(
        uploads, blobs, staged, monkeypatch):
    record, transfer = _transfer(uploads)
    head = uploads.backend.audit_last()

    monkeypatch.setattr(uploads.backend, "spend_upload", Mock(side_effect=RuntimeError))
    with pytest.raises(RuntimeError):
        uploads.commit_bytes(ALICE, record["id"], transfer)
    monkeypatch.undo()
    assert blobs._own_names() == [] and staged(blobs, SHA) is None
    assert uploads.backend.audit_last() == head
    assert uploads.put(ALICE, record["id"], DATA) == "staged"


def test_a_commit_that_fails_after_the_move_leaves_the_upload_byteless_and_its_bytes_to_the_sweep(
        uploads, blobs, staged, fail_commit):
    record, transfer = _transfer(uploads)
    fail_commit(uploads.backend)
    with pytest.raises(ConnectionError, match="COMMIT"):
        uploads.commit_bytes(ALICE, record["id"], transfer)
    assert blobs._own_names() == [] and staged(blobs, SHA) == DATA
    assert uploads.backend.get_upload(record["id"])["staged"] is False
    assert uploads.sweep() == 1 and staged(blobs, SHA) is None  # nothing holds them
    assert uploads.put(ALICE, record["id"], DATA) == "staged"


def test_the_sweep_deletes_a_copy_left_before_its_locked_step_once_it_could_no_longer_be_recorded(
        make_backend, blobs, staged):
    """A crash between the write and the locked step leaves the copy, whose name was made after its
    upload was found live; a younger copy may be another process's transfer, and stays."""
    uploads = _uploads(make_backend, blobs)
    now = time.time() + 3 * UPLOAD_TTL_SECONDS  # the container's clock, never the wall's
    uploads.clock = lambda: now - UPLOAD_TTL_SECONDS
    _transfer(uploads)
    record = uploads.open(ALICE, scope=PLACE, **SHAPE)
    uploads.clock = lambda: now - UPLOAD_TTL_SECONDS + 5
    young = uploads.stage(DATA, record)
    restarted = _uploads(make_backend, blobs)  # the next open, a process of its own
    restarted.clock = lambda: now
    assert restarted.sweep() == 1
    assert blobs._own_names() == [young.name]
    assert restarted.commit_bytes(ALICE, record["id"], young) is None  # its hour has passed too
    assert blobs._own_names() == [] and staged(blobs, SHA) is None


@pytest.mark.parametrize("refusal", ["too_many_uploads", "already"])
def test_a_late_refusal_deletes_its_own_copy(uploads, blobs, staged, monkeypatch, refusal):
    record, transfer = _transfer(uploads)
    if refusal == "too_many_uploads":  # its person filled the 16 between the read and the lock
        uploads.backend.put_upload({**record, "client": True})
        monkeypatch.setattr(uploads, "_person_full", lambda _: True)
    else:  # another step spent the bytes first
        monkeypatch.setattr(uploads.backend, "spend_upload", lambda *_: False)
    assert uploads.commit_bytes(ALICE, record["id"], transfer) == refusal
    assert blobs._own_names() == [] and staged(blobs, SHA) is None


def test_a_copy_that_cannot_be_deleted_waits_for_the_sweep(uploads, blobs, monkeypatch):
    uploads.clock = time.time().__float__  # one instant: two names made in it stay apart
    record, transfer = _transfer(uploads)
    again = uploads.stage(DATA, record)
    monkeypatch.setattr(blobs, "_drop", Mock(side_effect=OSError))
    assert uploads.commit_bytes(ALICE, record["id"], transfer) == "staged"
    assert uploads.commit_bytes(ALICE, record["id"], again) == "already"
    assert blobs._own_names() == [again.name]
