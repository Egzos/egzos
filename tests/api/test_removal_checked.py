# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A removal that would send an agent's kept file's bytes to the place for deleted bytes checks
them before its block (storage.md §4): at the REST door on a worker thread, after the route's own
refusals and outside the lock, while the door answers other requests; with `egzos rm` before its
own block. The block decides everything again, and reads the bytes itself only where they were
not checked. On sqlite and, when `EGZOS_TEST_POSTGRES` names a database, on postgres, with
`test_deleted_bytes.py`'s files."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import threading
import time

import httpx
import pytest
import test_copy_entry as entry
import test_deleted_bytes as at

from egzos.api.app import create_app
from egzos.cli import main
from egzos.container import OWNER
from egzos.store import deleted
from egzos.store.blobs import BlobStore
from egzos.store.deleted import purge_after

c, door, sign, places = at.c, at.door, at.sign, at.places
SHA, _kept, _events, _kept_its_bytes = at.SHA, at._kept, at._events, at._kept_its_bytes


@pytest.fixture
def reads(c, monkeypatch):
    """Each check's thread and block depth, and each address the block's `get` read."""
    seen = {"checks": [], "gets": []}
    intact, get = c.blobs._intact, c.blobs.get
    monkeypatch.setattr(c.blobs, "_intact", lambda sha: seen["checks"].append(
        (sha, threading.get_ident(), c.backend._depth)) or intact(sha))
    monkeypatch.setattr(c.blobs, "get", lambda sha: seen["gets"].append(sha) or get(sha))
    return seen


def _as_before(c, kept):
    """The removal's entries and record as a removal that checked nothing writes them."""
    tombstone, [entry] = _events(c, "item.tombstone")[-1], _events(c, "blob.delete")
    assert tombstone["details"] == {"kind": "artifact", "status": "unverified"}
    assert entry["details"] == {"item": kept, "tombstone": tombstone["seq"],
                                "purge_after": purge_after(tombstone["ts"])}
    assert c.backend.get_deleted(SHA)["delete"] == entry["seq"]
    assert c.blobs._deleted_has(SHA) and c.blobs.get(SHA) is None  # settled after the COMMIT


def test_the_door_checks_the_bytes_on_a_worker_outside_the_lock_and_the_block_reads_none(
        c, door, sign, places, reads, monkeypatch):
    kept, loop, tombstone = _kept(c, door, sign, places), [], c.uploads.tombstone
    monkeypatch.setattr(c.uploads, "tombstone", lambda *a, **k: loop.append(
        threading.get_ident()) or tombstone(*a, **k))
    answer = door.delete(f"/v1/items/{kept}", headers=sign())
    assert (answer.status_code, answer.json()) == (200, {"result": "tombstoned"})
    [(sha, thread, depth)] = reads["checks"]
    assert (sha, depth, reads["gets"]) == (SHA, 0, []) and loop and thread not in loop
    _as_before(c, kept)


def test_egzos_rm_checks_the_bytes_before_its_block_and_answers_as_before(
        c, door, sign, places, reads, monkeypatch, capsys):
    kept = _kept(c, door, sign, places)
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    store, gets = "egzos.store.blobs.BlobStore", []  # the terminal's own container's
    intact = BlobStore._intact
    monkeypatch.setattr(f"{store}._intact", lambda self, sha: reads["checks"].append(
        (sha, 0, 0)) or intact(self, sha))
    monkeypatch.setattr(f"{store}.get", lambda self, sha: gets.append(sha))
    capsys.readouterr()
    assert main(["--json", "rm", kept]) == 0
    assert json.loads(capsys.readouterr().out) == {"id": kept, "tombstoned": True}
    assert [s for s, _, _ in reads["checks"]] == [SHA] and gets == []
    assert c.backend.get_deleted(SHA)["item"] == kept


def test_who_may_not_remove_and_removals_that_move_nothing_read_no_bytes(
        c, door, sign, places, reads, monkeypatch):
    a = places[0].id
    kept = _kept(c, door, sign, places)
    assert door.delete(f"/v1/items/{kept}", headers=sign("helper")).status_code != 200
    with monkeypatch.context() as patch:  # the place not ready
        patch.setattr(type(c.backend), "deleted_ready", lambda self, role=None: False)
        c.uploads.place = None
        assert door.delete(f"/v1/items/{_kept(c, door, sign, places)}",
                           headers=sign()).status_code == 200
    c.uploads.place = None
    staged = at._file(c, door, sign("helper"), a)  # still staged: an agent's, not kept
    persons = at._copy(door, sign(), kept, a)["item"]["id"]  # holds the address
    for item_id in (staged, persons, "i-nothing"):
        door.delete(f"/v1/items/{item_id}", headers=sign())
    promoted = _kept(c, door, sign, places)
    at._confirmed(door, f"/v1/items/{promoted}/promote", sign())
    assert at._delete(door, sign, promoted, confirm=True).status_code == 200
    assert reads["checks"] == [] and _kept_its_bytes(c)


@pytest.mark.parametrize("since", ["removed", "promoted", "held by a person's copy",
                                   "bytes gone", "bytes replaced", "same size, by rename",
                                   "same size in place, its time put back"])
def test_what_changed_between_the_check_and_the_block_is_decided_in_the_block(
        c, door, sign, places, reads, since):
    kept = _kept(c, door, sign, places)
    checked = c.uploads.checked(c.uploads.aside(c.owner, kept))
    assert checked[0] == SHA
    if since == "removed":
        assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 200
    elif since == "promoted":
        at._confirmed(door, f"/v1/items/{kept}/promote", sign())
    elif since == "held by a person's copy":
        at._copy(door, sign(), kept, places[0].id)
    elif since.startswith("same size"):  # as many bytes, not hashing to the address
        path, same = c.blobs.root / "sha256" / SHA, bytes(b ^ 1 for b in at.DATA)
        if since == "same size, by rename":
            c.blobs._whole(path, lambda tmp: tmp.write_bytes(same))
        else:  # the same file written over, its time set back: only the file's change tells
            st = os.stat(path)
            for _ in range(200):
                with open(path, "r+b") as f:
                    f.write(same)
                os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))
                if c.blobs._mark(SHA) != checked[1]:
                    break
                time.sleep(0.01)
        assert c.blobs._mark(SHA) != checked[1]
    else:
        c.blobs._unpromote(SHA)
        if since == "bytes replaced":  # another file at the address, its bytes not hashing to it
            c.blobs._whole(c.blobs.root / "sha256" / SHA, lambda tmp: tmp.write_bytes(b"other"))
    deletes = len(_events(c, "blob.delete"))
    gone = c.uploads.tombstone(c.owner, kept, checked=checked)
    assert (gone is None) is (since == "removed") and c.store.get(kept) is None
    assert len(_events(c, "blob.delete")) == deletes
    assert since == "removed" or _kept_its_bytes(c)


def test_a_check_before_the_block_that_fails_leaves_the_answer_to_the_block(
        c, door, sign, places, reads, monkeypatch):
    kept, get_node = _kept(c, door, sign, places), c.backend.get_node
    monkeypatch.setattr(c.backend, "get_node", lambda node_id: get_node(node_id) if
                        c.backend._depth else (_ for _ in ()).throw(OSError("unread")))
    answer = door.delete(f"/v1/items/{kept}", headers=sign())
    assert (answer.status_code, answer.json()) == (200, {"result": "tombstoned"})
    assert reads["checks"] == [] and reads["gets"] == [SHA]  # the block read them, as before
    _as_before(c, kept)


def test_the_door_answers_and_writes_while_a_large_files_check_runs(c, door, sign, places,
                                                                   monkeypatch):
    kept, order = _kept(c, door, sign, places), []
    entered, go, intact = threading.Event(), threading.Event(), c.blobs._intact

    def slow(sha):  # a store that answers only once released
        entered.set()
        order.append("released" if go.wait(5) else "timed out")
        return intact(sha)

    monkeypatch.setattr(c.blobs, "_intact", slow)

    async def run():
        transport = httpx.ASGITransport(app=create_app(c))
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            removal = asyncio.ensure_future(client.delete(f"/v1/items/{kept}", headers=sign()))
            assert await asyncio.to_thread(entered.wait, 5)
            try:
                note = await asyncio.wait_for(client.post("/v1/items", headers=sign(), json={
                    "body": "written meanwhile", "scope": places[0].id}), 5)
                order.append("note")
            finally:
                go.set()
            return note, await removal

    note, removal = asyncio.run(run())
    assert order == ["note", "released"] and note.status_code == 200
    assert (removal.status_code, removal.json()) == (200, {"result": "tombstoned"})
    assert c.backend.get_deleted(SHA)["item"] == kept


def test_a_removal_the_route_refuses_reads_no_bytes(c, door, sign, places, reads):
    kept = _kept(c, door, sign, places)
    narrow = c.auth.mint(principal="interactive", owner=OWNER, client="cli2", role="admin",
                         scopes=[places[1].id], actor=OWNER, by_principal="interactive")
    elsewhere = {"Authorization": f"Bearer {narrow.secret}", "Origin": entry.EGZOS}
    answers = [door.delete(f"/v1/items/{kept}?then=1", headers=sign()).status_code,
               door.request("DELETE", f"/v1/items/{kept}", headers=sign(),
                            content=b"{not json").status_code,
               door.delete(f"/v1/items/{kept}", headers=elsewhere).status_code]
    assert 200 not in answers, answers
    assert reads["checks"] == [] and c.store.get(kept) is not None


class _Watched:
    """The backend as `Uploads` sees it, noting the thread of each use."""

    def __init__(self, backend, threads):
        self._backend, self._threads = backend, threads

    def __getattr__(self, name):
        self._threads.add(threading.get_ident())
        return getattr(self._backend, name)


def test_the_check_on_its_worker_touches_the_blob_store_alone(c, door, sign, places, reads,
                                                              monkeypatch):
    kept, threads = _kept(c, door, sign, places), set()
    monkeypatch.setattr(c.uploads, "backend", _Watched(c.backend, threads))
    assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 200
    [(_, worker, _)] = reads["checks"]
    assert threads and worker not in threads


def test_a_lookup_that_fails_is_logged_once_by_the_block(c, door, sign, places, reads, caplog,
                                                         monkeypatch):
    kept = _kept(c, door, sign, places)
    monkeypatch.setattr(c.backend, "upload_of", lambda _: ["not", "a", "record"])
    with caplog.at_level(logging.WARNING, logger=deleted.__name__):
        assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 200
    assert [r.getMessage() for r in caplog.records if r.name == deleted.__name__] == [
        "bytes were kept: what holds their address could not be read (AttributeError)"]
    assert reads["checks"] == [] and _kept_its_bytes(c)
