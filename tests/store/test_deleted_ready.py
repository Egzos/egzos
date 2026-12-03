# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""Whether a store holds the place for deleted bytes (storage.md §3.8), read by definition, and the
indexed lookups (§2, §3.4, §3.8) reading their index, never a scan. It reaches a backend's own
connection and the owner's, so `test_backend_agnostic.py` exempts it."""

from __future__ import annotations

import json
import logging
import os

import pytest

from egzos._types import NotIndexed
from egzos.backends import sqlite
from egzos.backends.base import PlaceSaid, tombstoned
from egzos.backends.sqlite import SqliteBackend
from egzos.model import ContextItem

SHA = "a" * 64
ROWS = 5000
REST = {"item": "i1", "delete": 7, "actor": "user:alice", "principal": "interactive"}
POSTGRES = os.environ.get("EGZOS_TEST_POSTGRES")
on_postgres = pytest.mark.skipif(not POSTGRES, reason="no postgres database is named")


def _fill(backend):
    """ROWS items and their uploads, a few documents unparseable, then one item to find."""
    with backend.atomic():
        for n in range(ROWS):
            odd = {"odd": float("nan")} if n % 1000 == 0 else {}
            backend.put(ContextItem(id=f"i{n:05}", kind="artifact", scope="n",
                                    content={"sha256": f"{n:064x}", **odd}))
            backend.put_upload({"id": f"u{n:05}", "principal": "t1", "item": f"i{n:05}"})
        backend.put(ContextItem(id="j1", kind="artifact", scope="n", content={"sha256": SHA}))
        backend.put_upload({"id": "v1", "principal": "t1", "item": "j1"})
        for n in range(ROWS):  # records mostly purged, and a chain whose subjects are all apart
            backend.put_deleted({"sha256": f"{n:064x}", "settled": n % 500 != 0, **REST,
                                 "purge_after": f"2026-12-{n % 28 + 1:02}T00:00:00Z",
                                 "purged": n % 10 != 0})
            backend.audit_append({"ts": "t", "hash": f"h{n}", "prev_hash": f"p{n}",
                                  "event": "item.copy", "subject": f"i{n:05}"})


#: Each record and chain lookup (storage.md §3.8), with a value, its table and its index.
PLACE_READS = [("DELETED_DUE", "2026-12-05T00:00:00Z", "deleted_blobs", "deleted_blobs_due"),
               ("DELETED_UNSETTLED", None, "deleted_blobs", "deleted_blobs_unsettled"),
               ("COPY_ENTRY", "i00042", "audit", "audit_subject")]


#: What every sqlite store holds once opened, written out, so that a change to a statement is seen
#: here; an open makes again an index of the place's name held otherwise.
SQLITE_PLACE = {
    "deleted_blobs": "CREATE TABLE deleted_blobs (sha256 TEXT PRIMARY KEY, purge_after TEXT NOT"
                     " NULL,\n  settled INTEGER NOT NULL, purged INTEGER NOT NULL,"
                     " doc TEXT NOT NULL)",
    "deleted_blobs_due": "CREATE INDEX deleted_blobs_due ON deleted_blobs(purge_after, sha256)\n"
                         "  WHERE settled = 1 AND purged = 0",
    "deleted_blobs_unsettled": "CREATE INDEX deleted_blobs_unsettled ON deleted_blobs(sha256)"
                               " WHERE settled = 0",
    **{n: f"CREATE INDEX {n} ON {t}((CASE WHEN NOT json_valid(doc) THEN '?' WHEN length("
          f"json_extract(doc, '$.{p}')) > 256 THEN '?' ELSE json_extract(doc, '$.{p}') END){s})"
       for n, t, p, s in [("uploads_item", "uploads", "item", ""),
                          ("items_sha256", "items", "content.sha256", ""),
                          ("audit_subject", "audit", "subject", ", seq")]},
}


def test_a_sqlite_store_holds_the_place_as_written_out_and_says_so(tmp_path):
    backend = SqliteBackend(tmp_path / "container.db")
    held = dict(backend.db.execute("SELECT name, sql FROM sqlite_master"))
    assert {n: held.get(n) for n in SQLITE_PLACE} == SQLITE_PLACE
    assert backend.deleted_ready() is True
    backend.db.close()
    assert backend.deleted_ready() is False  # a store that cannot be read


def test_each_lookup_on_sqlite_reads_its_index_and_never_scans_its_table(tmp_path):
    backend = SqliteBackend(tmp_path / "container.db")
    _fill(backend)
    backend.db.execute("ANALYZE")
    plan = " | ".join(r[-1] for r in backend.db.execute(
        f"EXPLAIN QUERY PLAN {sqlite.ITEMS_NAMING_ANY}", [f'["{SHA}", "?"]']))
    assert "USING INDEX items_sha256" in plan and "SCAN items" not in plan, plan
    assert [i.id for i in backend.items_naming_any([SHA, "f" * 64])] == ["j1"]
    for query, value, table, index in [(sqlite.ITEMS_NAMING, SHA, "items", "items_sha256"),
                                       (sqlite.UPLOAD_OF, "j1", "uploads", "uploads_item")]:
        plan = " | ".join(r[-1] for r in backend.db.execute(f"EXPLAIN QUERY PLAN {query}", [value]))
        assert f"SEARCH {table} USING INDEX {index}" in plan and "SCAN" not in plan, plan
    for query, args, searched in [  # v0.7 §AW's two reads: by the key, and by audit_subject
            (sqlite.REMOVED_FILES, ["", 500], "SEARCH items USING INDEX sqlite_autoindex_items_1"),
            (sqlite.TOMBSTONE_ENTRIES, ['["j1"]'], "SEARCH audit USING INDEX audit_subject")]:
        plan = " | ".join(r[-1] for r in backend.db.execute(f"EXPLAIN QUERY PLAN {query}", args))
        assert searched in plan and "TEMP B-TREE" not in plan and "SCAN audit" not in plan, plan
    seen: list[str] = []
    backend.db.set_trace_callback(seen.append)  # and the lookups run those very statements
    assert [i.id for i in backend.items_naming(SHA)] == ["j1"]
    assert backend.upload_of("j1")["id"] == "v1"
    assert [s for s in seen if " FROM items" in s or " FROM uploads" in s] == [q.replace(
        "(?,", f"('{v}',") for q, v in [(sqlite.ITEMS_NAMING, SHA), (sqlite.UPLOAD_OF, "j1")]]
    for name, value, table, index in PLACE_READS:  # each in its index's order: nothing sorted
        args = [value] if value else []
        plan = " | ".join(r[-1] for r in backend.db.execute(
            f"EXPLAIN QUERY PLAN {getattr(sqlite, name)}", args))
        assert f"SEARCH {table} USING INDEX {index}" in plan or plan == (
            f"SCAN {table} USING INDEX {index}"), plan
        assert "TEMP B-TREE" not in plan, plan
    backend.db.execute("UPDATE items SET doc = 'not json' WHERE id = 'i00001'")  # never passed over
    with pytest.raises(ValueError):
        backend.items_naming(SHA)


def test_removed_files_hand_each_rows_document_as_stored_so_the_page_goes_on_past_one(tmp_path):
    backend = SqliteBackend(tmp_path / "container.db")
    for item_id in ("a1", "a2", "a3"):
        backend.put(tombstoned(ContextItem(
            id=item_id, kind="artifact", scope="n", content={"sha256": SHA, "size": 3},
            lifecycle={"created_at": "2026-11-30T00:00:00Z", "version": 1}),
            "2026-12-01T00:00:00Z"))
    backend.db.execute("UPDATE items SET doc = '{not json' WHERE id = 'a2'")
    page = backend.removed_files("", 2)
    assert page[1] == ("a2", "{not json")
    assert [ContextItem.from_dict(json.loads(doc)).id for item_id, doc in page
            if item_id != "a2"] == ["a1"]
    assert [item_id for item_id, _ in backend.removed_files(page[-1][0], 2)] == ["a3"]


@pytest.mark.parametrize(("name", "change"), [
    *[(f"{kind} {name}", f"DROP {kind.upper()} {name}") for kind, name in [
        ("table", "deleted_blobs"), ("index", "deleted_blobs_due"),
        ("index", "deleted_blobs_unsettled"), ("index", "uploads_item"),
        ("index", "items_sha256"), ("index", "audit_subject")]],
    ("index items_sha256", "DROP INDEX items_sha256; CREATE INDEX items_sha256 ON items("
                           "json_extract(doc, '$.content.sha256'))"),
    ("index uploads_item", "DROP INDEX uploads_item; CREATE INDEX uploads_item ON uploads(doc)"),
])
def test_sqlite_without_a_piece_as_defined_is_not_ready_and_its_lookups_read_nothing(
        tmp_path, caplog, name, change):
    backend = SqliteBackend(tmp_path / "container.db")
    assert backend.deleted_ready() is True
    backend.db.executescript(change)
    seen: list[str] = []
    backend.db.set_trace_callback(seen.append)
    assert backend.deleted_ready() is False
    assert caplog.messages == [f"the place for deleted bytes is not ready: {name}"]
    for read in _every_read(backend):
        with pytest.raises(NotIndexed):
            read()
    assert not [s for s in seen if any(f"{w} {t}" in s for w in ("FROM", "INTO")
                                       for t in ("items", "uploads", "deleted_blobs", "audit"))]
    if "CREATE" in change:  # defined otherwise: the next open makes it again as written
        assert SqliteBackend(tmp_path / "container.db").items_naming(SHA) == []


READY = "the place for deleted bytes is ready now: an approved agent's file is kept at once"
UNREAD = "the store could not be read"


@pytest.mark.parametrize(("answers", "told"), [
    (["index items_sha256", None, None, "index items_sha256", None], 2),  # once for each time away
    ([None, None], 0),  # ready from the start
    ([UNREAD, None, None], 0),  # a read that failed, then worked: no piece appeared
    (["index items_sha256", UNREAD, None], 1),
])
def test_the_ready_line_follows_a_missing_piece_once_and_nothing_else(caplog, answers, told):
    caplog.set_level(logging.WARNING, logger="egzos.backends.base")
    said = PlaceSaid()
    for missing in answers:
        assert said.answer(missing, unread=missing == UNREAD) is (missing is None)
    assert [r.getMessage() for r in caplog.records if r.getMessage() == READY] == [READY] * told


def test_sqlite_says_once_when_a_missing_piece_appears_and_never_when_ready_from_the_start(
        tmp_path, caplog):
    caplog.set_level(logging.WARNING, logger="egzos.backends.base")
    backend = SqliteBackend(tmp_path / "container.db")
    backend.db.executescript("DROP INDEX deleted_blobs_due")
    assert backend.deleted_ready() is False
    SqliteBackend(tmp_path / "container.db").db.close()  # the next open makes it again
    assert backend.deleted_ready() is True and backend.deleted_ready() is True
    assert caplog.messages == [
        "the place for deleted bytes is not ready: index deleted_blobs_due", READY]
    caplog.clear()
    ready = SqliteBackend(tmp_path / "other.db")
    assert ready.deleted_ready() is True and ready.deleted_ready() is True
    assert caplog.messages == []


def _every_read(backend):
    record = {"sha256": SHA, "purge_after": "2026-12-05T00:00:00Z", "settled": False,
              "purged": False, **REST}
    return [lambda: backend.items_naming(SHA), lambda: backend.items_naming_any([SHA]),
            lambda: backend.upload_of("j1"),
            lambda: backend.get_deleted(SHA), lambda: backend.put_deleted(record),
            lambda: backend.deleted_due("2026-12-05T00:00:00Z"), backend.deleted_unsettled,
            lambda: backend.copy_entry("j1"), lambda: backend.removed_files("", 500),
            lambda: backend.tombstone_entries(["j1"])]


# --- postgres ------------------------------------------------------------------------------------
@pytest.fixture
def backend_name() -> str:
    return "postgres"


def _owner(where, statement):
    from psycopg.sql import SQL, Identifier

    where.owner.execute(SQL(statement).format(s=Identifier(where.schema)))


@on_postgres
def test_each_lookup_on_postgres_reads_its_index_and_never_scans_its_table(where, make_backend,
                                                                          monkeypatch):
    backend = make_backend()
    _fill(backend)
    _owner(where, "ANALYZE {s}.items; ANALYZE {s}.uploads; ANALYZE {s}.deleted_blobs;"
           " ANALYZE {s}.audit")
    for query, value, index in [(backend._reads["ITEMS_NAMING"], SHA, "items_sha256"),
                                (backend._reads["UPLOAD_OF"], "j1", "uploads_item")]:
        plan = " | ".join(r[0] for r in backend.db.execute("EXPLAIN " + query, (value,)))
        assert f"Index Scan using {index}" in plan or f"Bitmap Index Scan on {index}" in plan, plan
        assert "Seq Scan" not in plan, plan
    plan = " | ".join(r[0] for r in backend.db.execute(
        "EXPLAIN " + backend._reads["ITEMS_NAMING_ANY"], ([SHA, "?"],)))
    assert "items_sha256" in plan and "Seq Scan" not in plan, plan
    for name, value, _, index in PLACE_READS:  # a copy's first entry in its index's order
        plan = " | ".join(r[0] for r in backend.db.execute(
            "EXPLAIN " + backend._reads[name], [value] if value else []))
        assert f"Index Scan using {index}" in plan or f"Bitmap Index Scan on {index}" in plan, plan
        assert "Seq Scan" not in plan and (name != "COPY_ENTRY" or "Sort" not in plan), plan
    seen, run = [], backend._all  # and the lookups run those very statements
    monkeypatch.setattr(backend, "_all", lambda q, *a: seen.append(q) or run(q, *a))
    assert [i.id for i in backend.items_naming(SHA)] == ["j1"]
    assert backend.upload_of("j1")["id"] == "v1"
    assert seen == [backend._reads["ITEMS_NAMING"], backend._reads["UPLOAD_OF"]]


@on_postgres
@pytest.mark.parametrize("path", ["public", "pg_temp, public", "egzos_no_such_schema"])
def test_each_lookup_reads_the_containers_own_schema_whatever_the_search_path_becomes(
        make_backend, path):
    backend = make_backend()
    backend.put(ContextItem(id="i1", kind="artifact", scope="n", content={"sha256": SHA}))
    backend.put_upload({"id": "u1", "principal": "t1", "item": "i1"})
    backend.db.execute(f"SET search_path TO {path}")
    assert [i.id for i in backend.items_naming(SHA)] == ["i1"]
    assert backend.upload_of("i1")["id"] == "u1"
    assert backend.copy_entry("i1") is None
    assert backend.deleted_due("2026-12-01T00:00:00Z") == backend.deleted_unsettled() == []


@on_postgres
def test_each_lookup_reads_a_schema_whose_name_needs_quoting(where):
    from psycopg.sql import SQL, Identifier

    from egzos.backends.postgres import PostgresBackend, apply_schema

    name = f"Egzos {where.schema}"
    try:
        apply_schema(where.owner, name, where.schema)
        where.opened.append(backend := PostgresBackend(where.conninfo, name))
        backend.put(ContextItem(id="i1", kind="artifact", scope="n", content={"sha256": SHA}))
        backend.put_upload({"id": "u1", "principal": "t1", "item": "i1"})
        assert [i.id for i in backend.items_naming(SHA)] == ["i1"]
        assert backend.upload_of("i1")["id"] == "u1" and backend.copy_entry("i1") is None
    finally:
        where.owner.execute(SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(Identifier(name)))


@on_postgres
def test_the_records_due_on_postgres_come_in_their_index_order_with_no_sort(where, make_backend):
    backend = make_backend()
    _fill(backend)
    _owner(where, "ANALYZE {s}.deleted_blobs")
    with backend.db.transaction(force_rollback=True):
        backend.db.execute("SET LOCAL enable_seqscan = off; SET LOCAL enable_bitmapscan = off")
        plan = " | ".join(r[0] for r in backend.db.execute(
            "EXPLAIN " + backend._reads["DELETED_DUE"], ["2026-12-05T00:00:00Z"]))
    assert "Index Scan using deleted_blobs_due" in plan and "Sort" not in plan, plan


#: Ids an ICU locale folds or reorders, each its own: case, a letter whole and composed, a sharp s,
#: a hyphen, a ligature, and `?` itself.
IDS = ["i1", "I1", "i-1", "\u00e9", "e\u0301", "\u00df", "ss", "\ufb00", "ff", "z\u00e4", "?"]


def _bytewise(owner, schema, backend):
    """Every text key of every place index is byte-wise; the two lookups it changes answer each id
    as a comparison in the database's own collation does, and each is served by its index."""
    from egzos.backends.postgres import _PLACE_DEFS, BYTEWISE

    held = dict(owner.execute(
        "SELECT c.relname::text, array_agg(co.collname::text ORDER BY k.n) FROM pg_index i"
        " JOIN pg_class c ON c.oid = i.indexrelid"
        " CROSS JOIN unnest(i.indcollation::oid[]) WITH ORDINALITY AS k(coll, n)"
        " JOIN pg_collation co ON co.oid = k.coll WHERE c.relnamespace = quote_ident(%s)"
        "::regnamespace AND c.relname = ANY(%s) GROUP BY 1", (schema, list(_PLACE_DEFS))))
    assert held == {n: ["C"] * (1 + (n == "deleted_blobs_due")) for n in _PLACE_DEFS}
    with backend.atomic():
        for n, x in enumerate(IDS):
            backend.put_upload({"id": f"u{n}", "principal": "t1", "item": x})
            backend.audit_append({"ts": "t", "hash": f"h{n}", "prev_hash": f"p{n}",
                                  "event": "item.copy", "subject": x})
        backend.put_upload({"id": "odd", "principal": "t1", "item": "j9", "n": float("nan")})
    for n, x in enumerate(IDS):
        assert backend.upload_of(x)["id"] == f"u{n}"
        assert backend.copy_entry(x)["seq"] == n + 1
        for name in ("UPLOAD_OF", "COPY_ENTRY"):
            query = backend._reads[name]
            rows = sorted(backend.db.execute(query, (x,)).fetchall())
            assert rows == sorted(backend.db.execute(query.replace(" " + BYTEWISE, ""), (x,)))
            # its own, and for an upload every record the index reads as `?`, `odd` and `u10`
            assert len(rows) == (2 + (x != "?") if name == "UPLOAD_OF" else 1), (x, rows)
    with backend.db.transaction(force_rollback=True):
        backend.db.execute("SET LOCAL enable_seqscan = off; SET LOCAL enable_bitmapscan = off")
        for name, index in [("UPLOAD_OF", "uploads_item"), ("COPY_ENTRY", "audit_subject")]:
            plan = " | ".join(r[0] for r in backend.db.execute(
                "EXPLAIN " + backend._reads[name], ["i1"]))
            assert f"Index Scan using {index}" in plan and "Sort" not in plan, plan


@on_postgres
def test_the_places_indexes_are_bytewise_and_their_lookups_answer_as_before(where, make_backend):
    _bytewise(where.owner, where.schema, make_backend())


@on_postgres
def test_the_place_is_bytewise_on_a_database_whose_default_collation_is_icu(where):
    from psycopg import connect, errors
    from psycopg.conninfo import make_conninfo
    from psycopg.sql import SQL, Identifier

    from egzos.backends.postgres import PostgresBackend, apply_schema

    if where.owner.info.server_version < 150000:
        pytest.skip("a default ICU collation needs PostgreSQL 15")
    db = Identifier(f"{where.schema}_icu")
    try:
        where.owner.execute(SQL("CREATE DATABASE {} TEMPLATE template0 LOCALE_PROVIDER icu"
                                " ICU_LOCALE 'en-US'").format(db))
    except (errors.FeatureNotSupported, errors.InsufficientPrivilege) as e:
        pytest.skip(f"this server cannot make one: {type(e).__name__}")
    opened = []
    try:
        opened.append(owner := connect(make_conninfo(POSTGRES, dbname=f"{where.schema}_icu"),
                                       autocommit=True))
        assert owner.execute("SELECT datlocprovider FROM pg_database"
                             " WHERE datname = current_database()").fetchone()[0] == "i"
        apply_schema(owner, where.schema, where.schema)
        backend = PostgresBackend(make_conninfo(where.conninfo, dbname=f"{where.schema}_icu"),
                                  where.schema)
        opened.append(backend.db)
        _bytewise(owner, where.schema, backend)
    finally:
        for connection in opened:
            connection.close()
        where.owner.execute(SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(db))


@on_postgres
def test_postgres_holds_the_place_under_any_search_path_and_for_the_role_it_is_asked_about(
        where, make_backend):
    from egzos.backends.postgres import PostgresBackend

    backend = make_backend()
    assert backend.deleted_ready() is True
    backend.db.execute("SET search_path TO public")
    assert backend.deleted_ready() is True
    as_owner = PostgresBackend(POSTGRES, where.schema)
    where.opened.append(as_owner)
    assert as_owner.deleted_ready(role=where.schema) is True
    assert as_owner.deleted_ready(role="pg_monitor") is False  # a role holding none of its grants
    assert as_owner.deleted_ready(role="egzos_no_such_role") is False
    assert as_owner.items_naming(SHA) == []  # a check about another role leaves its own lookups


@on_postgres
@pytest.mark.parametrize(("name", "change"), [
    *[(f"index {n}", f"DROP INDEX {{s}}.{n}") for n in [
        "deleted_blobs_due", "deleted_blobs_unsettled", "uploads_item", "items_sha256",
        "audit_subject"]],
    ("index deleted_blobs_pkey", "ALTER TABLE {s}.deleted_blobs DROP CONSTRAINT"
     " deleted_blobs_pkey; CREATE UNIQUE INDEX deleted_blobs_pkey ON {s}.deleted_blobs (sha256)"),
    ("index items_sha256", "DROP INDEX {s}.items_sha256; CREATE INDEX items_sha256 ON {s}.items"
     " (doc)"),
    ("index deleted_blobs_due", "DROP INDEX {s}.deleted_blobs_due; CREATE INDEX deleted_blobs_due"
     " ON {s}.deleted_blobs (purge_after) WHERE settled AND NOT purged"),  # the older definition
    *[(f"index {n}", f"DROP INDEX {{s}}.{n}; CREATE INDEX {n} ON {{s}}.{t}"  # without the clause
       f" ({{s}}.doc_path(doc, '{{{{{p}}}}}'){k})") for n, t, p, k in [
        ("uploads_item", "uploads", "item", ""), ("audit_subject", "audit", "subject", ", seq")]],
    ("function doc_path", "CREATE OR REPLACE FUNCTION {s}.doc_path(doc text, path text[]) RETURNS"
     " text LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = pg_catalog AS $$BEGIN RETURN '?';"
     " END$$"),
    ("function doc_path", "DROP FUNCTION {s}.doc_path(text, text[]) CASCADE"),
    *[("function doc_path", f"ALTER FUNCTION {{s}}.doc_path(text, text[]) {c}") for c in [
        "STABLE", "CALLED ON NULL INPUT", "RESET search_path", "SECURITY DEFINER"]],
    ("function doc_path", "CREATE FUNCTION {s}.doc_path(doc text) RETURNS text LANGUAGE sql"
     " IMMUTABLE AS $$SELECT '?'$$"),
    ("table deleted_blobs", "ALTER TABLE {s}.deleted_blobs ADD COLUMN extra text"),
    *[("table deleted_blobs", f"ALTER TABLE {{s}}.deleted_blobs ALTER COLUMN purge_after TYPE {t}")
      for t in ['text COLLATE "default"', 'varchar COLLATE "C"']],
    ("table deleted_blobs", "ALTER TABLE {s}.deleted_blobs ALTER COLUMN doc DROP NOT NULL"),
    ("table deleted_blobs", "ALTER TABLE {s}.deleted_blobs ENABLE ROW LEVEL SECURITY"),
    ("table deleted_blobs", "DROP TABLE {s}.deleted_blobs"),
    ("owner", "GRANT {s} TO current_user; GRANT CREATE ON SCHEMA {s} TO {s};"
     " ALTER TABLE {s}.uploads OWNER TO {s}"),
    ("grants", "REVOKE EXECUTE ON FUNCTION {s}.doc_path(text, text[]) FROM {s}"),
    *[("grants", f"REVOKE {p} ON {{s}}.{t} FROM {{s}}") for p, t in [
        ("UPDATE", "deleted_blobs"), ("SELECT", "deleted_blobs"), ("INSERT", "deleted_blobs"),
        ("SELECT", "items"), ("SELECT", "uploads")]],
    ("grants", "REVOKE USAGE ON SCHEMA {s} FROM {s}"),
])
def test_postgres_without_a_piece_as_defined_is_not_ready_and_its_lookups_read_nothing(
        where, make_backend, caplog, name, change):
    backend = make_backend()
    assert backend.deleted_ready() is True
    _owner(where, change)
    with pytest.raises(NotIndexed):  # a first lookup reads the place before it reads anything
        make_backend().upload_of("j1")
    assert backend.deleted_ready() is False
    assert caplog.messages == [f"the place for deleted bytes is not ready: {name}"] * 2
    for read in _every_read(backend):
        with pytest.raises(NotIndexed):
            read()


@on_postgres
def test_an_index_left_invalid_by_a_build_that_failed_is_not_ready(where, make_backend):
    """A concurrent build that gives up waiting for a writer leaves its index there, invalid, with
    the very definition the step writes."""
    from psycopg import errors

    _owner(where, "DROP INDEX {s}.items_sha256")
    writer = make_backend()
    with writer.atomic():
        writer.put(ContextItem(id="i1", kind="artifact", scope="n", content={"sha256": SHA}))
        _owner(where, "SET lock_timeout = '200ms'")
        with pytest.raises(errors.LockNotAvailable):
            _owner(where, "CREATE INDEX CONCURRENTLY items_sha256 ON {s}.items"
                          " ({s}.doc_path(doc, '{{content,sha256}}'))")
        _owner(where, "RESET lock_timeout")
    from egzos.backends.postgres import _PLACE_DEFS

    where.owner.execute("SET search_path TO pg_catalog")  # as `deleted_ready` reads it
    valid, text = where.owner.execute(
        "SELECT indisvalid, pg_get_indexdef(indexrelid) FROM pg_index"
        " WHERE indexrelid = %s::regclass", (f"{where.schema}.items_sha256",)).fetchone()
    assert (valid, text) == (False, _PLACE_DEFS["items_sha256"][0].format(s=where.schema))
    assert make_backend().deleted_ready() is False


@on_postgres
def test_postgres_says_once_when_a_missing_piece_appears(where, make_backend, caplog):
    caplog.set_level(logging.WARNING, logger="egzos.backends.base")
    backend = make_backend()
    _owner(where, "REVOKE SELECT ON {s}.items FROM {s}")
    assert backend.deleted_ready() is False
    _owner(where, "GRANT SELECT ON {s}.items TO {s}")  # the step's grant, made while it runs
    assert backend.deleted_ready() is True and backend.deleted_ready() is True
    assert caplog.messages == ["the place for deleted bytes is not ready: grants", READY]
