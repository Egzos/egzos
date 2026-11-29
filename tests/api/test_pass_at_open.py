# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The pass for deleted bytes at open (storage.md §4, v0.7 §AN), after a removal at the door of an
agent's kept file: on sqlite and, when `EGZOS_TEST_POSTGRES` names a database, on postgres, with
`test_deleted_bytes.py`'s files. An open killed for real between a purge's COMMIT and its delete
runs in a child process, which reads what it is given on standard input."""

from __future__ import annotations

import json
import logging
import signal
import subprocess
import sys

import test_deleted_bytes as moved

from egzos import binding
from egzos.container import Container
from egzos.store import deleted
from egzos.store.deleted import purge_after

c, door, sign, places = moved.c, moved.door, moved.sign, moved.places
DATA, SHA, _kept, _events = moved.DATA, moved.SHA, moved._kept, moved._events


def _removed(c, door, sign, places):
    """An agent's kept file removed at the door, its bytes set aside; when they fall due."""
    kept = _kept(c, door, sign, places)
    assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 200
    return purge_after(_events(c, "item.tombstone")[-1]["ts"])


def test_an_open_after_purge_after_deletes_the_bytes_for_good_and_the_chain_still_verifies(
        c, door, sign, places, monkeypatch):
    due = _removed(c, door, sign, places)
    monkeypatch.setattr(deleted, "now_iso", lambda: due)
    Container(c.home).close()
    [entry] = _events(c, "blob.purge")
    assert (entry["actor"], entry["principal"], entry["details"]) == (
        "user:alice", "interactive", {"delete": _events(c, "blob.delete")[0]["seq"]})
    assert c.backend.get_deleted(SHA)["purged"] is True and not c.blobs._deleted_has(SHA)
    assert c.blobs.get(SHA) is None and not c.blobs.exists(SHA)  # it resolves nowhere
    assert c.ledger.verify()["ok"] is True


def test_the_place_not_there_is_said_once_an_open_however_many_removals_read_it(
        c, door, sign, places, monkeypatch, caplog):
    first, second = (_kept(c, door, sign, places) for _ in range(2))
    if type(c.backend).__name__ == "PostgresBackend":  # the container's role cannot drop it
        monkeypatch.setattr(c.backend, "_place_missing", lambda role: "index deleted_blobs_due")
    else:
        c.backend.db.execute("DROP INDEX deleted_blobs_due")
    c.backend._indexed = c.uploads.place = None
    with caplog.at_level(logging.WARNING):
        c._deleted()  # the open's pass reads it first
        for item_id in (first, second):
            assert door.delete(f"/v1/items/{item_id}", headers=sign()).status_code == 200
    assert [m for m in caplog.messages if "is not ready" in m] == [
        "the place for deleted bytes is not ready: index deleted_blobs_due"]
    assert c.blobs.get(SHA) == DATA and c.uploads.place is False


def test_an_open_whose_pass_raises_still_opens_and_says_so(c, monkeypatch, caplog):
    monkeypatch.setattr(deleted, "steps", lambda *a, **k: [][0])  # raises IndexError
    with caplog.at_level(logging.WARNING, logger="egzos.container"):
        Container(c.home).close()
    assert "the pass for deleted bytes did not run (IndexError)" in caplog.messages


#: An open in a process of its own whose pass is killed between a purge's COMMIT and its delete.
_KILLED = """
import json, os, signal, sys
from egzos import binding
from egzos.container import Container
from egzos.store import deleted
given = json.load(sys.stdin)
binding.SCHEMA = given["schema"]
deleted.now_iso = lambda: given["due"]
deleted._drop = lambda *a: os.kill(os.getpid(), signal.SIGKILL)
Container(given["home"])
"""


def test_an_open_killed_after_its_purges_commit_leaves_a_purged_record_and_its_copy(
        c, door, sign, places):
    due = _removed(c, door, sign, places)
    given = {"home": str(c.home), "schema": binding.SCHEMA, "due": due}
    done = subprocess.run([sys.executable, "-c", _KILLED], input=json.dumps(given).encode(),
                          check=False, timeout=120)
    assert done.returncode == -signal.SIGKILL
    assert c.backend.get_deleted(SHA)["purged"] is True and len(_events(c, "blob.purge")) == 1
    assert c.blobs._deleted_has(SHA)  # the copy no unpurged record names: a later piece's
