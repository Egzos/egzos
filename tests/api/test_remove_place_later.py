# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""An agent's kept file removed with its place (rest.md §4.8, storage.md §4): the removal records
it for the place for deleted bytes with no storage request, and the pass copies it after the
COMMIT, woken by the removal on a running door; a copy that fails is tried again by the next pass,
bytes missing at the copy close the record with nothing copied, and the purge deletes bytes that
never reached the place, where nothing holds them."""

from __future__ import annotations

import asyncio
import threading

import test_holds as files
import test_remove_place as base
import test_remove_place_holds as holds
from fastapi.testclient import TestClient

from egzos.api import app as rest
from egzos.container import passing
from egzos.store import deleted

c, door, sign = base.c, base.door, base.sign
alice, _rm, _events, _yes = holds.alice, base._rm, base._events, holds._yes
SHA = files.SHA


def _removed(c, door, alice, sign):
    """A thread holding one of an agent's kept files, removed; its record as the removal left it."""
    top = holds._make(door, alice, "top")
    files._file(c, door, sign("alice", "a1"), top)
    first = _rm(door, alice, top).json()
    assert _yes(door, alice, top, first).json() == {"result": "removed"}
    record = c.backend.get_deleted(SHA)
    assert (record["copied"], record["settled"], record["purged"]) == (False, False, False)
    return record


def test_a_copy_that_fails_leaves_the_record_for_the_next_pass(c, door, alice, sign, monkeypatch):
    _removed(c, door, alice, sign)

    def down(sha):
        raise OSError("the store did not answer")
    with monkeypatch.context() as m:
        m.setattr(c.blobs, "set_aside", down)
        c._deleted()
    record = c.backend.get_deleted(SHA)
    assert (record["copied"], record["settled"]) == (False, False)
    assert c.blobs.get(SHA) == files.DATA and not c.blobs._deleted_has(SHA)
    c._deleted()
    assert c.backend.get_deleted(SHA)["copied"] is True and c.blobs._deleted_has(SHA)
    assert c.blobs.get(SHA) is None and c.ledger.verify()["ok"]


def test_bytes_missing_at_the_copy_close_the_record_and_the_purge_still_finishes_it(
        c, door, alice, sign, monkeypatch):
    record = _removed(c, door, alice, sign)
    (c.blobs.root / "sha256" / SHA).write_bytes(b"bytes that do not hash to their address")
    c._deleted()
    closed = c.backend.get_deleted(SHA)
    assert (closed["copied"], closed["settled"], closed["found"]) == (False, True, "missing")
    assert not c.blobs._deleted_has(SHA) and _events(c, "blob.purge") == []
    monkeypatch.setattr(deleted, "now_iso", lambda: record["purge_after"])
    c._deleted()
    assert c.backend.get_deleted(SHA)["purged"] is True
    assert not (c.blobs.root / "sha256" / SHA).exists()
    purge = _events(c, "blob.purge")
    assert len(purge) == 1 and purge[0]["details"]["delete"] == record["delete"]


def test_bytes_never_copied_are_deleted_at_their_purge_after(c, door, alice, sign, monkeypatch):
    record = _removed(c, door, alice, sign)
    monkeypatch.setattr(deleted, "now_iso", lambda: record["purge_after"])
    c._deleted()
    assert c.backend.get_deleted(SHA)["purged"] is True and len(_events(c, "blob.purge")) == 1
    assert c.blobs.get(SHA) is None and not c.blobs._deleted_has(SHA)
    assert c.ledger.verify()["ok"]


def test_the_removal_wakes_a_running_doors_pass(c, door, alice, sign, monkeypatch):
    settled, real = threading.Event(), deleted._settle

    def settle(backend, blobs, sha):
        real(backend, blobs, sha)
        settled.set()

    monkeypatch.setattr(deleted, "_settle", settle)
    with TestClient(rest.create_app(c)):
        top = holds._make(door, alice, "top")
        files._file(c, door, sign("alice", "a1"), top)
        assert _yes(door, alice, top, _rm(door, alice, top).json()).json() == {"result": "removed"}
        # the running door's own thread copies and settles it: this thread reads nothing of the
        # store meanwhile, since a store's connection has one caller at a time
        assert settled.wait(30)
    record = c.backend.get_deleted(SHA)
    assert (record["copied"], record["settled"]) == (True, True) and c.blobs._deleted_has(SHA)


def test_a_wake_during_a_pass_runs_another_after_it(c, monkeypatch):
    runs = []
    real = c.passes

    def passes():
        runs.append(1)
        if len(runs) == 1:
            c.wake()  # as a removal committing while the pass reads its lists
        yield from real()

    monkeypatch.setattr(c, "passes", passes)

    async def run():
        async with passing(c, clock=lambda: 0.0):
            c.wake()
            for _ in range(1000):
                if len(runs) >= 2:
                    break
                await asyncio.sleep(0)

    asyncio.run(run())
    assert len(runs) == 2 and c._waker is None


def test_a_wake_on_a_door_that_is_ending_does_nothing(c):
    def ended() -> None:
        raise RuntimeError("Event loop is closed")

    c._waker = ended
    c.wake()  # the records are committed; the pass at the next open copies them
