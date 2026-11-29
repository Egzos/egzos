# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A file of 0 bytes (rest.md §4.4 item 1 allows size 0) through every step of every blob store,
the one whose service answers a HEAD of an empty object with no length included (#473): each step
that asks whether a key is there, or how long it is, answers for 0 bytes as for any other."""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

from egzos._ids import ulid
from egzos.ledger import Ledger
from egzos.store.deleted import move, purge_after, run, settle
from egzos.store.items import Store
from egzos.store.nodes import NodeService
from egzos.store.uploads import UPLOAD_TTL_SECONDS, Uploads

EMPTY = hashlib.sha256(b"").hexdigest()


def test_put_of_an_empty_file_twice_keeps_one_copy(blobs, raw):
    assert blobs.put(b"") == EMPTY and blobs.put(b"") == EMPTY  # the second asks, and dedups
    assert raw(blobs, f"sha256/{EMPTY}") == b"" and blobs.get(EMPTY) == b""


def test_stage_and_get_of_an_empty_file(blobs, staged, plant):
    assert blobs.stage(b"") == EMPTY and blobs.stage(b"") == EMPTY
    assert staged(blobs, EMPTY) == b"" and blobs.get(EMPTY) is None  # staged, never promoted
    plant(blobs, f"sha256/{EMPTY}", b"")
    assert blobs.get(EMPTY) == b""


def test_exists_answers_an_empty_file_that_is_there(blobs, plant):
    assert blobs.exists(EMPTY) is False
    plant(blobs, f"sha256/{EMPTY}", b"")
    assert blobs.exists(EMPTY) is True


def test_stage_as_then_settle_moves_an_empty_copy_and_a_second_meets_it(blobs, staged):
    for _ in range(2):  # the second finds 0 bytes at the address, of its own size
        name = ulid()
        blobs.stage_as(name, b"")
        blobs.settle(name, EMPTY)
        assert staged(blobs, EMPTY) == b"" and blobs._own_names() == []


def test_settle_replaces_an_empty_copy_by_bytes_of_another_size(blobs, staged, plant):
    plant(blobs, f"staging/{EMPTY}", b"")  # a fault's: bytes at an address they do not hash to
    name = ulid()
    blobs.stage_as(name, b"x")
    blobs.settle(name, EMPTY)
    assert staged(blobs, EMPTY) == b"x" and blobs._own_names() == []


def test_settle_replaces_bytes_of_another_size_by_an_empty_copy(blobs, staged, plant):
    plant(blobs, f"staging/{EMPTY}", b"x")  # a fault's: bytes at an address they do not hash to
    name = ulid()
    blobs.stage_as(name, b"")
    blobs.settle(name, EMPTY)
    assert staged(blobs, EMPTY) == b"" and blobs._own_names() == []


def test_promote_then_discard_of_an_empty_file(blobs, staged):
    blobs.stage(b"")
    assert blobs.promote(EMPTY) is True and blobs.get(EMPTY) == b""
    assert staged(blobs, EMPTY) is None  # its delete, which `defer` runs here at once
    assert blobs.promote(EMPTY) is False and blobs.discard(EMPTY) is False
    blobs.stage(b"")
    assert blobs.discard(EMPTY) is True and staged(blobs, EMPTY) is None


def test_set_aside_restore_and_purge_of_an_empty_file(blobs, raw):
    assert blobs.set_aside(EMPTY) is False and blobs._deleted_has(EMPTY) is False
    blobs.put(b"")
    assert blobs.set_aside(EMPTY) is True
    assert blobs._deleted_has(EMPTY) is True and blobs._deleted_names() == [EMPTY]
    assert raw(blobs, f"deleted/{EMPTY}") == b""
    blobs._unpromote(EMPTY)
    assert blobs.get(EMPTY) is None and blobs._restore(EMPTY) is True
    assert blobs.get(EMPTY) == b""
    assert blobs.purge(EMPTY) is True and blobs._deleted_has(EMPTY) is False
    assert blobs.purge(EMPTY) is False and raw(blobs, f"deleted/{EMPTY}") is None


def test_intact_and_pieces_read_an_empty_file(blobs, plant):
    assert blobs._intact(EMPTY) is False
    with blobs._pieces(EMPTY) as found:
        assert found is None
    plant(blobs, f"sha256/{EMPTY}", b"")
    assert blobs._intact(EMPTY) is True
    with blobs._pieces(EMPTY) as found:
        assert found is not None and found() == b""


def test_receive_of_size_zero_keeps_an_empty_copy_that_settles(blobs, staged):
    name = ulid()
    copy = blobs._receive(name, 0)
    copy.close()
    assert blobs._own_names() == [name]
    blobs.settle(name, EMPTY)
    assert staged(blobs, EMPTY) == b"" and blobs._own_names() == []
    dropped = blobs._receive(ulid(), 0)
    dropped.drop()
    assert blobs._own_names() == []


def _uploads(make_backend: Callable[[], Any], blobs: Any) -> Uploads:
    ledger = Ledger(backend := make_backend())
    uploads = Uploads(backend, ledger, blobs, Store(backend, ledger, NodeService(backend, ledger),
                                                    blobs))
    blobs.defer = lambda sha: backend.after_commit(lambda: uploads.release(sha))
    return uploads


def test_the_open_time_sweep_deletes_empty_copies_in_staging(make_backend, blobs, plant):
    plant(blobs, f"staging/{EMPTY}", b"")  # an address no upload holds
    plant(blobs, f"staging/{ulid()}", b"")  # a transfer's own copy no mark names
    uploads = _uploads(make_backend, blobs)
    uploads.clock = lambda: time.time() + UPLOAD_TTL_SECONDS + 5
    assert uploads.sweep() == 2
    assert blobs._staged_names() == [] and blobs._own_names() == []


def test_the_pass_for_deleted_bytes_settles_and_purges_an_empty_file(backend, blobs, raw):
    blobs.put(b"")
    ledger, item = Ledger(backend), SimpleNamespace(id="i-0", scope="n-a")
    at = "2026-12-01T00:00:00Z"
    with backend.atomic():
        entry = ledger.append("item.tombstone", subject=item.id, scope=item.scope,
                              actor="user:alice", principal="interactive", kind="artifact",
                              status="unverified")
        assert move(backend, blobs, ledger, item=item, sha=EMPTY, tombstone={**entry, "ts": at})
    assert raw(blobs, f"deleted/{EMPTY}") == b""
    settle(backend, blobs, EMPTY)
    assert backend.get_deleted(EMPTY)["settled"] is True and blobs.get(EMPTY) is None
    run(backend, blobs, ledger, now=lambda: purge_after(at))
    assert backend.get_deleted(EMPTY)["purged"] is True
    assert raw(blobs, f"deleted/{EMPTY}") is None and ledger.verify()["ok"] is True
