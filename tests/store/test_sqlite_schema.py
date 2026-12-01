# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The place for deleted bytes on sqlite (storage.md §4, v0.7 §AN): every open adds its objects to
the file, one made before them included, and an open that cannot add them still opens. It names the
file and reaches the backend's connection, so `test_backend_agnostic.py` exempts it."""

from __future__ import annotations

import json
import sqlite3
import time

from egzos.backends import sqlite as sqlite_backend
from egzos.backends.sqlite import SqliteBackend
from egzos.model import ContextItem

PLACE = ["audit_subject", "deleted_blobs", "deleted_blobs_due", "deleted_blobs_unsettled",
         "items_sha256", "uploads_item"]
SHA = sqlite_backend._AT.format("content.sha256")


def _place(db):
    return [n for (n,) in db.execute("SELECT name FROM sqlite_master WHERE name IN "
                                     f"({', '.join('?' * len(PLACE))}) ORDER BY name", PLACE)]


def _made_before(path, *items):
    """A file as an open before the place left it, holding `items`: its objects taken away again."""
    backend = SqliteBackend(path)
    for item in items:
        backend.put(item)
    db = backend.db
    db.executescript("DROP TABLE deleted_blobs; DROP INDEX uploads_item; "
                     "DROP INDEX items_sha256; DROP INDEX audit_subject;")
    return db


def test_a_new_file_holds_the_place_and_an_open_again_changes_nothing(tmp_path):
    backend = SqliteBackend(tmp_path / "egzos.db")
    assert _place(backend.db) == PLACE
    everything = "SELECT name, sql FROM sqlite_master ORDER BY name"
    schema = backend.db.execute(everything).fetchall()
    backend.db.close()
    assert SqliteBackend(tmp_path / "egzos.db").db.execute(everything).fetchall() == schema


def test_a_file_made_before_the_place_gets_it_at_open_and_its_documents_are_indexed(tmp_path):
    db = _made_before(tmp_path / "egzos.db", *(
        ContextItem(id=f"i{i}", kind="artifact", scope="n",
                    content={"sha256": "a" * 64, "odd": odd})
        for i, odd in enumerate(["a\u0000b", float("nan"), "\ud800"])),
        ContextItem(id="i3", kind="artifact", scope="n", content={"sha256": "b" * 300}))
    assert _place(db) == []
    db.close()
    backend = SqliteBackend(tmp_path / "egzos.db")
    assert _place(backend.db) == PLACE
    read = backend.db.execute(f"SELECT id, {SHA} FROM items INDEXED BY items_sha256 "
                              f"WHERE {SHA} IN (?, '?') ORDER BY id", ("a" * 64,)).fetchall()
    assert read == [("i0", "a" * 64), ("i1", "?"), ("i2", "a" * 64), ("i3", "?")]


def test_an_open_that_cannot_add_the_place_still_opens_and_serves(tmp_path, monkeypatch):
    _made_before(tmp_path / "egzos.db").close()
    holder = sqlite3.connect(str(tmp_path / "egzos.db"))
    holder.execute("BEGIN IMMEDIATE")  # another process holds the write lock throughout
    monkeypatch.setattr(sqlite_backend, "LOCK_TIMEOUT", 0.05)
    try:
        backend = SqliteBackend(tmp_path / "egzos.db")
        assert _place(backend.db) == [] and backend.get("never") is None
    finally:
        holder.rollback()
        holder.close()
    backend.put(ContextItem(id="i", kind="memory", scope="n", content={"body": "b"}))
    assert backend.get("i") is not None


def test_the_place_is_added_to_a_large_file_within_the_write_locks_bound(tmp_path):
    # 50,000 items and 200,000 entries, about a year of one busy person's use: the open holds the
    # write lock while it builds, so another process's writer must still get it within its own wait.
    db = _made_before(tmp_path / "egzos.db")
    with db:
        db.executemany(
            "INSERT INTO items VALUES (?, 'artifact', 'n', NULL, 'unverified', 0, '', ?)",
            ((f"i{i}", json.dumps({"content": {"sha256": f"{i:064x}"}, "pad": "x" * 900}))
             for i in range(50_000)))
        db.executemany("INSERT INTO audit (ts, hash, prev_hash, doc) VALUES ('', ?, ?, ?)",
                       ((f"h{i}", f"p{i}", json.dumps({"subject": f"i{i}", "pad": "x" * 400}))
                        for i in range(200_000)))
    db.close()
    start = time.monotonic()
    backend = SqliteBackend(tmp_path / "egzos.db")
    took = time.monotonic() - start
    assert _place(backend.db) == PLACE
    assert took < sqlite_backend.LOCK_TIMEOUT, f"{took:.1f} s"


def test_an_index_of_the_place_held_otherwise_is_made_again_at_the_next_open_and_no_record_lost(
        tmp_path):
    backend = SqliteBackend(tmp_path / "egzos.db")
    records = [{"sha256": c * 64, "purge_after": "2026-12-28T10:00:00Z", "settled": True,
                "purged": False, "item": "i1", "delete": 7, "actor": "user:alice",
                "principal": "interactive"} for c in "cab"]
    for record in records:
        backend.put_deleted(record)
    backend.db.executescript(  # as the older statement made it, and an index of another name
        "DROP INDEX deleted_blobs_due; CREATE INDEX deleted_blobs_due ON deleted_blobs(purge_after)"
        "\n  WHERE settled = 1 AND purged = 0; CREATE INDEX deleted_blobs_other"
        " ON deleted_blobs(purged);")
    other = backend.db.execute("SELECT sql FROM sqlite_master WHERE name = 'deleted_blobs_other'"
                               ).fetchone()
    assert backend.deleted_ready() is False
    backend.db.close()
    again = SqliteBackend(tmp_path / "egzos.db")
    assert again.deleted_ready() is True
    assert [json.loads(r) for r in again.deleted_due("2026-12-28T10:00:00Z")] == sorted(
        records, key=lambda r: r["sha256"])
    assert again.db.execute("SELECT sql FROM sqlite_master WHERE name = 'deleted_blobs_other'"
                            ).fetchone() == other


def test_a_table_holding_an_index_name_of_the_place_is_never_dropped_at_open(tmp_path):
    db = _made_before(tmp_path / "egzos.db")
    db.executescript("CREATE TABLE uploads_item (x); INSERT INTO uploads_item VALUES (1);")
    db.close()
    backend = SqliteBackend(tmp_path / "egzos.db")
    assert backend.db.execute("SELECT x FROM uploads_item").fetchall() == [(1,)]
    assert backend.deleted_ready() is False
