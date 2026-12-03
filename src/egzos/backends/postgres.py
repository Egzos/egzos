# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""postgres backend — a container's own database (storage.md §1's reading of [0.3 · 5], §3.6,
§3.7; v0.7 §AF). The sqlite backend is the reference: each method does what its sqlite twin does,
its order, ties and quirks included, so the harness under `tests/store/` runs both alike.

psycopg 3 is the `postgres` extra's, and only this module imports it. One synchronous connection
per instance (v0.7 §AF), in autocommit outside `atomic()`. `SCHEMA` is applied by
`apply_schema`, as the role that owns the tables, from outside the container: this class never
creates or alters a table, and the role it connects as owns none (§3.7)."""

from __future__ import annotations

import hashlib
import json
import logging
import time
from collections.abc import Callable, Iterable, Iterator, Mapping, Sequence
from contextlib import contextmanager, suppress
from typing import Any

import psycopg
from psycopg import errors, pq
from psycopg.sql import SQL, Identifier

from egzos._types import (
    AuditEntry,
    ConfirmChallenge,
    ConfirmCredential,
    DeletedRecord,
    NotIndexed,
    Registration,
    StorageAway,
    StorageBusy,
    ThrottleSurface,
    UploadRecord,
    UserGrant,
)
from egzos.backends.base import (
    DUE_ORDER,
    NEWEST_TEXTS,
    PUT_DELETED,
    PUT_DELETED_ALL,
    ChainConflict,
    PlaceSaid,
    deleted_row,
    first_copies,
    first_copy,
    item_row,
    last_of_each,
    live_node,
    naming,
    newest_each,
    newest_tombstones,
    node_row,
    place_ready,
    refuse_nul,
    run_queued,
    tombstoned,
    utc,
)
from egzos.model import ContextItem, Node, Token, now_iso
from egzos.store.deleted import kept_by_agent_id

log = logging.getLogger(__name__)


UNBOUND = "the container stops (unbound): the database holds a chain made since it was opened"


class DatabaseStopped(RuntimeError):
    """A later connection failed the binding's checks (storage.md §3.7): nothing more is read or
    written for the life of the process. Never `StorageBusy`: the door answers `internal`."""


class DatabaseAway(psycopg.OperationalError, StorageAway):
    """What a read outside any block raises where it found no connection to run on: the driver's
    class, as before, so what catches a failed read still does, and `StorageAway`, which the door
    can name without the driver. Its text is fixed: it never names the database."""


AWAY = "the connection to the database has ended"


#: How long a writer waits for the container's write lock before it raises `StorageBusy`
#: (storage.md §3.6): sqlite's busy timeout.
LOCK_TIMEOUT = "10s"

#: A later connection is opened within this many seconds, and after a failed attempt none is
#: made for `RETRY_PAUSE` seconds (storage.md §3.6): a request finding the pause fails at once.
CONNECT_TIMEOUT = 5
RETRY_PAUSE = 5.0

#: storage.md §3.7. Documents are the JSON text the backend wrote, never `jsonb`. `write_order`
#: is sqlite's rowid: a replaced record moves to the end of its list. Columns that are ordered,
#: ranged or matched are `COLLATE "C"`, byte-wise as sqlite's BINARY, so ILIKE folds ASCII alone.
SCHEMA = """
CREATE SCHEMA {schema};
SET LOCAL search_path TO {schema};
CREATE SEQUENCE write_order;
CREATE TABLE nodes (id text PRIMARY KEY, type text NOT NULL, name text NOT NULL, parent text,
  doc text NOT NULL, write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE INDEX nodes_parent ON nodes (parent);
CREATE TABLE items (
  id text COLLATE "C" PRIMARY KEY, kind text NOT NULL, scope text NOT NULL, key text,
  status text NOT NULL, tombstoned boolean NOT NULL, created_at text COLLATE "C" NOT NULL,
  doc text COLLATE "C" NOT NULL, write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE INDEX items_scope ON items (scope);
CREATE INDEX items_kind_key ON items (kind, key);
-- seq is the head's plus one, under the write lock, never a sequence's (events.md §2); one
-- successor per entry (storage.md §3.6).
CREATE TABLE audit (seq bigint PRIMARY KEY, ts text NOT NULL, hash text NOT NULL UNIQUE,
  prev_hash text NOT NULL UNIQUE, doc text NOT NULL);
-- Append-only twice (events.md §4 item 1): this trigger, which refuses every role, and the
-- grants below, since the tables' owner can set a trigger aside.
CREATE FUNCTION audit_refuse() RETURNS trigger LANGUAGE plpgsql
  AS $$BEGIN RAISE EXCEPTION 'audit is append-only'; END$$;
CREATE TRIGGER audit_append_only BEFORE UPDATE OR DELETE OR TRUNCATE ON audit
  FOR EACH STATEMENT EXECUTE FUNCTION audit_refuse();
CREATE TABLE tokens (id text PRIMARY KEY, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE TABLE proposals (id text PRIMARY KEY, status text NOT NULL, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE TABLE throttle (surface text NOT NULL, bucket_key text COLLATE "C" NOT NULL,
  window_key text COLLATE "C" NOT NULL, count integer NOT NULL,
  PRIMARY KEY (surface, bucket_key, window_key));
CREATE TABLE user_grants (sub text PRIMARY KEY, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE TABLE agent_registrations (client_id text NOT NULL, sub text NOT NULL, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'), PRIMARY KEY (client_id, sub));
CREATE TABLE config (key text PRIMARY KEY, value text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE TABLE challenges (id text PRIMARY KEY, spent boolean NOT NULL DEFAULT false,
  expires_at text COLLATE "C" NOT NULL, doc text NOT NULL);
CREATE INDEX challenges_expiry ON challenges (expires_at);
CREATE TABLE credentials (id text PRIMARY KEY, person text NOT NULL, doc text NOT NULL,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE INDEX credentials_person ON credentials (person);
CREATE TABLE uploads (id text PRIMARY KEY, principal text NOT NULL, doc text NOT NULL,
  bytes_spent boolean NOT NULL DEFAULT false, item_spent boolean NOT NULL DEFAULT false,
  write_order bigint NOT NULL DEFAULT nextval('write_order'));
CREATE INDEX uploads_principal ON uploads (principal);
CREATE TABLE spent_grants (sig_hash text PRIMARY KEY, expires_at text COLLATE "C" NOT NULL);
-- The container's role holds only what the methods need, and no other role holds anything here:
-- a new schema grants nothing to PUBLIC, but a new function is PUBLIC's to execute.
REVOKE ALL ON FUNCTION audit_refuse() FROM PUBLIC;
GRANT USAGE ON SCHEMA {schema} TO {role};
GRANT USAGE ON SEQUENCE write_order TO {role};
GRANT SELECT, INSERT ON audit TO {role};
GRANT SELECT, INSERT, UPDATE ON nodes, items, tokens, proposals, user_grants,
  agent_registrations, config, credentials, uploads TO {role};
GRANT SELECT, INSERT, UPDATE, DELETE ON throttle, challenges TO {role};
GRANT SELECT, INSERT, DELETE ON spent_grants TO {role};
"""

#: The place for deleted bytes (storage.md §4, v0.7 §AN): the function its expression indexes
#: read an item's, an upload's or an entry's document through. It never raises: `\u0000`, which
#: `json` cannot return as text, reads as `\u0001` (as does an escaped backslash before `u0000`); a
#: document the server cannot parse (`NaN`, a lone surrogate), or a value over 256 characters, more
#: than an index entry holds, reads as `?`. Every lookup re-reads the documents it finds. `chr(92)`
#: is a backslash in any session's `standard_conforming_strings`.
DOC_PATH_BODY = ("DECLARE v text; BEGIN"
                 " v := replace(doc, chr(92) || 'u0000', chr(92) || 'u0001')::json #>> path;"
                 " RETURN CASE WHEN v IS NULL OR length(v) <= 256 THEN v ELSE '?' END;"
                 " EXCEPTION WHEN others THEN RETURN '?'; END")
_DOC_PATH = ("CREATE FUNCTION {schema}.doc_path(doc text, path text[]) RETURNS text "
             "LANGUAGE plpgsql IMMUTABLE STRICT SET search_path = pg_catalog AS $$"
             + DOC_PATH_BODY + "$$;\n")
#: The role that writes needs EXECUTE for these indexes to be kept, so it is granted before any
#: exists. The records are kept: the role is given no DELETE.
_PLACE_GRANTS = """REVOKE ALL ON FUNCTION {schema}.doc_path(text, text[]) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION {schema}.doc_path(text, text[]) TO {role};
GRANT SELECT, INSERT, UPDATE ON deleted_blobs TO {role};
"""
_TABLE = """CREATE TABLE IF NOT EXISTS deleted_blobs (sha256 text COLLATE "C" PRIMARY KEY,
  purge_after text COLLATE "C" NOT NULL, settled boolean NOT NULL, purged boolean NOT NULL,
  doc text NOT NULL);\n"""
#: How every text key of the place's indexes is ordered: byte-wise, as every column above that is
#: ordered, ranged or matched, so that no index depends on a collation library's version. The
#: lookups compare in it too, so the planner can use the index; equality is the same in either.
#: `items_sha256` needs no clause: `items.doc` is byte-wise already.
BYTEWISE = 'COLLATE "C"'
#: The record per address, found by its time once settled and unpurged, and while unsettled; then
#: items by address, an upload by its item and an item's entries, smallest table first.
_PLACE_TABLE = [("deleted_blobs", _TABLE)] + [(n, f"CREATE INDEX IF NOT EXISTS {n} ON {on};\n")
                                              for n, on in [
    ("deleted_blobs_due", f"deleted_blobs ({DUE_ORDER}) WHERE settled AND NOT purged"),
    ("deleted_blobs_unsettled", "deleted_blobs (sha256) WHERE NOT settled")]]
_PLACE_INDEXES = [(n, f"CREATE INDEX IF NOT EXISTS {n} ON {on};\n") for n, on in [
    ("uploads_item", "uploads ({schema}.doc_path(doc, '{{item}}') " + BYTEWISE + ")"),
    ("items_sha256", "items ({schema}.doc_path(doc, '{{content,sha256}}'))"),
    ("audit_subject", "audit ({schema}.doc_path(doc, '{{subject}}') " + BYTEWISE + ", seq)")]]
#: An upload record that holds a transfer's mark (storage.md §3.4): its key, which no string
#: value's text can contain, a JSON writer escaping every quote inside one. `list_uploads` filters
#: on it and the index the read limits use holds only the records it matches, one text for both,
#: so the planner can use the index. Not the place's: `deleted_ready` neither needs nor reads it.
MARKED = """strpos(doc, '"receiving":') > 0"""
_MARKED_INDEXES = [("uploads_marked",
                    f"CREATE INDEX IF NOT EXISTS uploads_marked ON uploads (write_order) "
                    f"WHERE {MARKED};\n")]
#: The index as the server reads it back, `{s}` the schema as the server quotes it.
_MARKED_DEFS = {"uploads_marked": "CREATE INDEX uploads_marked ON {s}.uploads USING btree"
                                  " (write_order) WHERE (strpos(doc, '\"receiving\":'::text) > 0)"}
SCHEMA += (_DOC_PATH + "".join(s for _, s in _PLACE_TABLE) + _PLACE_GRANTS
           + "".join(s for _, s in _PLACE_INDEXES + _MARKED_INDEXES))
#: What `deleted_ready` reads back under its pinned `search_path`, `{s}` the schema as quoted.
_PLACE_DEFS = {n: (f"CREATE {'UNIQUE ' * (n == 'deleted_blobs_pkey')}INDEX {n} ON {{s}}.{on}",
                   n == "deleted_blobs_pkey") for n, on in [
    ("deleted_blobs_pkey", "deleted_blobs USING btree (sha256)"),
    ("deleted_blobs_due",
     f"deleted_blobs USING btree ({DUE_ORDER}) WHERE (settled AND (NOT purged))"),
    ("deleted_blobs_unsettled", "deleted_blobs USING btree (sha256) WHERE (NOT settled)"),
    ("uploads_item",
     "uploads USING btree ({s}.doc_path(doc, '{{item}}'::text[]) " + BYTEWISE + ")"),
    ("items_sha256", "items USING btree ({s}.doc_path(doc, '{{content,sha256}}'::text[]))"),
    ("audit_subject",
     "audit USING btree ({s}.doc_path(doc, '{{subject}}'::text[]) " + BYTEWISE + ", seq)")]}
_PLACE_COLUMNS = [("sha256", "text", True, "C"), ("purge_after", "text", True, "C"),
                  ("settled", "boolean", True, None), ("purged", "boolean", True, None),
                  ("doc", "text", True, "default")]
#: The indexed lookups (storage.md §2, §3.4) by the indexes' own expression, each found re-read.
#: Each names its table and `doc_path` in the container's own schema (`{s}`, as quoted).
ITEMS_NAMING = ("SELECT doc FROM {s}.items WHERE {s}.doc_path(doc, '{{content,sha256}}')"
                " IN (%s, '?')")
ITEMS_NAMING_ANY = ("SELECT doc FROM {s}.items WHERE {s}.doc_path(doc, '{{content,sha256}}')"
                    " = ANY(%s)")
UPLOAD_OF = ("SELECT doc FROM {s}.uploads WHERE {s}.doc_path(doc, '{{item}}') " + BYTEWISE
             + " IN (%s, '?')")
#: The records by their partial indexes (storage.md §3.8), each predicate the index's own, and a
#: copy's first entry by `audit_subject`: the exact key alone, so the earliest is the index's first
#: and an entry the index reads as `?` is not found.
DELETED_DUE = ("SELECT doc FROM {s}.deleted_blobs WHERE settled AND NOT purged"
               " AND purge_after <= %s ORDER BY " + DUE_ORDER)
DELETED_UNSETTLED = "SELECT doc FROM {s}.deleted_blobs WHERE NOT settled ORDER BY sha256"
COPY_ENTRY = ("SELECT seq, doc FROM {s}.audit WHERE {s}.doc_path(doc, '{{subject}}') " + BYTEWISE
              + " = %s ORDER BY seq LIMIT 1")
#: The same for several subjects in one statement: for each lookup key, its first entry by
#: `audit_subject`, one index read per key.
COPY_ENTRIES = ("SELECT k.key, a.seq, a.doc FROM unnest(%s::text[]) AS k(key) CROSS JOIN LATERAL"
                " (SELECT seq, doc FROM {s}.audit WHERE {s}.doc_path(doc, '{{subject}}') "
                + BYTEWISE + " = k.key ORDER BY seq LIMIT 1) AS a")
#: The first run's two reads (storage.md §3.8, v0.7 §AW): the removed files after an id, by the
#: items' key, each row's id and document as stored, and for each lookup key its newest
#: `item.tombstone`, walked back by `audit_subject`, one index read per key.
REMOVED_FILES = ("SELECT id, doc FROM {s}.items WHERE kind = 'artifact' AND tombstoned AND id > %s"
                 " ORDER BY id LIMIT %s")
TOMBSTONE_ENTRIES = ("SELECT k.key, a.seq, a.doc FROM unnest(%s::text[]) AS k(key) CROSS JOIN"
                     " LATERAL (SELECT seq, doc FROM {s}.audit WHERE {s}.doc_path(doc,"
                     " '{{subject}}') " + BYTEWISE + " = k.key AND {s}.doc_path(doc, '{{event}}')"
                     " = 'item.tombstone' ORDER BY seq DESC LIMIT 1) AS a")
#: `audit_newest_each` (storage.md §3). One statement for every description given: for each
#: one's texts, by its place, its newest entries whose documents hold them all, the rows walked
#: from the head by the primary key. `strpos` takes its text literally, so no character of a
#: value is a pattern here; a description of fewer texts than `NEWEST_TEXTS` gives some twice.
#: `{near}` keeps the walk to the chain's newest rows.
_HOLDS = " AND ".join(["strpos(doc, {}) > 0"] * NEWEST_TEXTS)
NEWEST_EACH = (f"SELECT k.i, a.seq, a.doc FROM unnest(%s::int[]{', %s::text[]' * NEWEST_TEXTS})"
               f" AS k(i, {', '.join(f't{n}' for n in range(NEWEST_TEXTS))}) CROSS JOIN LATERAL"
               f" (SELECT seq, doc FROM audit"
               f" WHERE {_HOLDS.format(*(f'k.t{n}' for n in range(NEWEST_TEXTS)))}{{near}}"
               f" ORDER BY seq DESC LIMIT %s) AS a ORDER BY k.i, a.seq DESC")
NEWEST_NEAR = " AND seq > (SELECT coalesce(max(seq), 0) FROM audit) - %s"
#: One description's next entries, older than a seq.
NEWEST_MORE = (f"SELECT seq, doc FROM audit WHERE {_HOLDS.format(*['%s'] * NEWEST_TEXTS)}"
               f" AND seq < %s ORDER BY seq DESC LIMIT %s")
#: The vendor's own API roles: where one exists, the step takes back what a default gave it.
VENDOR_ROLES = ("anon", "authenticated", "service_role")


def lock_key(dbname: str, schema: str) -> int:
    """The container's one write lock (§3.6), keyed on its database and its schema."""
    name = f"egzos\0{dbname}\0{schema}".encode()
    return int.from_bytes(hashlib.sha256(name).digest()[:8], "big", signed=True)


class SchemaRefused(Exception):
    """The schema step found what it will not change or leave; that part was rolled back."""


def apply_schema(owner: psycopg.Connection[Any], schema: str, container_role: str) -> None:
    """Create `schema` as `owner`, the role that then owns its tables, and grant `container_role`
    only what `PostgresBackend` needs (storage.md §3.7). Run by the operator, from outside the
    container, which never holds the owner's credentials: all of it lands, or none."""
    with owner.transaction():
        owner.execute(SQL(SCHEMA).format(schema=Identifier(schema),
                                         role=Identifier(container_role)))


@contextmanager
def _locked(owner: psycopg.Connection[Any], schema: str, held: dict[str, float], part: str):
    """One part of the schema step: its own transaction, under the container's write lock, which
    the container's writers wait `LOCK_TIMEOUT` for while it is held; the time held is recorded."""
    if not owner.autocommit:
        raise ValueError("the schema step needs an autocommit connection: each part commits")
    try:
        with owner.transaction():
            owner.execute(SQL("SET LOCAL lock_timeout = {}; SET LOCAL search_path TO {}").format(
                LOCK_TIMEOUT, Identifier(schema)))
            key = lock_key(owner.info.dbname, schema)
            owner.execute("SELECT pg_advisory_xact_lock(%s)", (key,))
            start = time.monotonic()
            yield
    except errors.LockNotAvailable as e:
        raise StorageBusy("the container's write lock was not taken in time") from e
    held[part] = round((time.monotonic() - start) * 1000, 1)


def _exists(owner: psycopg.Connection[Any], name: str) -> bool:
    return owner.execute("SELECT to_regclass(%s) IS NOT NULL", (name,)).fetchone()[0]


def _doc_path(owner: psycopg.Connection[Any], schema: str) -> list[tuple[Any, ...]]:
    return owner.execute(
        "SELECT p.prosrc, p.provolatile, p.proisstrict, p.proconfig, l.lanname,"
        " pg_get_function_identity_arguments(p.oid), p.prorettype::regtype::text"
        " FROM pg_proc p JOIN pg_language l ON l.oid = p.prolang"
        " WHERE p.proname = 'doc_path'"
        " AND p.pronamespace = (SELECT oid FROM pg_namespace WHERE nspname = %s)",
        (schema,)).fetchall()


_DOC_PATH_ROW = (DOC_PATH_BODY, "i", True, ["search_path=pg_catalog"], "plpgsql",
                 "doc text, path text[]", "text")
#: Who holds what on the function and on the table, but their owner.
_PLACE_ACL = """SELECT 'function', r.rolname, g.privilege_type, g.is_grantable FROM pg_proc p,
  aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) g LEFT JOIN pg_roles r ON r.oid =
  g.grantee WHERE p.oid = to_regprocedure('doc_path(text, text[])') AND g.grantee <> p.proowner
UNION ALL SELECT 'table', r.rolname, g.privilege_type, g.is_grantable FROM pg_class c,
  aclexplode(coalesce(c.relacl, acldefault('r', c.relowner))) g LEFT JOIN pg_roles r ON r.oid =
  g.grantee WHERE c.oid = to_regclass('deleted_blobs') AND g.grantee <> c.relowner"""


def upgrade_schema(owner: psycopg.Connection[Any], schema: str, role: str, *,
                   counts_only: bool = False) -> dict[str, Any]:
    """Give a schema made before the place for deleted bytes (storage.md §4) its objects, and the
    index the read limits use (§3.4), as `owner` from outside the container; `role` is the
    container's. The function, its grants and the table land in one transaction, then each index
    in its own, each under the container's write lock. It answers each object `created` or
    `already there` and each part's milliseconds held; run again, it changes nothing. It raises
    `SchemaRefused`, that part rolled back, where `doc_path` or the read limits' index is defined
    otherwise or any role holds on the new objects but the container's EXECUTE, SELECT, INSERT and
    UPDATE. `counts_only` changes nothing and answers the server's major version and the rows in
    `items`, `uploads` and `audit`, to estimate its hold. It leaves a place index already there as
    it is: one of an older definition reads not ready, naming it (`deleted_ready`), until
    `downgrade_schema` and this step again make it anew."""
    def q(text: str, **names: str) -> Any:
        return SQL(text).format(schema=Identifier(schema), role=Identifier(role),
                                **{k: Identifier(v) for k, v in names.items()})

    if counts_only:
        with owner.transaction():
            owner.execute(q("SET LOCAL search_path TO {schema}"))
            counts = {t: owner.execute(f"SELECT count(*) FROM {t}").fetchone()[0]
                      for t in ("items", "uploads", "audit")}
        return {"server_version": owner.info.server_version // 10000, **counts}
    objects: dict[str, str] = {}
    held: dict[str, float] = {}
    with _locked(owner, schema, held, "doc_path and deleted_blobs"):
        found = _doc_path(owner, schema)
        if found and found != [_DOC_PATH_ROW]:
            raise SchemaRefused("a function doc_path is there, defined otherwise")
        if not found:
            owner.execute(q(_DOC_PATH))
        objects["doc_path"] = "already there" if found else "created"
        for name, statement in _PLACE_TABLE:
            objects[name] = "already there" if _exists(owner, name) else "created"
            owner.execute(q(statement))
        owner.execute(q(_PLACE_GRANTS))
        for (vendor,) in owner.execute("SELECT rolname FROM pg_roles WHERE rolname = ANY(%s) "
                                       "AND rolname <> %s", (list(VENDOR_ROLES), role)).fetchall():
            owner.execute(q("REVOKE ALL ON FUNCTION {schema}.doc_path(text, text[]) FROM {v}; "
                            "REVOKE ALL ON deleted_blobs FROM {v}", v=vendor))
        holders = sorted(owner.execute(_PLACE_ACL).fetchall(), key=str)
        expected = [("function", role, "EXECUTE", False),
                    *(("table", role, p, False) for p in ("INSERT", "SELECT", "UPDATE"))]
        if holders != expected:
            raise SchemaRefused("a role holds other than the container's grants on the new objects")
    for name, statement in _PLACE_INDEXES + _MARKED_INDEXES:
        with _locked(owner, schema, held, name):
            objects[name] = "already there" if _exists(owner, name) else "created"
            owner.execute(q(statement))
            if name in _MARKED_DEFS and not _index_is(owner, schema, name, _MARKED_DEFS[name]):
                raise SchemaRefused(f"a relation {name} is there, defined otherwise")
    return {"objects": objects, "held_ms": held}


def _index_is(owner: psycopg.Connection[Any], schema: str, name: str, text: str) -> bool:
    """Whether an index `name` in `schema` is valid and ready and the server prints it as `text`,
    `{s}` there the schema as the server quotes it."""
    row = owner.execute(
        "SELECT pg_get_indexdef(i.indexrelid), i.indisvalid AND i.indisready,"
        " quote_ident(n.nspname) FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace"
        " JOIN pg_index i ON i.indexrelid = c.oid WHERE n.nspname = %s AND c.relname = %s",
        (schema, name)).fetchone()
    return row is not None and row[1] and row[0] == text.format(s=row[2])


def downgrade_schema(owner: psycopg.Connection[Any], schema: str) -> dict[str, str]:
    """Take `upgrade_schema`'s objects away again, as `owner`, in one transaction under the
    container's write lock, naming each `dropped` or `not there`. It raises `SchemaRefused`, with
    nothing dropped, once `deleted_blobs` holds a record (records are never deleted) or an upload
    record may say an agent's file was kept (`kept_by_agent_id`), or cannot be read: either needs
    the place for 30 days; or where a relation of another kind holds the name of one of its
    indexes or of `deleted_blobs`. An index of the step's name is dropped whatever its
    definition, so that the step run again makes it as it now defines it."""
    dropped: dict[str, str] = {}
    names = [n for n, _ in [*_MARKED_INDEXES, *_PLACE_INDEXES, *reversed(_PLACE_TABLE)]]
    with _locked(owner, schema, {}, "downgrade"):
        kinds = dict(owner.execute(
            "SELECT c.relname::text, c.relkind::text FROM pg_class c JOIN pg_namespace n"
            " ON n.oid = c.relnamespace WHERE n.nspname = %s AND c.relname = ANY(%s)",
            (schema, names)).fetchall())
        for name, kind in kinds.items():
            if kind != ("r" if name == "deleted_blobs" else "i"):
                raise SchemaRefused(f"a relation {name} is there, of another kind")
        own = Identifier(schema)  # the schema's own tables, named in full, are the ones read
        if "deleted_blobs" in kinds and owner.execute(SQL(
                "SELECT EXISTS (SELECT 1 FROM {}.deleted_blobs)").format(own)).fetchone()[0]:
            raise SchemaRefused("deleted_blobs holds a record, which only the place can finish")
        try:  # a record that cannot be read is never taken as one not kept
            kept = any(kept_by_agent_id(json.loads(doc))
                       for (doc,) in owner.execute(SQL("SELECT doc FROM {}.uploads").format(own)))
        except (ValueError, TypeError, AttributeError):
            raise SchemaRefused("an upload record could not be read") from None
        if kept:
            raise SchemaRefused("an agent's file was kept, whose removal needs the place")
        for name in names:
            dropped[name] = "dropped" if name in kinds else "not there"
            kind = "TABLE" if name == "deleted_blobs" else "INDEX"
            owner.execute(SQL(f"DROP {kind} IF EXISTS {{}}.{{}}").format(Identifier(schema),
                                                                       Identifier(name)))
        dropped["doc_path"] = "dropped" if _doc_path(owner, schema) else "not there"
        owner.execute(SQL("DROP FUNCTION IF EXISTS {}.doc_path(text, text[])").format(
            Identifier(schema)))
    return dropped


def _upsert(table: str, keys: str, cols: str) -> str:
    """sqlite's INSERT OR REPLACE: the record is replaced, and moves last in the write order."""
    names = f"{keys},{cols}".split(",")
    sets = ", ".join(f"{c} = excluded.{c}" for c in cols.split(","))
    return (f"INSERT INTO {table} ({', '.join(names)}) VALUES ({', '.join(['%s'] * len(names))}) "
            f"ON CONFLICT ({keys}) DO UPDATE SET {sets}, write_order = DEFAULT")


_PUT = {table: _upsert(table, keys, cols) for table, keys, cols in [
    ("nodes", "id", "type,name,parent,doc"),
    ("items", "id", "kind,scope,key,status,tombstoned,created_at,doc"),
    ("tokens", "id", "doc"),
    ("proposals", "id", "status,doc"),
    ("user_grants", "sub", "doc"),
    ("agent_registrations", "client_id,sub", "doc"),
    ("config", "key", "value"),
    ("credentials", "id", "person,doc"),
]}


def _upsert_all(table: str, keys: str, cols: str, types: dict[str, str]) -> str:
    """`_upsert` for several rows in one statement, one array per column, written in their order
    (`write_order` in that order); each key at most once, as `last_of_each` leaves them."""
    names = f"{keys},{cols}".split(",")
    arrays = ", ".join(f"%s::{types.get(c, 'text')}[]" for c in names)
    sets = ", ".join(f"{c} = excluded.{c}" for c in cols.split(","))
    return (f"INSERT INTO {table} ({', '.join(names)}) SELECT {', '.join(names)} FROM unnest("
            f"{arrays}) WITH ORDINALITY AS r({', '.join(names)}, ord) ORDER BY ord "
            f"ON CONFLICT ({keys}) DO UPDATE SET {sets}, write_order = DEFAULT")


_PUT_ALL = {"nodes": _upsert_all("nodes", "id", "type,name,parent,doc", {}),
            "items": _upsert_all("items", "id", "kind,scope,key,status,tombstoned,created_at,doc",
                                 {"tombstoned": "boolean"})}
#: A run of entries after the chain's last `seq`, in their order, in one statement.
AUDIT_APPEND_ALL = ("INSERT INTO audit (seq, ts, hash, prev_hash, doc) SELECT m.top + r.ord, r.ts,"
                    " r.hash, r.prev_hash, r.doc FROM unnest(%s::text[], %s::text[], %s::text[],"
                    " %s::text[]) WITH ORDINALITY AS r(ts, hash, prev_hash, doc, ord),"
                    " (SELECT coalesce(max(seq), 0) AS top FROM audit) AS m ORDER BY r.ord"
                    " RETURNING seq, hash")
_PAGE = 1000  # chain entries `audit_iter` reads at a time


class PostgresBackend:
    def __init__(self, conninfo: str, schema: str):
        # As the sqlite backend's: one connection, used by one caller at a time. Autocommit, so a
        # read outside a block is a statement of its own; every write takes the lock (atomic()).
        # The connection string is the host's secret (§3.7): kept in memory alone, to open another
        # connection once this one has ended, and never logged, raised or shown.
        self._conninfo = conninfo
        self._schema = schema
        self._later: dict[str, Any] = {}  # the first connection is opened as before
        self.db = self._connect()
        self._later = {"connect_timeout": CONNECT_TIMEOUT}
        self._clock, self._failed_at = time.monotonic, None  # the last failed attempt's time
        self._reading = False  # inside `_read`'s one statement or savepoint, outside any block
        self._indexed: bool | None = None  # its latest `deleted_ready()` answer
        self._said = PlaceSaid()  # and what its answers have said (#475)
        quoted = Identifier(schema).as_string(self.db)  # a string, valid on any later connection
        self._reads = {name: query.format(s=quoted) for name, query in [
            ("ITEMS_NAMING", ITEMS_NAMING), ("ITEMS_NAMING_ANY", ITEMS_NAMING_ANY),
            ("UPLOAD_OF", UPLOAD_OF), ("DELETED_DUE", DELETED_DUE),
            ("DELETED_UNSETTLED", DELETED_UNSETTLED), ("COPY_ENTRY", COPY_ENTRY),
            ("COPY_ENTRIES", COPY_ENTRIES), ("REMOVED_FILES", REMOVED_FILES),
            ("TOMBSTONE_ENTRIES", TOMBSTONE_ENTRIES)]}
        key = lock_key(self.db.info.dbname, schema)
        self._begin = (f"BEGIN ISOLATION LEVEL READ COMMITTED; SET LOCAL lock_timeout = "
                       f"'{LOCK_TIMEOUT}'; SELECT pg_advisory_xact_lock({key})")
        self._depth = 0  # > 0 inside atomic(): writes wait for its one commit
        self._after: list[Callable[[], object]] = []  # what waits for that commit
        # The binding's (§3.7): the first entry's hash, the newest entry this process knows was
        # committed, `(seq, hash)`, the stops' words, and the stop a later connection met, for good.
        self._first, self.seen, self._words, self.stopped = None, None, {"unbound": UNBOUND}, None

    def __repr__(self) -> str:
        return f"<PostgresBackend schema={self._schema!r}>"  # never the connection string

    def bind(self, first: str, last: dict[str, Any], words: dict[str, str]) -> None:
        """Set by the home's binding once its checks pass, for `_vet` to check against."""
        self._first, self.seen, self._words = first, (last["seq"], last["hash"]), dict(words)

    def _advance(self, seq: int, hash: str) -> None:
        """Only on certainty (a COMMIT that went through, or a read outside any block), forward."""
        if self.seen is not None and seq > self.seen[0]:
            self.seen = (seq, hash)

    def _connect(self) -> psycopg.Connection[Any]:
        """A connection in the state every statement here expects: autocommit, the schema first on
        its search path. Nothing else is tied to a connection: the lock is per transaction."""
        db = psycopg.connect(self._conninfo, autocommit=True, **self._later)
        try:
            db.execute(SQL("SET search_path TO {}").format(Identifier(self._schema)))
        except BaseException:
            db.close()
            raise
        return db

    def _replace(self) -> bool:
        """A connection the server ended (psycopg's `broken`, never one closed on purpose) let go
        and another opened. False, the ended one kept for the next use to try again, where the
        database cannot be reached: its error, which can name the host, is not raised."""
        if self.stopped:
            raise DatabaseStopped(self._words[self.stopped])
        if self._failed_at is not None and self._clock() - self._failed_at < RETRY_PAUSE:
            return False  # no network inside the pause
        try:
            fresh = self._connect()
            try:
                case = self._vet(fresh)
            except psycopg.Error:  # its read failed: a failed reconnect, as an unreachable database
                fresh.close()
                raise
        except psycopg.Error:
            self._failed_at = self._clock()  # from the failure, however long the attempt took
            return False
        self._failed_at = None
        if case:
            fresh.close()
            self.stopped = case
            log.error("%s", self._words[case])  # the binding's words: no hash, seq or address
            raise DatabaseStopped(self._words[case])
        old, self.db = self.db, fresh
        old.close()
        return True

    def _vet(self, db: psycopg.Connection[Any]) -> str | None:
        """The open's checks, read through `db` before it is used: None, or the stop. A server in
        recovery, a standby, is a failed attempt: a failover in progress ends on its own."""
        if db.execute("SELECT pg_is_in_recovery()").fetchone() != (False,):
            raise psycopg.OperationalError("the server is in recovery")
        if self._first is None or self.seen is None:  # given nothing: an unchecked chain stops
            return "unbound" if db.execute("SELECT 1 FROM audit LIMIT 1").fetchone() else None
        at = lambda seq: db.execute(  # noqa: E731
            "SELECT hash FROM audit WHERE seq = %s", (seq,)).fetchone()
        if at(1) != (self._first,):
            return "mismatch"
        return "restored" if at(self.seen[0]) != (self.seen[1],) else None

    def _usable(self) -> bool:
        """Before anything is sent: a connection known to have ended is replaced first."""
        if self.stopped:
            raise DatabaseStopped(self._words[self.stopped])
        return not self.db.broken or self._replace()

    @contextmanager
    def atomic(self) -> Iterator[None]:
        """Every write inside lands together or not at all. The lock is taken before the block's
        first read, at READ COMMITTED, so each later statement sees every earlier commit, and a
        block opened inside this one joins it. A lock not taken within `LOCK_TIMEOUT` raises
        `StorageBusy`, and nothing was written (storage.md §3.6). So does a block in which a
        statement before its COMMIT finds the connection ended, whatever the driver's error: its
        server rolled the block back, and the next use opens another. One whose COMMIT finds the
        connection ended raises the driver's error, its outcome not known; no statement that could
        write is ever sent twice. A COMMIT the server refuses as a serialization failure or a
        deadlock, the connection still up, rolled the block back: `StorageBusy` too. Any other
        refusal of a COMMIT is the driver's error as it is."""
        if self._depth:
            self._depth += 1
            try:
                yield
            finally:
                self._depth -= 1
            return
        if not self._usable():  # nothing was sent, so nothing was written
            raise StorageBusy("the database could not be reached")
        if self.db.info.transaction_status != pq.TransactionStatus.IDLE:
            self.db.rollback()  # as sqlite's: the block holds the lock from its start
        self._depth = 1
        opened = False
        try:
            self._open_block()
            opened = True
            yield
        except BaseException as e:
            if not opened and isinstance(e, StorageBusy):
                raise  # `_open_block`'s own: it has tried the one new connection already
            if self.db.broken:  # no COMMIT was sent: the server rolled it all back
                self._replace()
                if isinstance(e, psycopg.Error):  # any of the driver's: the COMMIT was not sent
                    raise StorageBusy("the connection to the database ended") from e
            else:
                self.db.rollback()
            if isinstance(e, errors.LockNotAvailable):
                raise StorageBusy("the container's write lock was not taken in time") from e
            raise
        else:
            if self.db.broken:  # ended unseen: the COMMIT cannot be sent, nothing was written
                self._replace()
                raise StorageBusy("the connection to the database ended")
            try:
                self.db.commit()
            except BaseException as e:
                if self.db.broken:  # the COMMIT's outcome is not known: never StorageBusy
                    self._replace()
                elif isinstance(e, (errors.SerializationFailure, errors.DeadlockDetected)):
                    # The server refused the COMMIT and rolled the block back, the connection
                    # still up: nothing was written, and the same act may be sent again.
                    with suppress(psycopg.Error):  # the server ended the block: nothing to undo
                        self.db.rollback()
                    raise StorageBusy("the database did not take the commit") from e
                raise
        finally:
            self._depth = 0
            queued, self._after = self._after, []  # kept only past a COMMIT that went through
        run_queued(queued)

    def _open_block(self) -> None:
        """BEGIN, its lock bound and the lock. A connection that ended unseen (psycopg learns it
        only from the next statement) fails here first; these write nothing and the block has not
        run, so they are sent once more on a new connection."""
        try:
            self.db.execute(self._begin, prepare=False)
        except (psycopg.OperationalError, psycopg.InterfaceError) as e:
            if not self.db.broken:
                raise
            if not self._replace():
                raise StorageBusy("the database could not be reached") from e
            self.db.execute(self._begin, prepare=False)

    def close(self) -> None:
        """As sqlite's: the server rolls back a block still open. Closed on purpose, the
        connection is not one the server ended, so no later use opens another (`_replace`)."""
        self.db.close()

    def after_commit(self, fn: Callable[[], object]) -> None:
        """As sqlite's: `fn` runs once the outermost block commits, with no block open, in the
        order queued; never if it rolls back or its COMMIT fails; at once outside any block."""
        if self._depth:
            self._after.append(fn)
        else:
            fn()

    def _write(self, query: str, args: Sequence[Any] = ()) -> psycopg.Cursor[Any]:
        """One write under the lock: inside a block it joins it, outside it commits alone."""
        with self.atomic():
            return self.db.execute(query, args)

    def _read(self, read: Callable[[], Any]) -> Any:
        """`read`, which writes nothing (every write takes `atomic()`), run on a connection known
        to be usable. Outside any block, one that fails because its connection ended is run once
        more on a new one, and one left with no connection to run on (no new one could be opened,
        or the new one ended too) raises `StorageAway` (#508); inside a block, or nested in a
        read, it fails as it is."""
        if self._depth or self._reading:
            return read()
        if not self._usable():
            raise DatabaseAway(AWAY)
        self._reading = True
        try:
            try:
                return read()
            except (psycopg.OperationalError, psycopg.InterfaceError) as e:
                if not self.db.broken:
                    raise
                if not self._replace():
                    raise DatabaseAway(AWAY) from e
            try:
                return read()  # once: a second failure is not retried
            except (psycopg.OperationalError, psycopg.InterfaceError) as e:
                if not self.db.broken:
                    raise
                raise DatabaseAway(AWAY) from e  # the new one ended too: the next use opens another
        finally:
            self._reading = False

    def _all(self, query: str, args: Sequence[Any] = ()) -> list[Any]:
        return self._read(lambda: self.db.execute(query, args).fetchall())

    def _get(self, table: str, **keys: str) -> Any:
        where = " AND ".join(f"{k} = %s" for k in keys)
        rows = self._all(f"SELECT doc FROM {table} WHERE {where}", list(keys.values()))
        return json.loads(rows[0][0]) if rows else None

    def _list(self, table: str, _also: str = "", **match: str | None) -> list[Any]:
        """The table's documents in write order, filtered on each column given a value, and by the
        condition `_also`, if any."""
        given = {k: v for k, v in match.items() if v is not None}
        where = "".join(f" AND {k} = %s" for k in given)
        query = f"SELECT doc FROM {table} WHERE true{where}{_also} ORDER BY write_order"
        return [json.loads(r[0]) for r in self._all(query, list(given.values()))]

    # -- nodes --------------------------------------------------------------------------
    def put_node(self, node: Node) -> None:
        self._write(_PUT["nodes"], node_row(node))

    def put_nodes(self, nodes: Iterable[Node]) -> None:
        self._put_all("nodes", [node_row(n) for n in nodes])

    def _put_all(self, table: str, rows: list[tuple[Any, ...]]) -> None:
        """The rows, one array per column, in one statement under the lock; none, no statement."""
        if rows:
            self._write(_PUT_ALL[table], [list(c) for c in zip(*last_of_each(rows), strict=True)])

    def get_node(self, node_id: str) -> Node | None:
        refuse_nul(node_id)
        doc = self._get("nodes", id=node_id)
        return live_node(doc) if doc is not None else None

    def list_nodes(self, parent: str | None = None, type: str | None = None) -> list[Node]:
        refuse_nul(parent, type)
        found = (live_node(d) for d in self._list("nodes", parent=parent, type=type))
        return [n for n in found if n is not None]

    def find_root(self, type: str) -> Node | None:
        refuse_nul(type)
        rows = self._all("SELECT doc FROM nodes WHERE type = %s AND parent IS NULL "
                         "ORDER BY write_order", (type,))  # sqlite's first, by rowid
        return next((n for r in rows if (n := live_node(json.loads(r[0]))) is not None), None)

    # -- items --------------------------------------------------------------------------
    def put(self, item: ContextItem) -> None:
        self._write(_PUT["items"], item_row(item))

    def put_items(self, items: Iterable[ContextItem]) -> None:
        self._put_all("items", [item_row(i) for i in items])

    def get(self, item_id: str) -> ContextItem | None:
        refuse_nul(item_id)
        rows = self._all("SELECT doc FROM items WHERE id = %s AND NOT tombstoned", (item_id,))
        return ContextItem.from_dict(json.loads(rows[0][0])) if rows else None

    def query(
        self,
        scopes: Iterable[str],
        *,
        kinds: Iterable[str] | None = None,
        key: str | None = None,
        statuses: Iterable[str] | None = None,
        text: str | None = None,
        include_tombstoned: bool = False,
    ) -> list[ContextItem]:
        scopes = list(scopes)
        refuse_nul(scopes, key)
        if not scopes:
            return []
        sql, args = "SELECT doc FROM items WHERE scope = ANY(%s)", [scopes]
        if not include_tombstoned:
            sql += " AND NOT tombstoned"
        if kinds:
            kinds = list(kinds)
            refuse_nul(kinds)
            sql += " AND kind = ANY(%s)"
            args.append(kinds)
        if key is not None:
            sql += " AND key = %s"
            args.append(key)
        if statuses:
            statuses = list(statuses)
            refuse_nul(statuses)
            sql += " AND status = ANY(%s)"
            args.append(statuses)
        if text:
            # sqlite's `doc LIKE` over the stored JSON: ASCII letters fold (COLLATE "C"), `%` and
            # `_` are wildcards, `\` is literal (ESCAPE ''), and the pattern ends at a NUL.
            sql += " AND doc ILIKE %s ESCAPE ''"
            args.append(f"%{text}%".split("\0", 1)[0])
        sql += " ORDER BY created_at DESC, id DESC"  # same-second items by id (storage.md §2)
        return [ContextItem.from_dict(json.loads(r[0])) for r in self._all(sql, args)]

    def tombstone(self, item_id: str) -> bool:
        refuse_nul(item_id)
        item = self.get(item_id)
        if not item:
            return False
        self.put(tombstoned(item, now_iso()))
        return True

    def items_naming(self, sha256: str) -> list[ContextItem]:
        refuse_nul(sha256)
        rows = self._indexed_read(self._reads["ITEMS_NAMING"], sha256)
        return [ContextItem.from_dict(d) for d in naming(rows, ("content", "sha256"), sha256)]

    def items_naming_any(self, sha256s: Iterable[str]) -> list[ContextItem]:
        shas = frozenset(sha256s)
        refuse_nul(*shas)
        self._place()
        keys = [s.replace("\\u0000", "\\u0001") for s in sorted(shas)] + ["?"]
        rows = self._in_savepoint(self._reads["ITEMS_NAMING_ANY"], (keys,))
        return [ContextItem.from_dict(d) for d in naming(rows, ("content", "sha256"), shas)]

    def _place(self) -> None:
        if self._indexed is None:
            self.deleted_ready()
            if self._indexed is None:  # not read: no caller falls back to a scan on a guess
                if self.db.broken and not self._depth and not self.stopped:
                    raise DatabaseAway(AWAY)  # as any read outside a block with no connection
                raise psycopg.OperationalError("the database could not be read")
        if not self._indexed:
            raise NotIndexed("the place for deleted bytes' indexes are not there")

    def _indexed_read(self, query: str, value: str) -> list[Any]:
        self._place()
        # `doc_path` reads an escaped U+0000 as U+0001, so a value spelling one is looked up so.
        # In a savepoint of its own: a lookup the server refuses raises, and a block it ran in
        # goes on, as sqlite's does after a failed read (a removal's bytes are then kept, §4).
        return self._in_savepoint(query, (value.replace("\\u0000", "\\u0001"),))

    def _in_savepoint(self, query: str, args: Sequence[Any]) -> list[Any]:
        def read() -> list[Any]:
            with self.db.transaction():
                return self._all(query, args)  # nested in this read: run as it is
        return self._read(read)

    def get_deleted(self, sha256: str) -> DeletedRecord | None:
        refuse_nul(sha256)
        self._place()
        return self._get("deleted_blobs", sha256=sha256)

    def put_deleted(self, record: DeletedRecord) -> None:
        values = deleted_row(record)
        self._place()
        self._write(PUT_DELETED, values)

    def put_deleted_all(self, records: Iterable[DeletedRecord]) -> None:
        rows = last_of_each(deleted_row(r) for r in records)
        if rows:
            self._place()
            self._write(PUT_DELETED_ALL, [list(c) for c in zip(*rows, strict=True)])

    def deleted_due(self, now: str) -> list[str]:
        utc(now)
        self._place()
        return [doc for (doc,) in self._all(self._reads["DELETED_DUE"], (now,))]  # as stored: §3.8

    def deleted_unsettled(self) -> list[str]:
        self._place()
        return [doc for (doc,) in self._all(self._reads["DELETED_UNSETTLED"])]

    def copy_entry(self, item_id: str, *, made: bool = False) -> AuditEntry | None:
        refuse_nul(item_id)
        return first_copy(self._indexed_read(self._reads["COPY_ENTRY"], item_id), item_id,
                          made=made)

    def copy_entries(self, item_ids: Iterable[str], *, made: bool = False
                     ) -> dict[str, AuditEntry]:
        # Each looked up as `_indexed_read` looks one up; two ids may share a key.
        keys = {i: i.replace("\\u0000", "\\u0001") for i in item_ids}
        refuse_nul(*keys)
        self._place()
        found = self._in_savepoint(self._reads["COPY_ENTRIES"], (sorted(set(keys.values())),)) \
            if keys else []
        return first_copies({k: (seq, doc) for k, seq, doc in found}, keys, made=made)

    def removed_files(self, after: str, limit: int) -> list[tuple[str, str]]:
        refuse_nul(after)
        self._place()
        rows = self._in_savepoint(self._reads["REMOVED_FILES"], (after, limit)) if limit > 0 \
            else []
        return [(item_id, doc) for item_id, doc in rows]  # as stored: §3.8

    def tombstone_entries(self, item_ids: Iterable[str]) -> dict[str, AuditEntry]:
        # Each looked up as `copy_entries` looks one up; two ids may share a key.
        keys = {i: i.replace("\\u0000", "\\u0001") for i in item_ids}
        refuse_nul(*keys)
        self._place()
        found = self._in_savepoint(self._reads["TOMBSTONE_ENTRIES"],
                                   (sorted(set(keys.values())),)) if keys else []
        return newest_tombstones({k: (seq, doc) for k, seq, doc in found}, keys)

    # -- DeletedState (storage.md §3.8) ------------------------------------------------------
    def deleted_ready(self, role: str | None = None) -> bool:
        """Every object the place needs, as the step defines it (storage.md §3.8), read in a
        transaction or savepoint rolled back either way, so that its pinned `search_path` ends."""
        if self.stopped:
            return False
        def read() -> str | None:
            with self.db.transaction(force_rollback=True):
                self.db.execute("SET LOCAL search_path = pg_catalog, pg_temp")
                return self._place_missing(role)
        unread = False
        try:
            missing = self._read(read)
        except psycopg.Error:
            missing, unread = "the database could not be read", True
        if role is None:
            self._indexed = self._said.answer(missing, unread=unread)
            if self.db.broken:  # an answer from a connection that ended is read again next time
                self._indexed = None
            return missing is None
        return place_ready(missing)

    def _place_missing(self, role: str | None) -> str | None:
        one = lambda q, *a: self.db.execute(q, a).fetchone()  # noqa: E731
        ns, quoted = one("SELECT oid, quote_ident(nspname) FROM pg_namespace WHERE nspname = %s",
                         self._schema) or (None, "")
        if _doc_path(self.db, self._schema) != [_DOC_PATH_ROW] or one(
                "SELECT prosecdef FROM pg_proc WHERE pronamespace = %s AND proname = 'doc_path'",
                ns) != (False,):
            return "function doc_path"
        columns = self.db.execute(
            "SELECT a.attname::text, format_type(a.atttypid, a.atttypmod), a.attnotnull,"
            " co.collname::text FROM pg_attribute a LEFT JOIN pg_collation co"
            " ON co.oid = a.attcollation WHERE a.attnum > 0 AND NOT a.attisdropped AND a.attrelid"
            " = (SELECT oid FROM pg_class WHERE relnamespace = %s AND relname = 'deleted_blobs'"
            " AND relkind = 'r' AND NOT relrowsecurity) ORDER BY a.attnum", (ns,)).fetchall()
        if columns != _PLACE_COLUMNS:
            return "table deleted_blobs"
        found = {n: (d, ok, pk) for n, d, ok, pk in self.db.execute(
            "SELECT c.relname::text, pg_get_indexdef(i.indexrelid), i.indisvalid AND i.indisready,"
            " i.indisprimary FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid"
            " WHERE c.relnamespace = %s AND c.relname = ANY(%s)", (ns, list(_PLACE_DEFS)))}
        for name, (text, pk) in _PLACE_DEFS.items():
            if found.get(name) != (text.format(s=quoted), True, pk):
                return f"index {name}"
        owners = one("SELECT count(DISTINCT o) FROM (SELECT proowner FROM pg_proc WHERE"
                     " pronamespace = %s AND proname = 'doc_path' UNION ALL SELECT relowner FROM"
                     " pg_class WHERE relnamespace = %s AND relname IN ('items', 'uploads',"
                     " 'audit', 'deleted_blobs')) AS t(o)", ns, ns)
        if owners != (1,):
            return "owner"
        granted = one(
            "SELECT has_schema_privilege(r, %s::oid, 'USAGE') AND has_function_privilege(r, p.oid,"
            " 'EXECUTE') AND (SELECT count(*) = 5 AND bool_and(has_table_privilege(r, c.oid, v))"
            " FROM pg_class c JOIN (VALUES ('items', 'SELECT'), ('uploads', 'SELECT'),"
            " ('deleted_blobs', 'SELECT'), ('deleted_blobs', 'INSERT'), ('deleted_blobs',"
            " 'UPDATE')) AS g(t, v) ON c.relname = g.t AND c.relnamespace = %s)"
            " FROM (SELECT coalesce(%s, current_user)::name) AS w(r), pg_proc p"
            " WHERE p.pronamespace = %s AND p.proname = 'doc_path'", ns, ns, role, ns)
        return None if granted == (True,) else "grants"

    # -- audit --------------------------------------------------------------------------
    def audit_append(self, entry: dict[str, Any]) -> dict[str, Any]:
        # A second successor of one entry is not inserted, so no error spoils a block it runs in:
        # the block goes on, as sqlite's does after a failed statement, and the ledger re-chains.
        refuse_nul(entry["ts"], entry["hash"], entry["prev_hash"])
        with self.atomic():
            row = self.db.execute(
                "INSERT INTO audit (seq, ts, hash, prev_hash, doc) "
                "SELECT coalesce(max(seq), 0) + 1, %s, %s, %s, %s FROM audit "
                "ON CONFLICT DO NOTHING RETURNING seq",
                (entry["ts"], entry["hash"], entry["prev_hash"], json.dumps(entry)),
            ).fetchone()
            if row is None:
                raise ChainConflict("an entry already follows that prev_hash, or is this one")
            seq = row[0]
            self.after_commit(lambda: self._advance(seq, entry["hash"]))  # past its COMMIT alone
        return {**entry, "seq": row[0]}

    def audit_append_all(self, entries: list[AuditEntry]) -> list[AuditEntry]:
        # In a savepoint: an entry refused takes the run's others back with it, and a block it
        # runs in goes on. `seen` moves to the run's last entry once its COMMIT went through.
        for entry in entries:
            refuse_nul(entry["ts"], entry["hash"], entry["prev_hash"])
        if not entries:
            return []
        columns = [[e[k] for e in entries] for k in ("ts", "hash", "prev_hash")]
        try:
            with self.atomic():
                with self.db.transaction():
                    rows = self.db.execute(AUDIT_APPEND_ALL, [
                        *columns, [json.dumps(e) for e in entries]]).fetchall()
                seqs = {hash: seq for seq, hash in rows}
                last = entries[-1]["hash"]
                self.after_commit(lambda: self._advance(seqs[last], last))
        except errors.UniqueViolation as e:
            raise ChainConflict("an entry already follows a prev_hash of the run, or is one of"
                                " it") from e
        return [{**e, "seq": seqs[e["hash"]]} for e in entries]

    def audit_last(self) -> dict[str, Any] | None:
        rows = self._all("SELECT seq, doc FROM audit ORDER BY seq DESC LIMIT 1")
        last = {**json.loads(rows[0][1]), "seq": rows[0][0]} if rows else None
        if last is not None and not self._depth:  # outside any block, every row read is committed
            self._advance(last["seq"], last["hash"])
        return last

    def audit_at(self, seq: int) -> dict[str, Any] | None:
        """As sqlite's: the entry's `hash` is the row's own column, the one a later connection
        is checked against (`_vet`), so the open's check and that one read the same value."""
        rows = self._all("SELECT seq, hash, doc FROM audit WHERE seq = %s", (seq,))
        return {**json.loads(rows[0][2]), "seq": rows[0][0], "hash": rows[0][1]} if rows else None

    def audit_iter(self) -> Iterator[dict[str, Any]]:
        # A page at a time, so a walk of a long chain holds one page; an entry appended during
        # the walk is read too, as a later reader of the tail would read it (events.md §2).
        page = self._all("SELECT seq, doc FROM audit ORDER BY seq LIMIT %s", (_PAGE,))
        while page:
            yield from ({**json.loads(doc), "seq": seq} for seq, doc in page)
            page = self._all("SELECT seq, doc FROM audit WHERE seq > %s ORDER BY seq LIMIT %s",
                             (page[-1][0], _PAGE))

    def audit_tail(self, n: int) -> list[dict[str, Any]]:
        rows = self._all("SELECT seq, doc FROM audit ORDER BY seq DESC LIMIT %s",
                         (n if n >= 0 else None,))  # sqlite reads a negative LIMIT as none
        return [{**json.loads(doc), "seq": seq} for seq, doc in reversed(rows)]

    def audit_newest_each(
        self, wanted: Iterable[Mapping[str, Any]]
    ) -> list[dict[str, Any] | None]:
        def first(texts: dict[int, list[str]], n: int,
                  window: int | None) -> dict[int, list[dict[str, Any]]]:
            padded = [(held * NEWEST_TEXTS)[:NEWEST_TEXTS] for held in texts.values()]
            columns = [[held[at] for held in padded] for at in range(NEWEST_TEXTS)]
            near = (NEWEST_NEAR, [window]) if window is not None else ("", [])
            found: dict[int, list[dict[str, Any]]] = {}
            for i, seq, doc in self._all(NEWEST_EACH.format(near=near[0]),
                                         ([*texts], *columns, *near[1], n)):
                found.setdefault(i, []).append({**json.loads(doc), "seq": seq})
            return found

        def more(texts: list[str], before: int, n: int) -> list[dict[str, Any]]:
            rows = self._all(NEWEST_MORE, (*(texts * NEWEST_TEXTS)[:NEWEST_TEXTS], before, n))
            return [{**json.loads(doc), "seq": seq} for seq, doc in rows]

        return newest_each(wanted, first, more, self.audit_iter)

    # -- tokens -------------------------------------------------------------------------
    def put_token(self, token: Token) -> None:
        refuse_nul(token.id)
        self._write(_PUT["tokens"], (token.id, json.dumps(token.to_dict(with_secret_hash=True))))

    def get_token(self, token_id: str) -> Token | None:
        refuse_nul(token_id)
        doc = self._get("tokens", id=token_id)
        return Token.from_dict(doc) if doc is not None else None

    def list_tokens(self) -> list[Token]:
        return [Token.from_dict(d) for d in self._list("tokens")]

    # -- proposals ----------------------------------------------------------------------
    def put_proposal(self, proposal: dict[str, Any]) -> None:
        refuse_nul(proposal["id"], proposal["status"])
        self._write(_PUT["proposals"],
                    (proposal["id"], proposal["status"], json.dumps(proposal)))

    def get_proposal(self, proposal_id: str) -> dict[str, Any] | None:
        refuse_nul(proposal_id)
        return self._get("proposals", id=proposal_id)

    def list_proposals(self, status: str | None = None) -> list[dict[str, Any]]:
        refuse_nul(status)
        return self._list("proposals", status=status or None)  # sqlite's `if status:`

    # -- ThrottleState (storage.md §3.1) ----------------------------------------------------
    def throttle_incr(self, surface: ThrottleSurface, bucket_key: str, window_key: str) -> int:
        """Increments and returns the new count, atomically, under the lock."""
        refuse_nul(surface, bucket_key, window_key)
        return self._write(
            "INSERT INTO throttle (surface, bucket_key, window_key, count) VALUES (%s, %s, %s, 1) "
            "ON CONFLICT (surface, bucket_key, window_key) "
            "DO UPDATE SET count = throttle.count + 1 RETURNING count",
            (surface, bucket_key, window_key),
        ).fetchone()[0]

    def throttle_count(self, surface: ThrottleSurface, bucket_key: str, window_key: str) -> int:
        refuse_nul(surface, bucket_key, window_key)
        rows = self._all(
            "SELECT count FROM throttle WHERE surface = %s AND bucket_key = %s AND window_key = %s",
            (surface, bucket_key, window_key),
        )
        return rows[0][0] if rows else 0

    def throttle_buckets(self, surface: ThrottleSurface, window_key: str) -> list[tuple[str, int]]:
        refuse_nul(surface, window_key)
        rows = self._all("SELECT bucket_key, count FROM throttle WHERE surface = %s "
                         "AND window_key = %s ORDER BY bucket_key", (surface, window_key))
        return [(k, n) for k, n in rows]

    def throttle_windows(self, surface: ThrottleSurface) -> list[str]:
        refuse_nul(surface)
        rows = self._all("SELECT DISTINCT window_key FROM throttle WHERE surface = %s "
                         "ORDER BY window_key", (surface,))
        return [r[0] for r in rows]

    def throttle_forget(self, surface: ThrottleSurface, window_key: str) -> None:
        refuse_nul(surface, window_key)
        self._write("DELETE FROM throttle WHERE surface = %s AND window_key = %s",
                    (surface, window_key))

    # -- IdentityState (storage.md §3.2) -----------------------------------------------------
    def put_user_grant(self, grant: UserGrant) -> None:
        refuse_nul(grant["sub"])
        self._write(_PUT["user_grants"], (grant["sub"], json.dumps(grant)))

    def get_user_grant(self, sub: str) -> UserGrant | None:
        refuse_nul(sub)
        return self._get("user_grants", sub=sub)

    def list_user_grants(self) -> list[UserGrant]:
        return self._list("user_grants")

    def put_agent_registration(self, registration: Registration) -> None:
        refuse_nul(registration["client_id"], registration["sub"])
        self._write(_PUT["agent_registrations"],
                    (registration["client_id"], registration["sub"], json.dumps(registration)))

    def get_agent_registration(self, client_id: str, sub: str) -> Registration | None:
        refuse_nul(client_id, sub)
        return self._get("agent_registrations", client_id=client_id, sub=sub)

    def list_agent_registrations(self, client_id: str | None = None) -> list[Registration]:
        refuse_nul(client_id)
        return self._list("agent_registrations", client_id=client_id)

    # -- ConfigState (storage.md §3.2) -------------------------------------------------------
    def get_config(self) -> dict[str, Any]:
        rows = self._all("SELECT key, value FROM config ORDER BY write_order")
        return {k: json.loads(v) for k, v in rows}

    def put_config(self, key: str, value: Any) -> None:
        refuse_nul(key)
        self._write(_PUT["config"], (key, json.dumps(value)))

    # -- ConfirmState (storage.md §3.3) ------------------------------------------------------
    def put_challenge(self, challenge: ConfirmChallenge) -> None:
        refuse_nul(challenge["id"], challenge["expires_at"])
        self._write("INSERT INTO challenges (id, expires_at, doc) VALUES (%s, %s, %s)",
                    (challenge["id"], challenge["expires_at"], json.dumps(challenge)))

    def forget_challenges(self, expired_before: str) -> None:
        refuse_nul(expired_before)
        self._write("DELETE FROM challenges WHERE expires_at < %s", (expired_before,))

    def spend_challenge(self, challenge_id: str) -> ConfirmChallenge | None:
        """Mark it spent and return it as it stood: of two concurrent spends, one sees it fresh."""
        refuse_nul(challenge_id)
        with self.atomic():
            rows = self._all("SELECT spent, doc FROM challenges WHERE id = %s", (challenge_id,))
            if not rows:
                return None
            self.db.execute("UPDATE challenges SET spent = true WHERE id = %s", (challenge_id,))
        return {**json.loads(rows[0][1]), "spent": rows[0][0]}

    def put_credential(self, credential: ConfirmCredential) -> None:
        refuse_nul(credential["id"], credential["person"])
        self._write(_PUT["credentials"],
                    (credential["id"], credential["person"], json.dumps(credential)))

    def get_credential(self, credential_id: str) -> ConfirmCredential | None:
        refuse_nul(credential_id)
        return self._get("credentials", id=credential_id)

    def list_credentials(self, person: str | None = None) -> list[ConfirmCredential]:
        refuse_nul(person)
        return self._list("credentials", person=person)

    # -- UploadState (storage.md §3.4) -------------------------------------------------------
    def put_upload(self, upload: UploadRecord) -> None:
        # Rewritten in place, as sqlite's UPDATE: its open order, principal and spends stand.
        refuse_nul(upload["id"], upload["principal"])
        self._write("INSERT INTO uploads (id, principal, doc) VALUES (%s, %s, %s) "
                    "ON CONFLICT (id) DO UPDATE SET doc = excluded.doc",
                    (upload["id"], upload["principal"], json.dumps(upload)))

    def get_upload(self, upload_id: str) -> UploadRecord | None:
        refuse_nul(upload_id)
        return self._get("uploads", id=upload_id)

    def list_uploads(self, principal: str | None = None, *, receiving: bool = False
                     ) -> list[UploadRecord]:
        refuse_nul(principal)
        return self._list("uploads", principal=principal,
                          _also=f" AND {MARKED}" if receiving else "")

    def upload_of(self, item_id: str) -> UploadRecord | None:
        refuse_nul(item_id)
        found = naming(self._indexed_read(self._reads["UPLOAD_OF"], item_id), ("item",), item_id)
        return found[0] if found else None

    def spend_upload(self, upload_id: str, step: str) -> bool:
        refuse_nul(upload_id)
        column = {"bytes": "bytes_spent", "item": "item_spent"}[step]
        cur = self._write(f"UPDATE uploads SET {column} = true WHERE id = %s AND NOT {column}",
                          (upload_id,))
        return cur.rowcount == 1

    # -- GrantState (storage.md §3.5) --------------------------------------------------------
    def spend_grant(self, sig_hash: str, expires_at: str) -> bool:
        """Record a spend, committed at once: of two concurrent spends of one grant, exactly one
        inserts. Refused inside `atomic()` or any open transaction, whose rollback would undo it."""
        refuse_nul(sig_hash, expires_at)
        if self._depth or self.db.info.transaction_status not in (  # UNKNOWN: ended, replaced
                pq.TransactionStatus.IDLE, pq.TransactionStatus.UNKNOWN):  # by the block below
            raise RuntimeError("a grant is spent outside any transaction")
        cur = self._write("INSERT INTO spent_grants (sig_hash, expires_at) VALUES (%s, %s) "
                          "ON CONFLICT DO NOTHING", (sig_hash, expires_at))
        return cur.rowcount == 1

    def forget_grants(self, expired_before: str) -> None:
        refuse_nul(expired_before)
        self._write("DELETE FROM spent_grants WHERE expires_at < %s", (expired_before,))
