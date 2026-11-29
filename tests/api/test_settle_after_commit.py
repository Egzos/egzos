# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""After a removal that set an agent's kept file's bytes aside commits, the settle deletes its
promoted copy (storage.md §4, v0.7 §AN); one that fails, the lock busy or the store's delete
refused, leaves the record not settled, and the removal answers as it does and the work queued
after it runs all the same. On sqlite and, when `EGZOS_TEST_POSTGRES` names a database, on
postgres, with `test_deleted_bytes.py`'s files. A removal killed for real after its COMMIT runs
in a child process, which reads what it is given on standard input."""

from __future__ import annotations

import hashlib
import json
import logging
import signal
import subprocess
import sys

import pytest
import test_deleted_bytes as moved

from egzos import binding
from egzos.container import Container
from egzos.store import uploads

c, door, sign, places = moved.c, moved.door, moved.sign, moved.places
DATA, SHA, _kept, _full, _events = moved.DATA, moved.SHA, moved._kept, moved._full, moved._events
OTHER = b"another file, staged\n"


def _staged(door, headers, scope):
    """An upload of `OTHER` whose bytes are staged and from which no item was written."""
    opened = door.post("/v1/uploads", headers=headers, json={
        "scope": scope, "name": "g.txt", "mime": "text/plain", "size": len(OTHER),
        "sha256": hashlib.sha256(OTHER).hexdigest()})
    upload = opened.json()["upload"]
    assert door.put(f"/v1/uploads/{upload}", headers=headers, content=OTHER).status_code == 200
    return upload


def _busy(c, monkeypatch):
    """The settle finds the write lock held by another connection, and waits briefly for it."""
    holder, real = Container(c.home), uploads.settle
    if type(c.backend).__name__ == "PostgresBackend":
        begin = c.backend._begin.replace("'10s'", "'50ms'")
        assert begin != c.backend._begin
        monkeypatch.setattr(c.backend, "_begin", begin)
    else:
        c.backend.db.execute("PRAGMA busy_timeout = 50")

    def held(backend, blobs, sha):
        with holder.backend.atomic():
            holder.backend.put_config("held", 1)
            real(backend, blobs, sha)

    monkeypatch.setattr(uploads, "settle", held)
    return holder


def _fault(c, monkeypatch, fault):
    """The settle's lock held by another connection, or its store's delete refused."""
    if fault == "the lock busy":
        return _busy(c, monkeypatch)
    monkeypatch.setattr(c.blobs, "_unpromote", _full)
    return None


FAULTS = ["the lock busy", "the store's delete"]


@pytest.mark.parametrize("fault", FAULTS)
def test_a_settle_that_fails_after_the_commit_leaves_the_answer_and_the_record_not_settled(
        c, door, sign, places, monkeypatch, caplog, fault):
    kept = _kept(c, door, sign, places)
    holder = _fault(c, monkeypatch, fault)
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        answer = door.delete(f"/v1/items/{kept}", headers=sign())
    assert (answer.status_code, answer.json()) == (200, {"result": "tombstoned"})
    kind = "StorageBusy" if holder else "OSError"
    assert f"a removal's bytes were not settled ({kind}); the pass settles them" in [
        r.getMessage() for r in caplog.records]
    assert c.store.get(kept) is None and len(_events(c, "blob.delete")) == 1
    assert c.backend.get_deleted(SHA)["settled"] is False and c.blobs.get(SHA) == DATA
    if holder:
        holder.close()


@pytest.mark.parametrize("fault", FAULTS)
def test_work_queued_after_a_settle_that_fails_still_runs_and_the_removal_lands(
        c, door, sign, places, monkeypatch, fault):
    kept, other = _kept(c, door, sign, places), _staged(door, sign(), places[0].id)
    holder, owner = _fault(c, monkeypatch, fault), c.require_token()
    with c.backend.atomic():  # the settle is queued first, then the staged delete
        assert c.uploads.tombstone(owner, kept, unpromoted_only=True) is not None
        assert c.uploads.discard(owner, other, admin=True)
    assert hashlib.sha256(OTHER).hexdigest() not in c.blobs._staged_names()
    assert c.store.get(kept) is None and c.backend.get_deleted(SHA)["settled"] is False
    assert c.blobs.get(SHA) == DATA
    if holder:
        holder.close()


def test_a_removal_that_sets_nothing_aside_queues_no_settle(c, door, sign, places, monkeypatch):
    kept, calls = _kept(c, door, sign, places), []
    monkeypatch.setattr(uploads, "settle", lambda *a: calls.append(a))
    monkeypatch.setattr(type(c.backend), "deleted_ready", lambda self, role=None: False)
    c.uploads.place = None  # the place is not there: the removal moves nothing
    assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 200
    assert calls == [] and c.blobs.get(SHA) == DATA


#: A removal with `egzos rm`'s owner token in a process of its own, killed after its COMMIT.
_KILLED = """
import json, os, signal, sys
from egzos import binding
from egzos.container import Container
from egzos.store import uploads
given = json.load(sys.stdin)
binding.SCHEMA = given["schema"]
c = Container(given["home"])
uploads.settle = lambda *a: os.kill(os.getpid(), signal.SIGKILL)
c.uploads.tombstone(c.require_token(), given["item"], unpromoted_only=True)
"""


def test_a_removal_killed_after_its_commit_leaves_its_record_not_settled_and_both_copies(
        c, door, sign, places, monkeypatch):
    kept = _kept(c, door, sign, places)
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    given = {"home": str(c.home), "schema": binding.SCHEMA, "item": kept}
    done = subprocess.run([sys.executable, "-c", _KILLED], input=json.dumps(given).encode(),
                          check=False, timeout=120)
    assert done.returncode == -signal.SIGKILL
    assert c.store.get(kept) is None and len(_events(c, "blob.delete")) == 1
    assert c.backend.get_deleted(SHA)["settled"] is False
    assert c.blobs.get(SHA) == DATA and c.blobs._deleted_has(SHA)
    Container(c.home).close()  # the next open's pass settles it
    assert c.backend.get_deleted(SHA)["settled"] is True and c.blobs.get(SHA) is None
