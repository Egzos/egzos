# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A blob lands whole or not at all, and its address is checked (storage.md §3.6, §4), on every
backend and blob store: `put`, `stage` and `promote`'s copy are written under a name of their own
and renamed into place inside the act's block, so no reader meets a part-written file at an
address, a crash leaves the address as it was and at most a copy the open-time sweep deletes once
it is an upload's hour old, and `get` serves only bytes that hash to their address. `raw`,
`plant` and `killed` are the harness's probes (`conftest.py`)."""

from __future__ import annotations

import hashlib
import os
import shutil
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest

from egzos._ids import ulid
from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import Node, Token
from egzos.store.items import Store
from egzos.store.nodes import NodeService
from egzos.store.uploads import UPLOAD_TTL_SECONDS, Uploads

DATA = bytes(range(256)) * 32768  # 8 MiB: long enough that an in-place write is seen part-done
SHA = hashlib.sha256(DATA).hexdigest()
KEY = {"put": f"sha256/{SHA}", "stage": f"staging/{SHA}", "promote": f"sha256/{SHA}"}
PLACE = Node(id=ulid(), type="project", name="p", parent=None)
ALICE = Token(id=principal_id(None, "alice"), principal="interactive", owner="user:alice",
              client="box", capabilities=["remember", "fetch"], scopes=["*"])


def _uploads(make_backend: Callable[[], Any], blobs: Any) -> Uploads:
    """A restart: a new connection to the store, with the container's wiring of `defer`."""
    ledger = Ledger(backend := make_backend())
    backend.put_node(PLACE)  # an open finds its place under its lock (rest.md §4.4 item 1)
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)
    # this fixture stands in for the trust engine: every caller covers every place
    store.covers = lambda token, node: True
    uploads = Uploads(backend, ledger, blobs, store)
    blobs.defer = lambda sha: backend.after_commit(lambda: uploads.release(sha))
    return uploads


def _held(uploads: Uploads) -> None:
    """DATA staged through an upload of Alice's, which holds its address."""
    record = uploads.open(ALICE, scope=PLACE, name="n", mime="a/b", size=len(DATA), sha256=SHA)
    assert uploads.put(ALICE, record["id"], DATA) == "staged"


@pytest.mark.parametrize("write", ["put", "stage", "promote"])
def test_a_reader_racing_a_write_never_meets_a_part_written_file_at_its_address(
        blobs, raw, write):
    """An identical `stage` or `promote` over bytes already there leaves them whole at every
    instant; a `put` to a new address shows nothing there, then the whole."""
    blobs.defer = lambda sha: None  # the staged copy stays for the next promote
    if write == "promote":
        blobs.stage(DATA)
    if write != "put":
        getattr(blobs, write)(SHA if write == "promote" else DATA)
    news = [DATA + bytes([i]) for i in range(32)]  # put writes only to an address it lacks
    key = [KEY[write]]
    seen: set[int | None] = set()
    done = threading.Event()

    def read() -> None:
        while not done.is_set():
            data = raw(blobs, key[0])
            seen.add(None if data is None else len(data))

    reader = threading.Thread(target=read)
    reader.start()
    try:
        for new in news:
            if write == "put":
                key[0] = f"sha256/{hashlib.sha256(new).hexdigest()}"
                blobs.put(new)
            else:
                getattr(blobs, write)(SHA if write == "promote" else DATA)
    finally:
        done.set()
        reader.join()
    assert seen <= ({None, len(DATA) + 1} if write == "put" else {len(DATA)})
    assert raw(blobs, KEY[write] if write != "put" else key[0]) == (
        DATA if write != "put" else news[-1])


@pytest.mark.parametrize("write", ["put", "stage", "promote"])
def test_a_write_killed_before_its_rename_leaves_the_address_as_it_was_for_the_sweep(
        make_backend, blobs, raw, killed, write):
    """A real kill between the temporary copy and the rename: the address holds what it held,
    whole, and the copy is a transfer's own name, which an open an upload's hour later deletes
    (rest.md §4.4 item 2a) and an open before it keeps, as it may be another process's write."""
    uploads = _uploads(make_backend, blobs)
    if write != "put":
        _held(uploads)  # an identical stage over bytes an upload holds; promote's staged copy
    before = raw(blobs, KEY[write])
    if killed(write, DATA) is None:
        pytest.skip("this store's temporary write and its rename have no seam to kill between")
    assert raw(blobs, KEY[write]) == before and len(blobs._own_names()) == 1
    restarted = _uploads(make_backend, blobs)
    assert restarted.sweep() == 0 and len(blobs._own_names()) == 1
    restarted.clock = lambda: time.time() + UPLOAD_TTL_SECONDS + 5
    assert restarted.sweep() == 1 and blobs._own_names() == []
    assert raw(blobs, KEY[write]) == before


def test_get_never_returns_bytes_that_do_not_hash_to_their_address(blobs, plant):
    blobs.put(DATA)
    plant(blobs, f"sha256/{SHA}", DATA[:-1])  # cut short, as a fault leaves a file
    assert blobs.get(SHA) is None and blobs.exists(SHA) is True  # lost, never substituted
    plant(blobs, f"sha256/{SHA}", bytes(len(DATA)))
    assert blobs.get(SHA) is None
    assert blobs.put(DATA) == SHA and blobs.get(SHA) is None  # put leaves a held address alone


def test_staged_bytes_that_do_not_hash_to_their_address_are_never_served_once_promoted(
        blobs, plant):
    plant(blobs, f"staging/{SHA}", b"substituted")
    blobs.promote(SHA)
    assert blobs.get(SHA) is None


def test_the_local_add_writes_its_bytes_inside_its_block_after_reading_the_file(
        make_backend, blobs, tmp_path, monkeypatch):
    """§3.6: a block's `BlobStore` calls run inside it, so the lock is held for a write of the
    file's size; the file is read before it, and the entries keep their order."""
    uploads = _uploads(make_backend, blobs)
    store, backend = uploads.store, uploads.backend
    calls: list[tuple[str, int]] = []
    real_put = blobs.put
    monkeypatch.setattr(blobs, "put", lambda data: calls.append(("put", backend._depth)) or
                        real_put(data))
    real_read = type(tmp_path).read_bytes
    monkeypatch.setattr(type(tmp_path), "read_bytes", lambda path: calls.append(
        ("read", backend._depth)) or real_read(path))
    path = tmp_path / "f.bin"
    path.write_bytes(b"a file's bytes")
    backend.put_node(PLACE)
    item = store.add(file=path, scope=PLACE, token=ALICE, actor=ALICE.owner,
                     principal="interactive")
    assert calls == [("read", 0), ("put", 1)]
    assert blobs.get(item.content["sha256"]) == b"a file's bytes"
    assert [e["event"] for e in backend.audit_iter()] == ["blob.put", "item.add"]


SMALL = b"z" * 65536
SMALL_SHA = hashlib.sha256(SMALL).hexdigest()
_WRITE = Path.write_bytes


def _directory(blob_store_name: str) -> None:
    if blob_store_name != "fs":
        pytest.skip("OpenDAL's writes and the memory store have no seam in this process")


def _write_half(path: Path, data: bytes) -> int:
    _WRITE(Path(path), data[: len(data) // 2])
    raise OSError("no space left on device")


@pytest.mark.parametrize("write", ["put", "stage", "promote"])
def test_a_write_that_fails_part_way_leaves_the_address_as_it_was_and_no_copy(
        blobs, blob_store_name, raw, monkeypatch, write):
    _directory(blob_store_name)
    blobs.defer = lambda sha: None
    if write == "promote":
        blobs.stage(SMALL)
        monkeypatch.setattr(shutil, "copyfile",
                            lambda src, dst: _write_half(dst, Path(src).read_bytes()))
    else:
        monkeypatch.setattr(Path, "write_bytes", _write_half)
    with pytest.raises(OSError):
        getattr(blobs, write)(SMALL_SHA if write == "promote" else SMALL)
    monkeypatch.undo()
    key = f"{'staging' if write == 'stage' else 'sha256'}/{SMALL_SHA}"
    assert raw(blobs, key) is None and blobs._own_names() == []


def test_each_write_takes_a_temporary_name_of_its_own(blobs, blob_store_name, monkeypatch):
    _directory(blob_store_name)
    names: list[str] = []
    monkeypatch.setattr(Path, "write_bytes", lambda p, d: names.append(p.name) or _WRITE(p, d))
    blobs.put(b"one")
    blobs.put(b"two")
    blobs.stage(b"three")
    assert len(names) == 3 and len(set(names)) == 3


def test_a_whole_write_reaches_the_disk_before_its_rename_and_its_rename_after(
        blobs, blob_store_name, monkeypatch):
    """§4: so a power loss leaves the address as it was or whole, never a short file."""
    _directory(blob_store_name)
    calls: list[str] = []
    real_sync, real_replace = os.fsync, os.replace
    monkeypatch.setattr(os, "fsync", lambda fd: calls.append("sync") or real_sync(fd))
    monkeypatch.setattr(os, "replace", lambda a, b: calls.append("rename") or real_replace(a, b))
    blobs.defer = lambda sha: None
    for write in (blobs.put, blobs.stage):
        write(SMALL)
    blobs.promote(SMALL_SHA)
    assert calls == ["sync", "rename", "sync"] * 3


def test_put_writes_an_address_holding_a_file_of_another_size_whole_again(
        blobs, blob_store_name, plant):
    if blob_store_name != "fs":
        pytest.skip("an object store's put writes only where no object is")
    plant(blobs, f"sha256/{SMALL_SHA}", b"")
    assert blobs.put(SMALL) == SMALL_SHA and blobs.get(SMALL_SHA) == SMALL


def test_promote_replaces_a_promoted_copy_that_no_longer_hashes(blobs, plant):
    """§4: a retried `promote` copies again, so bytes lost at the address come back whole."""
    blobs.defer = lambda sha: None
    blobs.stage(SMALL)
    plant(blobs, f"sha256/{SMALL_SHA}", SMALL[:-1])
    assert blobs.promote(SMALL_SHA) is True and blobs.get(SMALL_SHA) == SMALL
