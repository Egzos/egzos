# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A removal's bytes checked in its step a piece at a time (storage.md §4), on every backend and
every blob store: `_intact` answers what `get` answers about the promoted bytes, holding no more
than a piece of them, and `move` asks it in place of `get`, recording as before. What the move
records otherwise is `test_deleted_move.py`'s."""

from __future__ import annotations

import tracemalloc

import pytest
from test_deleted_move import DATA, ITEM, SHA, WHO, _events

from egzos._types import StorageBusy
from egzos.ledger import Ledger
from egzos.store.blobs import PIECE
from egzos.store.deleted import move, purge_after

SAME = bytes(b ^ 1 for b in DATA)  # as many bytes as DATA, hashing to another address


def _remove(backend, blobs):
    with backend.atomic():
        entry = Ledger(backend).append("item.tombstone", subject=ITEM.id, scope=ITEM.scope,
                                       kind="artifact", status="unverified", **WHO)
        return move(backend, blobs, Ledger(backend), item=ITEM, sha=SHA, tombstone=entry), entry


def test_intact_answers_what_get_answers_about_the_promoted_bytes(blobs, plant):
    assert blobs._intact(SHA) is False and blobs.get(SHA) is None  # nothing there
    blobs.stage(DATA)
    assert blobs._intact(SHA) is False and blobs.get(SHA) is None  # staged bytes are not promoted
    blobs.put(DATA)
    assert blobs._intact(SHA) is True and blobs.get(SHA) == DATA
    assert blobs._intact("../" + SHA[3:]) is False and blobs.get("../" + SHA[3:]) is None
    plant(blobs, f"sha256/{SHA}", SAME)
    assert blobs._intact(SHA) is False and blobs.get(SHA) is None


def test_intact_holds_a_piece_at_a_time_never_the_whole_file(blobs):
    data = b"\x5a" * (8 * PIECE)
    sha = blobs.put(data)
    del data
    tracemalloc.start()
    try:
        assert blobs._intact(sha) is True
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 2.5 * PIECE


def test_the_move_reads_the_bytes_through_intact_never_get_and_records_as_before(
        backend, blobs, raw, monkeypatch):
    blobs.put(DATA)
    reads, get, set_aside = [], blobs.get, blobs.set_aside
    monkeypatch.setattr(blobs, "get", lambda sha: reads.append(sha) or get(sha))
    monkeypatch.setattr(blobs, "set_aside", lambda sha: reads.append("copy") or set_aside(sha))
    recorded, tombstone = _remove(backend, blobs)
    assert recorded is True and raw(blobs, f"deleted/{SHA}") == DATA
    by_reading = getattr(blobs, "promotes_by", None) == "read+write+delete"  # memory: no copy
    assert reads == ["copy"] + [SHA] * by_reading  # a `get` only inside such a store's own copy
    [entry] = _events(backend, "blob.delete")
    after = purge_after(tombstone["ts"])
    assert entry["details"] == {"item": ITEM.id, "tombstone": tombstone["seq"],
                                "purge_after": after}
    assert backend.get_deleted(SHA) == {
        "sha256": SHA, "purge_after": after, "settled": False, "purged": False, "item": ITEM.id,
        "delete": entry["seq"], **WHO}


@pytest.mark.parametrize("fault", ["lost", "not the bytes", "the same size, not the bytes"])
def test_bytes_missing_or_not_hashing_at_the_step_move_nothing_and_append_nothing(
        backend, blobs, raw, plant, monkeypatch, fault):
    if fault == "not the bytes":
        plant(blobs, f"sha256/{SHA}", b"other bytes at this address")
    elif fault == "the same size, not the bytes":
        blobs.put(DATA)
        plant(blobs, f"sha256/{SHA}", SAME)
    asked = []
    monkeypatch.setattr(blobs, "set_aside", lambda sha: asked.append(sha) or True)
    recorded, _ = _remove(backend, blobs)
    assert recorded is False and asked == [] and raw(blobs, f"deleted/{SHA}") is None
    assert backend.get_deleted(SHA) is None and _events(backend, "blob.delete") == []
    assert len(_events(backend, "item.tombstone")) == 1  # the removal itself proceeds


def test_a_read_that_fails_at_the_step_fails_the_removal_as_busy_and_writes_nothing(
        backend, blobs, raw, monkeypatch):
    blobs.put(DATA)

    def failing(_sha):
        raise OSError("the read failed")

    monkeypatch.setattr(blobs, "_intact", failing)
    with pytest.raises(StorageBusy):
        _remove(backend, blobs)
    assert raw(blobs, f"deleted/{SHA}") is None and backend.get_deleted(SHA) is None
    assert _events(backend, "blob.delete") == [] and _events(backend, "item.tombstone") == []


def test_intact_raises_where_get_raises_on_bytes_that_are_there_and_cannot_be_read(
        blobs, monkeypatch):
    blobs.put(DATA)
    if hasattr(blobs, "op"):  # an object store: its operator's reads fail, the key not missing

        class Failing:
            def __init__(self, op):
                self._op = op

            def __getattr__(self, name):
                if name in ("open", "read"):  # the key is there (`exists`), and its read fails
                    raise RuntimeError("the operator failed")
                return getattr(self._op, name)

        monkeypatch.setattr(blobs, "op", Failing(blobs.op))
        error: type[Exception] = RuntimeError
    else:  # the directory store: the file is there and its open fails
        path = blobs.root / "sha256" / SHA
        path.chmod(0)  # put back in the `finally` below
        error = PermissionError
    try:
        with pytest.raises(error):
            blobs.get(SHA)
        with pytest.raises(error):
            blobs._intact(SHA)
    finally:
        if not hasattr(blobs, "op"):
            (blobs.root / "sha256" / SHA).chmod(0o600)

