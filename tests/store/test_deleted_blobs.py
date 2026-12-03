# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The store's half of the place for deleted bytes (storage.md §4, v0.7 §AN), on every blob store:
`set_aside` copies promoted bytes whole to `deleted/<hash>`, `purge` deletes them from there alone,
and `get` and `exists` never address it. The place's own code reads it only through the store's
private `_deleted_has`, `_deleted_names` and `_restore`. `raw`, `plant` and `killed` are the
harness's probes (`conftest.py`)."""

from __future__ import annotations

import errno
import hashlib
import os
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from egzos._ids import ulid
from egzos.ledger import Ledger
from egzos.store.items import Store
from egzos.store.nodes import NodeService
from egzos.store.uploads import UPLOAD_TTL_SECONDS, Uploads

DATA = bytes(range(256)) * 32768  # 8 MiB: long enough that a kill lands inside the write
SHA = hashlib.sha256(DATA).hexdigest()
OTHER = b"other bytes"
OTHER_SHA = hashlib.sha256(OTHER).hexdigest()
DELETED = f"deleted/{SHA}"
_WRITE = Path.write_bytes


def _no_link(*_: Any) -> None:
    raise OSError(errno.EPERM, "this filesystem makes no hard links")


def _reads(blobs: Any, blob_store_name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """Make this store copy by a read that re-hashes, or skip where it copies on its own side."""
    if blob_store_name == "fs":
        monkeypatch.setattr(os, "link", _no_link)
    elif getattr(blobs, "promotes_by", None) != "read+write+delete":
        pytest.skip("this store copies on its own side, its integrity the store's")


def test_set_aside_copies_promoted_bytes_whole_and_get_still_answers_from_the_promoted_store(
        blobs, raw, staged):
    blobs.put(DATA)
    assert blobs.set_aside(SHA) is True
    assert raw(blobs, DELETED) == DATA
    assert blobs.get(SHA) == DATA and blobs.exists(SHA) is True and staged(blobs, SHA) is None
    assert blobs._own_names() == []


def test_bytes_only_in_the_place_for_deleted_bytes_are_never_read_by_get_or_exists(blobs, raw):
    blobs.put(DATA)
    blobs.set_aside(SHA)
    blobs._unpromote(SHA)
    assert blobs.get(SHA) is None and blobs.exists(SHA) is False
    assert raw(blobs, DELETED) == DATA and blobs._deleted_has(SHA) is True


def test_set_aside_with_no_promoted_copy_is_false_and_writes_nothing(blobs, raw):
    blobs.stage(DATA)  # staged bytes are no promoted copy
    assert blobs.set_aside(SHA) is False
    assert raw(blobs, DELETED) is None and blobs._deleted_names() == []
    assert blobs._own_names() == []


def test_a_store_that_reads_to_set_aside_treats_bytes_that_do_not_hash_as_missing(
        blobs, raw, plant, blob_store_name, monkeypatch):
    _reads(blobs, blob_store_name, monkeypatch)
    blobs.put(DATA)
    plant(blobs, f"sha256/{SHA}", DATA[:-1])  # cut short, as a fault leaves a file
    assert blobs.set_aside(SHA) is False and raw(blobs, DELETED) is None
    blobs._unpromote(SHA)
    blobs.put(DATA)
    assert blobs.set_aside(SHA) is True and raw(blobs, DELETED) == DATA
    assert blobs._own_names() == []


def test_the_directory_store_copies_whole_where_its_filesystem_cannot_link(
        blobs, raw, blob_store_name, monkeypatch):
    if blob_store_name != "fs":
        pytest.skip("only the directory store links")
    monkeypatch.setattr(os, "link", _no_link)
    blobs.put(DATA)
    assert blobs.set_aside(SHA) is True and raw(blobs, DELETED) == DATA
    assert blobs.get(SHA) == DATA and blobs._own_names() == []


def test_setting_aside_again_replaces_the_copy_whole_and_leaves_no_copy_of_its_own(
        blobs, raw, plant):
    plant(blobs, DELETED, b"a stray left at the address")
    blobs.put(DATA)
    assert blobs.set_aside(SHA) is True and raw(blobs, DELETED) == DATA
    assert blobs.set_aside(SHA) is True and raw(blobs, DELETED) == DATA
    assert blobs.get(SHA) == DATA and blobs._own_names() == []


def test_purge_deletes_the_deleted_copy_alone_and_says_whether_there_was_one(
        blobs, raw, staged):
    blobs.put(DATA)
    blobs.stage(DATA)
    blobs.set_aside(SHA)
    assert blobs.purge(SHA) is True and raw(blobs, DELETED) is None
    assert blobs.get(SHA) == DATA and staged(blobs, SHA) == DATA
    assert blobs.purge(SHA) is False and blobs.purge(OTHER_SHA) is False
    assert blobs._deleted_has(SHA) is False


def test_restore_puts_back_bytes_that_hash_and_never_substituted_ones(blobs, raw, plant):
    blobs.put(DATA)
    blobs.set_aside(SHA)
    blobs._unpromote(SHA)
    assert blobs._restore(SHA) is True and blobs.get(SHA) == DATA
    assert raw(blobs, DELETED) == DATA  # repair copies back; the pass deletes after
    blobs._unpromote(SHA)
    plant(blobs, DELETED, bytes(len(DATA)))
    assert blobs._restore(SHA) is False and blobs.exists(SHA) is False
    assert blobs._restore(OTHER_SHA) is False


def test_restore_writes_over_bytes_at_the_address_that_do_not_hash(blobs, plant):
    blobs.put(DATA)
    blobs.set_aside(SHA)
    blobs._unpromote(SHA)  # the deleted copy keeps its own name
    plant(blobs, f"sha256/{SHA}", bytes(len(DATA)))  # the same size, other bytes
    assert blobs.exists(SHA) is True and blobs.get(SHA) is None
    assert blobs._restore(SHA) is True and blobs.get(SHA) == DATA


def _half(path: Path, data: bytes) -> int:
    """A write that stops part way, as a full disk stops one."""
    _WRITE(path, data[: len(data) // 2])
    raise OSError(errno.ENOSPC, "no space left on device")


def test_a_restore_cut_short_leaves_nothing_at_the_promoted_address(
        blobs, raw, blob_store_name, monkeypatch):
    if blob_store_name != "fs":
        pytest.skip("an object store's write is whole by the service")
    blobs.put(DATA)
    blobs.set_aside(SHA)
    blobs._unpromote(SHA)
    monkeypatch.setattr(Path, "write_bytes", _half)
    with pytest.raises(OSError):
        blobs._restore(SHA)
    monkeypatch.undo()
    assert blobs.exists(SHA) is False and blobs._own_names() == []
    assert raw(blobs, DELETED) == DATA


def test_a_copy_cut_short_where_the_filesystem_cannot_link_leaves_no_deleted_copy(
        blobs, raw, blob_store_name, monkeypatch):
    if blob_store_name != "fs":
        pytest.skip("only the directory store links")
    blobs.put(DATA)
    monkeypatch.setattr(os, "link", _no_link)
    monkeypatch.setattr(Path, "write_bytes", _half)
    with pytest.raises(OSError):
        blobs.set_aside(SHA)
    monkeypatch.undo()
    assert raw(blobs, DELETED) is None and blobs._own_names() == []
    assert blobs.get(SHA) == DATA


def test_a_linked_copy_reaches_the_disk_once_renamed(blobs, blob_store_name, monkeypatch):
    if blob_store_name != "fs":
        pytest.skip("only the directory store links")
    blobs.put(DATA)
    calls: list[str] = []
    real_sync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: calls.append("sync") or real_sync(fd))
    monkeypatch.setattr(os, "replace", lambda a, b: calls.append("rename") or real_replace(a, b))
    assert blobs.set_aside(SHA) is True
    assert calls == ["rename", "sync"]


def test_a_blob_store_has_no_public_method_beyond_the_protocol(blobs):
    """§4: no reader of `deleted/` or `staging/` on a concrete store either."""
    public = {n for n in dir(type(blobs)) if not n.startswith("_") and callable(getattr(blobs, n))}
    assert public == {"put", "stage", "stage_as", "settle", "promote", "get", "pieces", "exists",
                      "discard", "set_aside", "purge", "digest"}


def test_the_store_lists_its_deleted_addresses_for_the_place_alone(blobs, plant):
    """§4: the pass's listing is the store's own, beside the Protocol, never in it; staged and
    promoted addresses are not in it, nor a name no address takes."""
    assert blobs._deleted_names() == []
    blobs.put(DATA)
    blobs.put(OTHER)
    blobs.stage(b"staged")
    plant(blobs, f"deleted/{ulid()}", b"a name no address takes")
    blobs.set_aside(SHA)
    assert blobs._deleted_names() == [SHA]  # OTHER is promoted, not set aside
    blobs.set_aside(OTHER_SHA)
    assert blobs._deleted_names() == sorted([SHA, OTHER_SHA])


def _uploads(make_backend: Callable[[], Any], blobs: Any) -> Uploads:
    """A restart: a new connection to the store, with the container's wiring of `defer`."""
    ledger = Ledger(backend := make_backend())
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)
    uploads = Uploads(backend, ledger, blobs, store)
    blobs.defer = lambda sha: backend.after_commit(lambda: uploads.release(sha))
    return uploads


def test_a_set_aside_killed_before_its_rename_leaves_no_deleted_copy_and_a_copy_for_the_sweep(
        make_backend, blobs, raw, killed):
    """A real kill between the copy under a name of its own and the rename: `deleted/<hash>` holds
    nothing, the promoted bytes are whole, and the copy is a transfer's own name, which an open an
    upload's hour later deletes."""
    blobs.put(DATA)
    if killed("set_aside", DATA) is None:
        pytest.skip("this store's copy and its rename have no seam to kill between")
    assert raw(blobs, DELETED) is None and blobs.get(SHA) == DATA
    assert len(blobs._own_names()) == 1
    restarted = _uploads(make_backend, blobs)
    restarted.clock = lambda: time.time() + UPLOAD_TTL_SECONDS + 5
    assert restarted.sweep() == 1 and blobs._own_names() == []
    assert blobs.get(SHA) == DATA and raw(blobs, DELETED) is None


def test_a_name_that_is_not_a_digest_never_reaches_the_place(blobs):
    for name in ("../sha256/" + SHA, "deleted/" + SHA, ulid(), SHA.upper()):
        for call in (blobs._deleted_has, blobs._restore):
            with pytest.raises(ValueError):
                call(name)
