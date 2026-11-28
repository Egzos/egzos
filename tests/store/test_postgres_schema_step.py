# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The schema step for the place for deleted bytes (storage.md §3.7, §4, v0.7 §AN) and the index the
read limits use (§3.4): `upgrade_schema` gives a schema made before them the same objects a new one
gets, run as the owner from outside the container, and `downgrade_schema` takes them away while
nothing needs them. Each test starts from
the schema as of 72900f3 (`tests/fixtures/`). It reaches past the harness to the owner's connection,
so `test_backend_agnostic.py` exempts it. Skipped unless `EGZOS_TEST_POSTGRES` names a database."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

import pytest

from egzos._types import StorageBusy
from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import ContextItem

if not os.environ.get("EGZOS_TEST_POSTGRES"):
    pytest.skip("no postgres database is named (EGZOS_TEST_POSTGRES)", allow_module_level=True)

from psycopg.sql import SQL, Identifier  # noqa: E402  (the `postgres` extra's)

from egzos.backends import postgres  # noqa: E402
from egzos.backends.postgres import SchemaRefused, downgrade_schema, upgrade_schema  # noqa: E402

OLD = (Path(__file__).parents[1] / "fixtures" / "postgres_schema_72900f3.sql").read_text()
PLACE = ["doc_path", "deleted_blobs", "deleted_blobs_due", "deleted_blobs_unsettled",
         "uploads_item", "items_sha256", "audit_subject"]
STEP = [*PLACE, "uploads_marked"]  # the place's objects, then the read limits' index
ODD = {"nul": "a\u0000b", "nan": float("nan"), "surrogate": "\ud800"}


@pytest.fixture
def backend_name() -> str:
    return "postgres"


def _remake(where):
    """`where`'s schema made again as 72900f3 made it, its name and its role the same."""
    where.owner.execute(SQL("DROP SCHEMA {} CASCADE").format(Identifier(where.schema)))
    with where.owner.transaction():
        where.owner.execute(SQL(OLD).format(schema=Identifier(where.schema),
                                            role=Identifier(where.schema)))
    return where


@pytest.fixture
def old(where):
    return _remake(where)


def _step(where, **kw):
    return upgrade_schema(where.owner, where.schema, where.schema, **kw)


def _catalog(owner, schema):
    """Every object in `schema`, its definition and who holds what on it, sorted."""
    acl = ("(SELECT array_agg(g.grantee::regrole::text || ':' || g.privilege_type ORDER BY 1)"
           " FROM aclexplode({}) g)")
    queries = [
        "SELECT relname, relkind::text, CASE relkind WHEN 'i' THEN pg_get_indexdef(oid) END, "
        + acl.format("relacl") + " FROM pg_class WHERE relnamespace = %(n)s",
        "SELECT proname::text, pg_get_functiondef(oid), " + acl.format("proacl")
        + " FROM pg_proc WHERE pronamespace = %(n)s",
        "SELECT conname::text, pg_get_constraintdef(oid), NULL FROM pg_constraint"
        " WHERE connamespace = %(n)s",
        "SELECT tgname::text, pg_get_triggerdef(t.oid), NULL FROM pg_trigger t JOIN pg_class c"
        " ON c.oid = t.tgrelid WHERE c.relnamespace = %(n)s AND NOT t.tgisinternal",
        "SELECT table_name || '.' || column_name, concat_ws(' ', data_type, collation_name,"
        " is_nullable, column_default), NULL FROM information_schema.columns"
        " WHERE table_schema = %(s)s",
    ]
    n = owner.execute("SELECT oid FROM pg_namespace WHERE nspname = %s", (schema,)).fetchone()[0]
    return [sorted(owner.execute(q, {"n": n, "s": schema}).fetchall(), key=str) for q in queries]


def _writes(backend, tag):
    """Items, uploads, entries by the container's role: odd documents, values too long to index."""
    long = secrets.token_hex(2000)  # random, so no index entry can compress it
    for field, value in {**ODD, "long": long}.items():
        sha256 = long if field == "long" else "a" * 64
        backend.put(ContextItem(id=f"{tag}-{field}", kind="artifact", scope="n",
                                content={"sha256": sha256, "odd": value}))
    backend.put_upload(_upload(f"{tag}-u", "t1", False))
    backend.put_upload({**_upload(f"{tag}-l", "t1", False), "item": long})
    for subject in (f"{tag}-nul", long):
        Ledger(backend).append("context.fetch", actor="self", principal="interactive",
                               subject=subject, odd=ODD["nul"])


def _upload(uid, principal, promoted):
    return {"id": uid, "principal": principal, "actor": "self", "scope": "n", "name": "a.txt",
            "mime": "text/plain", "size": 3, "sha256": "0" * 64,
            "opened_at": "2026-10-23T00:00:00Z", "expires_at": "2026-10-23T01:00:00Z",
            "staged": True, "item": f"i-{uid}", "promoted": promoted, "discarded": False}


def test_a_new_schema_and_an_old_one_upgraded_hold_the_same_catalog(where):
    fresh = _catalog(where.owner, where.schema)
    assert set(STEP) <= {r[0] for r in fresh[0] + fresh[1]}
    assert _step(_remake(where))["objects"] == dict.fromkeys(STEP, "created")
    assert _catalog(where.owner, where.schema) == fresh


def test_a_container_reads_the_place_only_once_the_step_has_run_and_finds_earlier_items(
        old, make_backend):
    from egzos._types import NotIndexed

    before = make_backend()
    assert before.deleted_ready() is False
    with pytest.raises(NotIndexed):
        before.items_naming("a" * 64)
    before.put(ContextItem(id="i1", kind="artifact", scope="n", content={"sha256": "a" * 64}))
    _step(old)
    assert make_backend().deleted_ready() is True and before.deleted_ready() is True
    assert [i.id for i in before.items_naming("a" * 64)] == ["i1"]


def test_counted_then_run_twice_the_step_changes_nothing_the_second_time(old, make_backend):
    _writes(make_backend(), "w")
    old.owner.execute("SET search_path TO public")  # the step names its schema itself
    before = _catalog(old.owner, old.schema)
    assert _step(old, counts_only=True) == {
        "server_version": old.owner.info.server_version // 10000, "items": 4, "uploads": 2,
        "audit": 2}
    assert _catalog(old.owner, old.schema) == before  # counting changes nothing
    first = _step(old)
    before = _catalog(old.owner, old.schema)
    second = _step(old)
    assert second["objects"] == dict.fromkeys(STEP, "already there")
    assert list(first["held_ms"]) == list(second["held_ms"]) == [
        "doc_path and deleted_blobs", "uploads_item", "items_sha256", "audit_subject",
        "uploads_marked"]
    assert _catalog(old.owner, old.schema) == before


def test_after_the_step_the_containers_role_writes_items_uploads_and_entries(old, make_backend):
    backend = make_backend()
    _writes(backend, "before")
    _step(old)  # over documents no index entry could hold whole
    _writes(backend, "after")  # every index's upkeep runs the function as the writing role
    assert len(list(backend.audit_iter())) == 4 and backend.get_upload("after-l") is not None
    read = dict(old.owner.execute(
        "SELECT id, doc_path(doc, '{content,sha256}') FROM items WHERE id LIKE 'after-%'"
        " UNION ALL SELECT 'a missing path', doc_path('{}', '{content}')"))
    assert read == {"after-nul": "a" * 64, "after-nan": "?", "after-surrogate": "?",
                    "after-long": "?", "a missing path": None}
    subjects = old.owner.execute("SELECT doc_path(doc, '{subject}') FROM audit ORDER BY seq")
    assert [s for (s,) in subjects] == ["before-nul", "?", "after-nul", "?"]


def test_a_function_defined_otherwise_refuses_the_step_and_nothing_of_it_is_kept(old):
    other = SQL("CREATE FUNCTION {}.doc_path(doc text, path text[]) RETURNS text "
                "LANGUAGE sql IMMUTABLE AS $$SELECT '?'$$")
    old.owner.execute(other.format(Identifier(old.schema)))
    before = _catalog(old.owner, old.schema)
    with pytest.raises(SchemaRefused, match="doc_path"):
        _step(old)
    assert _catalog(old.owner, old.schema) == before


def test_any_role_given_privileges_by_default_refuses_the_step_but_a_vendor_role_is_cleared(old):
    other = f"egzos_t_{secrets.token_hex(6)}"
    made = not old.owner.execute("SELECT 1 FROM pg_roles WHERE rolname = 'anon'").fetchone()
    old.owner.execute(SQL("CREATE ROLE {} NOLOGIN" + ("; CREATE ROLE anon NOLOGIN" if made else ""))
                      .format(Identifier(other)))
    defaults = SQL("ALTER DEFAULT PRIVILEGES IN SCHEMA {} {} ALL ON {} {} {}")
    try:
        for role, kind in [(other, "TABLES"), ("anon", "TABLES"), ("anon", "FUNCTIONS")]:
            old.owner.execute(defaults.format(Identifier(old.schema), SQL("GRANT"), SQL(kind),
                                              SQL("TO"), Identifier(role)))
        with pytest.raises(SchemaRefused, match="a role holds"):
            _step(old)
        assert old.owner.execute("SELECT to_regclass('deleted_blobs')").fetchone() == (None,)
        old.owner.execute(defaults.format(Identifier(old.schema), SQL("REVOKE"), SQL("TABLES"),
                                          SQL("FROM"), Identifier(other)))
        _step(old)  # what the defaults gave `anon` is taken back, and then nothing else holds
        holders = old.owner.execute(  # neither object names `anon` among its holders
            "SELECT 'anon'::regrole::oid INTERSECT (SELECT grantee FROM pg_class, aclexplode("
            "relacl) WHERE oid = 'deleted_blobs'::regclass UNION ALL SELECT grantee FROM pg_proc,"
            " aclexplode(proacl) WHERE oid = 'doc_path(text, text[])'::regprocedure)")
        assert holders.fetchall() == []
    finally:
        if not made:  # a role this test did not make keeps all but the defaults the test set
            for kind in ("TABLES", "FUNCTIONS"):
                old.owner.execute(defaults.format(Identifier(old.schema), SQL("REVOKE"),
                                                  SQL(kind), SQL("FROM"), Identifier("anon")))
        made_roles = "{0}" + (", anon" if made else "")  # joined first, so a non-superuser may drop
        old.owner.execute(SQL(f"GRANT {made_roles} TO CURRENT_USER; DROP OWNED BY {made_roles}; "
                              f"DROP ROLE {made_roles}").format(Identifier(other)))


@pytest.mark.parametrize("undo", [False, True])
def test_the_step_and_its_undo_wait_for_the_containers_write_lock_and_give_up_changing_nothing(
        old, make_backend, monkeypatch, undo):
    backend = make_backend()
    if undo:
        _step(old)
    before = _catalog(old.owner, old.schema)
    monkeypatch.setattr(postgres, "LOCK_TIMEOUT", "50ms")
    with backend.atomic(), pytest.raises(StorageBusy):
        downgrade_schema(old.owner, old.schema) if undo else _step(old)
    assert _catalog(old.owner, old.schema) == before


def test_the_undo_takes_every_object_away_and_the_container_writes_on(old, make_backend):
    before = _catalog(old.owner, old.schema)
    _step(old)
    backend = make_backend()
    backend.put_upload(_upload("p", principal_id(None, "s"), True))  # a person's, kept
    backend.put_upload(_upload("a", principal_id("c", "s"), False))  # an agent's, waiting
    assert downgrade_schema(old.owner, old.schema) == dict.fromkeys(STEP, "dropped")
    assert _catalog(old.owner, old.schema) == before
    _writes(backend, "after")
    assert downgrade_schema(old.owner, old.schema) == dict.fromkeys(STEP, "not there")


@pytest.mark.parametrize("held", ["a record", "an agent's kept file", "one escaped", "not JSON",
                                  "[1]", '{"principal": 5, "promoted": true}'])
def test_the_undo_is_refused_once_the_place_holds_a_record_or_an_agents_file_was_kept(
        old, make_backend, held):
    _step(old)
    if held == "a record":
        old.owner.execute("INSERT INTO deleted_blobs VALUES (%s, %s, true, true, '{}')",
                          ("a" * 64, "2026-12-28T00:00:00Z"))
    elif held[0] in "n[{":  # an upload record that cannot be read as one
        old.owner.execute("INSERT INTO uploads (id, principal, doc) VALUES ('x', 't', %s)", [held])
    else:
        client_id = "c" if held == "an agent's kept file" else "c:x"
        make_backend().put_upload(_upload("a", principal_id(client_id, "s"), True))
    before = _catalog(old.owner, old.schema)
    said = {"a record": "holds a record"}.get(held, "read" if held[0] in "n[{" else "kept")
    with pytest.raises(SchemaRefused, match=said):
        downgrade_schema(old.owner, old.schema)
    assert _catalog(old.owner, old.schema) == before


def test_a_schema_stepped_before_the_read_limits_index_gains_it_alone_when_stepped_again(where):
    fresh = _catalog(where.owner, where.schema)
    _step(_remake(where))
    where.owner.execute("DROP INDEX uploads_marked")  # as a step made before the index left it
    assert _step(where)["objects"] == {**dict.fromkeys(PLACE, "already there"),
                                       "uploads_marked": "created"}
    assert _catalog(where.owner, where.schema) == fresh


@pytest.mark.parametrize("other", ["CREATE INDEX uploads_marked ON uploads (id)",
                                   "CREATE TABLE uploads_marked (id text)"])
def test_a_relation_holding_the_read_limits_index_name_otherwise_refuses_its_part(old, other):
    def relations() -> dict[str, tuple]:
        return {row[0]: row for row in _catalog(old.owner, old.schema)[0]}

    old.owner.execute(other)
    found = relations()["uploads_marked"]
    with pytest.raises(SchemaRefused, match="uploads_marked"):
        _step(old)
    after = relations()
    assert after["uploads_marked"] == found  # left as it was found; the place's parts are kept
    assert set(PLACE) - {"doc_path"} <= set(after)
    old.owner.execute(" ".join(other.replace("CREATE", "DROP").split()[:3]))
    assert _step(old)["objects"] == {**dict.fromkeys(PLACE, "already there"),
                                     "uploads_marked": "created"}


def test_the_place_reads_ready_the_same_with_or_without_the_read_limits_index(old, make_backend):
    old.owner.execute(postgres._MARKED_INDEXES[0][1])
    assert make_backend().deleted_ready() is False  # the index alone is not the place
    _step(old)
    assert make_backend().deleted_ready() is True
    old.owner.execute("DROP INDEX uploads_marked")
    assert make_backend().deleted_ready() is True


def test_the_marked_records_are_listed_by_the_read_limits_index_once_the_step_has_run(
        old, make_backend, monkeypatch):
    backend, sent = make_backend(), []
    old.owner.execute("INSERT INTO uploads (id, principal, doc) SELECT 'b' || g, 't',"
                      " '{\"id\": \"b' || g || '\"}' FROM generate_series(1, 20000) AS g")
    for uid in ("m1", "m2", "m3"):  # through the writer, so the predicate meets its own text
        backend.put_upload({**_upload(uid, "t1", False), "receiving": {"name": uid, "at": 0}})
    backend.put_upload({**_upload("u", "t1", False), "name": '"receiving": in a name'})
    old.owner.execute("ANALYZE uploads")
    every = backend._all
    monkeypatch.setattr(backend, "_all", lambda q, a=(): sent.append((q, a)) or every(q, a))

    def listed() -> tuple[list[str], str]:
        ids = [r["id"] for r in backend.list_uploads(receiving=True)]
        plan = backend.db.execute("EXPLAIN " + sent[-1][0], sent[-1][1]).fetchall()
        return ids, "\n".join(line for (line,) in plan)

    without, plan = listed()
    assert without == ["m1", "m2", "m3"] and "uploads_marked" not in plan
    _step(old)
    with_index, plan = listed()
    assert with_index == without and "uploads_marked" in plan
    old.owner.execute("DROP INDEX uploads_marked")
    again, plan = listed()
    assert again == without and "uploads_marked" not in plan


def test_a_schema_stepped_with_the_older_due_index_is_not_ready_until_undone_and_stepped_again(
        old, make_backend, caplog):
    _step(old)
    old.owner.execute("DROP INDEX deleted_blobs_due; CREATE INDEX deleted_blobs_due"
                      " ON deleted_blobs (purge_after) WHERE settled AND NOT purged")
    assert make_backend().deleted_ready() is False
    assert caplog.messages[-1].endswith(": index deleted_blobs_due")
    before = _catalog(old.owner, old.schema)
    assert _step(old)["objects"] == dict.fromkeys(STEP, "already there")
    assert _catalog(old.owner, old.schema) == before  # the step rewrites nothing that is there
    assert downgrade_schema(old.owner, old.schema) == dict.fromkeys(STEP, "dropped")
    _step(old)
    assert make_backend().deleted_ready() is True


@pytest.mark.parametrize(("name", "other"), [
    ("deleted_blobs_due", "DROP INDEX deleted_blobs_due; CREATE TABLE deleted_blobs_due (x int)"),
    ("uploads_marked", "DROP INDEX uploads_marked; CREATE TABLE uploads_marked (x int)"),
    ("deleted_blobs", "DROP TABLE deleted_blobs; CREATE VIEW deleted_blobs AS SELECT 1 AS x")])
def test_the_undo_refuses_a_relation_of_another_kind_under_one_of_its_names_dropping_nothing(
        old, name, other):
    _step(old)
    old.owner.execute(other)
    before = _catalog(old.owner, old.schema)
    with pytest.raises(SchemaRefused, match=f"a relation {name} is there, of another kind"):
        downgrade_schema(old.owner, old.schema)
    assert _catalog(old.owner, old.schema) == before


@pytest.mark.parametrize("held", ["a record", "an agent's kept file"])
def test_the_undo_reads_the_schemas_own_records_whatever_tables_the_owners_session_holds(
        old, make_backend, held):
    _step(old)
    if held == "a record":
        old.owner.execute("INSERT INTO deleted_blobs VALUES (%s, %s, true, true, '{}')",
                          ("a" * 64, "2026-12-28T00:00:00Z"))
    else:
        make_backend().put_upload(_upload("a", principal_id("c", "s"), True))
    old.owner.execute("CREATE TEMP TABLE deleted_blobs (sha256 text);"
                      " CREATE TEMP TABLE uploads (doc text)")
    try:
        before = _catalog(old.owner, old.schema)
        with pytest.raises(SchemaRefused, match="holds a record" if held == "a record" else "kept"):
            downgrade_schema(old.owner, old.schema)
        assert _catalog(old.owner, old.schema) == before
    finally:
        old.owner.execute("DROP TABLE pg_temp.deleted_blobs, pg_temp.uploads")
