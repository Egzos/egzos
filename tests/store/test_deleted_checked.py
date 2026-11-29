# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A removal's bytes checked before its block (storage.md §4), on every backend and every blob
store: `_intact` answers what `get` answers about the promoted bytes, reading them in pieces, with
the file's mark, and `move` given the address it moves and that mark as `checked` does not read
them again; any other address or mark, or none, reads them in the block as before. A store whose
operator marks a key by its size alone (memory) gives no mark, so its block reads as before. What
the door and `egzos rm` pass is `tests/api/test_removal_checked.py`'s."""

from __future__ import annotations

import time
import tracemalloc

import pytest
from test_deleted_move import DATA, ITEM, SHA, WHO, _events

from egzos.ledger import Ledger
from egzos.store.deleted import move

PIECE = 1 << 20  # how much of a file the stores' check holds at once
SAME = bytes(b ^ 1 for b in DATA)  # as many bytes as DATA, hashing to another address


def _remove(backend, blobs, checked):
    with backend.atomic():
        entry = Ledger(backend).append("item.tombstone", subject=ITEM.id, scope=ITEM.scope,
                                       kind="artifact", status="unverified", **WHO)
        return move(backend, blobs, Ledger(backend), item=ITEM, sha=SHA, tombstone=entry,
                    checked=checked), entry


def _counting(blobs, monkeypatch):
    reads, get = [], blobs.get
    monkeypatch.setattr(blobs, "get", lambda sha: reads.append(sha) or get(sha))
    return reads


def _copies_by_reading(blobs) -> bool:
    """A store whose own `set_aside` is a read that re-hashes: memory, which has no copy."""
    return getattr(blobs, "promotes_by", None) == "read+write+delete"


def _marks(blobs, blob_store_name) -> bool:
    marks = blobs._mark(SHA) is not None
    assert marks is (blob_store_name != "opendal-memory")
    return marks


def _rewritten(blobs, mark, write) -> None:
    """`write` again until the store marks the file otherwise than `mark`, as its clock allows."""
    for _ in range(200):
        write()
        if mark is None or blobs._mark(SHA) != mark:
            return
        time.sleep(0.01)
    raise AssertionError("a file written again is marked as it was before")


def test_intact_answers_what_get_answers_about_the_promoted_bytes(blobs, blob_store_name, plant):
    assert blobs._intact(SHA) is None  # nothing there
    blobs.stage(DATA)
    assert blobs._intact(SHA) is None  # staged bytes are no promoted bytes
    blobs.put(DATA)
    assert blobs._intact(SHA) == blobs._mark(SHA) and blobs._intact("../" + SHA[3:]) is None
    assert (blobs._intact(SHA) is not None) is _marks(blobs, blob_store_name)
    plant(blobs, f"sha256/{SHA}", b"other bytes at this address")
    assert blobs._intact(SHA) is None and blobs.get(SHA) is None


def test_intact_holds_a_piece_at_a_time_never_the_whole_file(blobs):
    data = b"\x5a" * (8 * PIECE)
    sha = blobs.put(data)
    del data
    tracemalloc.start()
    try:
        assert (blobs._intact(sha) is not None) is (blobs._mark(sha) is not None)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 2.5 * PIECE


def test_with_its_address_checked_the_block_reads_no_bytes_and_records_as_before(
        backend, blobs, blob_store_name, raw, monkeypatch):
    blobs.put(DATA)
    checked = (SHA, blobs._intact(SHA))
    reads = _counting(blobs, monkeypatch)
    recorded, tombstone = _remove(backend, blobs, checked)
    assert recorded is True and raw(blobs, f"deleted/{SHA}") == DATA
    reading, marks = _copies_by_reading(blobs), _marks(blobs, blob_store_name)
    assert len(reads) == reading + (not marks)  # the store's own copy; no mark, a read
    [entry] = _events(backend, "blob.delete")
    assert entry["details"]["tombstone"] == tombstone["seq"]
    assert backend.get_deleted(SHA)["delete"] == entry["seq"]


@pytest.mark.parametrize("checked", [None, "another address", (SHA, ("another",))],
                         ids=["no check", "another address", "another mark"])
def test_without_a_check_of_the_file_it_moves_the_block_reads_the_bytes_as_before(
        backend, blobs, raw, monkeypatch, checked):
    blobs.put(DATA)
    if checked == "another address":  # the file's own mark, checked for other bytes
        checked = ("b" * 64, blobs._mark(SHA))
    reads = _counting(blobs, monkeypatch)
    assert _remove(backend, blobs, checked)[0] is True and raw(blobs, f"deleted/{SHA}") == DATA
    assert reads[0] == SHA and len(reads) == (2 if _copies_by_reading(blobs) else 1)


def test_bytes_gone_since_their_check_move_nothing_and_the_removal_proceeds(backend, blobs, raw):
    blobs.put(DATA)
    checked = (SHA, blobs._intact(SHA))
    blobs._unpromote(SHA)
    recorded, _ = _remove(backend, blobs, checked)
    assert recorded is False and raw(blobs, f"deleted/{SHA}") is None
    assert backend.get_deleted(SHA) is None and _events(backend, "blob.delete") == []
    assert len(_events(backend, "item.tombstone")) == 1


def test_bytes_replaced_since_their_check_move_nothing_and_the_removal_proceeds(
        backend, blobs, raw, plant):
    blobs.put(DATA)
    checked = (SHA, blobs._intact(SHA))
    plant(blobs, f"sha256/{SHA}", b"other")
    recorded, _ = _remove(backend, blobs, checked)
    assert recorded is False and raw(blobs, f"deleted/{SHA}") is None
    assert backend.get_deleted(SHA) is None and _events(backend, "blob.delete") == []


@pytest.mark.parametrize("how", ["by rename", "in place"])
def test_bytes_of_the_same_size_replaced_since_their_check_move_nothing(
        backend, blobs, blob_store_name, raw, plant, tmp_path, how):
    blobs.put(DATA)
    checked = (SHA, blobs._intact(SHA))
    root = {"fs": tmp_path / "blobs", "opendal-fs": tmp_path / "objects"}.get(blob_store_name)
    if root is not None and how == "in place":  # the same file, its bytes written over
        def write():
            with open(root / "sha256" / SHA, "r+b") as f:
                f.write(SAME)
        _rewritten(blobs, checked[1], write)
    elif blob_store_name == "fs":  # another file renamed over it: another file at once
        blobs._whole(root / "sha256" / SHA, lambda tmp: tmp.write_bytes(SAME))
        assert blobs._mark(SHA) != checked[1]
    else:
        _rewritten(blobs, checked[1], lambda: plant(blobs, f"sha256/{SHA}", SAME))
    recorded, _ = _remove(backend, blobs, checked)
    assert recorded is False and raw(blobs, f"deleted/{SHA}") is None
    assert backend.get_deleted(SHA) is None and _events(backend, "blob.delete") == []
