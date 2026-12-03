# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A person's removal of an agent's kept file no person promoted sends its bytes to the place for
deleted bytes, with their record and `blob.delete`, at the door and with `egzos rm` (storage.md §4,
rest.md §4, v0.7 §AN); every other removal keeps them. On sqlite and, when `EGZOS_TEST_POSTGRES`
names a database, on postgres, with `test_holds.py`'s files, kept by the door. A
removal killed for real before its COMMIT runs in a child process, which reads what it is given
on standard input."""

from __future__ import annotations

import json
import signal
import subprocess
import sys

import pytest
import test_holds as holds

from egzos import binding
from egzos.backends import sqlite
from egzos.cli import main
from egzos.container import Container
from egzos.store.deleted import purge_after

c, door, sign, places = holds.c, holds.door, holds.sign, holds.places
DATA, SHA, _file, _copy = holds.DATA, holds.SHA, holds._file, holds._copy
_confirmed, _apart = holds._confirmed, holds._apart


def _events(c, name):
    return [e for e in c.backend.audit_iter() if e["event"] == name]


def _kept(c, door, sign, places):
    return _file(c, door, sign("helper"), places[0].id, keep=True)


def _delete(door, sign, item_id, *, confirm=False):
    if not confirm:
        return door.delete(f"/v1/items/{item_id}", headers=sign())
    first = door.request("DELETE", f"/v1/items/{item_id}", headers=sign()).json()
    proof = {"challenge": first["challenge"], "proof": "button"}
    return door.request("DELETE", f"/v1/items/{item_id}", headers=sign(),
                        json={"confirm": proof})


def _full(*_):
    raise OSError("no space left")


def _kept_its_bytes(c):
    """Nothing went to the place: no record, no copy there, no `blob.delete`."""
    return (c.backend.get_deleted(SHA) is None and not c.blobs._deleted_has(SHA)
            and _events(c, "blob.delete") == [])


def test_removing_an_agents_kept_file_sets_its_bytes_aside_and_settles_after_the_commit(
        c, door, sign, places):
    kept = _kept(c, door, sign, places)
    answer = door.delete(f"/v1/items/{kept}", headers=sign())
    assert (answer.status_code, answer.json()) == (200, {"result": "tombstoned"})
    tombstone, [entry] = _events(c, "item.tombstone")[-1], _events(c, "blob.delete")
    assert tombstone["details"] == {"kind": "artifact", "status": "unverified"}
    after = purge_after(tombstone["ts"])
    assert (entry["subject"], entry["scope"], entry["actor"], entry["principal"]) == (
        SHA, places[0].id, "user:alice", "interactive")
    assert entry["details"] == {"item": kept, "tombstone": tombstone["seq"], "purge_after": after}
    assert c.backend.get_deleted(SHA) == {
        "sha256": SHA, "purge_after": after, "settled": True, "purged": False, "item": kept,
        "delete": entry["seq"], "actor": "user:alice", "principal": "interactive"}
    assert c.blobs._deleted_has(SHA) and c.blobs.get(SHA) is None  # settled after the COMMIT


def test_egzos_rm_sets_an_agents_kept_file_aside_and_answers_as_for_any_item(
        c, door, sign, places, monkeypatch, capsys):
    kept = _kept(c, door, sign, places)
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    capsys.readouterr()
    assert main(["--json", "rm", kept]) == 0
    assert json.loads(capsys.readouterr().out) == {"id": kept, "tombstoned": True}
    [entry] = _events(c, "blob.delete")
    assert (entry["principal"], c.backend.get_deleted(SHA)["item"]) == ("interactive", kept)
    assert _events(c, "item.tombstone")[-1]["details"] == {"kind": "artifact",
                                                           "status": "unverified"}


def test_a_removed_file_whose_address_another_item_holds_keeps_its_bytes_and_a_lapsing_holder_too(
        c, door, sign, places):
    kept = _kept(c, door, sign, places)
    persons = _copy(door, sign(), kept, _apart(c, places[0].id))["item"]["id"]
    for item_id in (kept, persons):  # the person's copy holds, and its own removal is a person's
        answer = door.delete(f"/v1/items/{item_id}", headers=sign())
        assert (answer.status_code, answer.json()) == (200, {"result": "tombstoned"})
    assert _kept_its_bytes(c) and c.blobs.get(SHA) == DATA
    assert [e["details"] for e in _events(c, "item.tombstone")][-2:] == [
        {"kind": "artifact", "status": "unverified"}] * 2  # the same whether bytes went or not


@pytest.mark.parametrize("promoted", [False, True], ids=["an agent's chain", "a promoted chain"])
def test_an_agents_copy_removed_after_its_source_moves_the_bytes_unless_a_person_promoted_one(
        c, door, sign, places, promoted):
    kept = _kept(c, door, sign, places)
    if promoted:
        _confirmed(door, f"/v1/items/{kept}/promote", sign())
    copy = _copy(door, sign("helper"), kept, _apart(c, places[0].id))["item"]["id"]
    assert _delete(door, sign, kept, confirm=promoted).status_code == 200
    assert _kept_its_bytes(c)  # its copy holds the address
    assert _delete(door, sign, copy).status_code == 200
    assert _kept_its_bytes(c) is promoted
    assert promoted or c.backend.get_deleted(SHA)["item"] == copy


@pytest.mark.parametrize("fault", ["lost", "not the bytes"])
def test_a_promoted_copy_lost_or_not_the_bytes_moves_nothing_and_the_removal_still_lands(
        c, door, sign, places, fault):
    kept = _kept(c, door, sign, places)
    c.blobs._unpromote(SHA)
    if fault == "not the bytes":
        c.blobs._whole(c.blobs.root / "sha256" / SHA, lambda tmp: tmp.write_bytes(b"other"))
    answer = door.delete(f"/v1/items/{kept}", headers=sign())
    assert (answer.status_code, answer.json()) == (200, {"result": "tombstoned"})
    assert c.store.get(kept) is None and _kept_its_bytes(c)


def test_a_copy_that_fails_answers_busy_at_the_door_and_the_terminal_and_writes_nothing(
        c, door, sign, places, monkeypatch, capsys):
    kept = _kept(c, door, sign, places)
    monkeypatch.setattr(c.blobs, "set_aside", _full)
    before = len(list(c.backend.audit_iter()))
    assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 503
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.setattr("egzos.store.blobs.BlobStore.set_aside", _full)  # the terminal's own
    capsys.readouterr()
    assert main(["--json", "rm", kept]) == 1
    assert json.loads(capsys.readouterr().out) == {"error": "busy"}
    assert c.store.get(kept) is not None and len(list(c.backend.audit_iter())) == before
    assert c.backend.get_deleted(SHA) is None


def test_a_lookup_the_store_refuses_keeps_the_bytes_and_the_removal_still_lands(
        c, door, sign, places, monkeypatch):
    kept = _kept(c, door, sign, places)
    if type(c.backend).__name__ == "PostgresBackend":  # refused by the server, inside the block
        monkeypatch.setitem(c.backend._reads, "ITEMS_NAMING", "SELECT 1 FROM nowhere WHERE %s = ''")
    else:
        monkeypatch.setattr(sqlite, "ITEMS_NAMING", "SELECT 1 FROM nowhere WHERE ? = ''")
    answer = door.delete(f"/v1/items/{kept}", headers=sign())
    assert (answer.status_code, answer.json()) == (200, {"result": "tombstoned"})
    assert c.store.get(kept) is None and _events(c, "item.tombstone")[-1]["subject"] == kept
    assert _kept_its_bytes(c) and c.blobs.get(SHA) == DATA


def test_without_the_place_or_from_a_client_a_removal_moves_nothing(
        c, door, sign, places, monkeypatch):
    kept = _kept(c, door, sign, places)
    assert door.delete(f"/v1/items/{kept}", headers=sign("helper")).status_code != 200
    assert c.store.get(kept) is not None and _kept_its_bytes(c)  # no client removes
    monkeypatch.setattr(type(c.backend), "deleted_ready", lambda self, role=None: False)
    opened = Container(c.home)
    assert opened.uploads.place is None  # the open's pass reads it, a removal's reading not
    opened.close()
    c.uploads.place = None
    assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 200
    assert _kept_its_bytes(c) and c.blobs.get(SHA) == DATA and c.uploads.place is False
    monkeypatch.undo()  # the place is there now, on the same open: the next removal reads it
    again = _kept(c, door, sign, places)
    assert door.delete(f"/v1/items/{again}", headers=sign()).status_code == 200
    assert c.uploads.place is True and c.backend.get_deleted(SHA)["item"] == again


def test_whether_the_place_is_there_is_read_once_for_an_open_once_it_is(
        c, door, sign, places, monkeypatch):
    first, second = (_kept(c, door, sign, places) for _ in range(2))
    real, reads = type(c.backend).deleted_ready, []
    monkeypatch.setattr(type(c.backend), "deleted_ready",
                        lambda self, role=None: reads.append(1) or real(self, role))
    c.uploads.place = None
    for item_id in (first, second):
        assert door.delete(f"/v1/items/{item_id}", headers=sign()).status_code == 200
    assert len(reads) == 1 and c.uploads.place is True
    assert c.backend.get_deleted(SHA)["item"] == second


#: A removal with `egzos rm`'s owner token in a process of its own, killed at the window named.
_KILLED = """
import json, os, signal, sys
from egzos import binding
from egzos.container import Container
given = json.load(sys.stdin)
binding.SCHEMA = given["schema"]
c = Container(given["home"])
kill = lambda: os.kill(os.getpid(), signal.SIGKILL)
if given["window"] == "inside the copy":
    replace = os.replace
    os.replace = lambda src, dst: kill() if "deleted" in str(dst) else replace(src, dst)
else:
    put = c.backend.put_deleted
    c.backend.put_deleted = lambda record: (put(record), kill())
c.uploads.tombstone(c.require_token(), given["item"], unpromoted_only=True)
"""


@pytest.mark.parametrize("window", ["inside the copy", "after the record, before COMMIT"])
def test_a_removal_killed_before_its_commit_leaves_the_item_live_and_no_record(
        c, door, sign, places, monkeypatch, window):
    kept = _kept(c, door, sign, places)
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    given = {"home": str(c.home), "schema": binding.SCHEMA, "item": kept, "window": window}
    done = subprocess.run([sys.executable, "-c", _KILLED], input=json.dumps(given).encode(),
                          check=False, timeout=120)
    assert done.returncode == -signal.SIGKILL
    assert c.store.get(kept) is not None and c.backend.get_deleted(SHA) is None
    assert [e for e in c.backend.audit_iter() if e["subject"] in (kept, SHA)
            and e["event"] in ("item.tombstone", "blob.delete")] == []
    # an unrecorded copy is never read; the pass's stray listing is a later piece's
    assert c.blobs._deleted_has(SHA) is (window != "inside the copy")
    assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 200
    assert c.backend.get_deleted(SHA)["item"] == kept and len(_events(c, "blob.delete")) == 1
