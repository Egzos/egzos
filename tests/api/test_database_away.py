# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A whole request while the database cannot be reached (rest.md §3, storage.md §3.6; #508):
`503` `busy` with `Retry-After: 1` for a read, a write, a call at `/mcp` and a redemption, for a
container token, a provider's and no credential alike, with nothing written; the next request
after the database is back works with no restart. A container its binding stopped answers `500`
as before (storage.md §3.7). Each test ends the container's own session from the owner's
connection, as `tests/store/test_postgres_reconnect.py` does for the backend alone. Skipped
unless `EGZOS_TEST_POSTGRES` names a database: sqlite has no connection to lose."""

from __future__ import annotations

import time

import pytest
import test_copy_entry as at_door

from egzos import binding
from egzos.container import OWNER, Container

if not at_door.POSTGRES:
    pytest.skip("no postgres database is named (EGZOS_TEST_POSTGRES)", allow_module_level=True)

import psycopg  # noqa: E402  (the `postgres` extra's: imported only to run)
from psycopg.sql import SQL, Identifier  # noqa: E402

FOUR = {"content-type": "application/json", "cache-control": "no-store",
        "x-content-type-options": "nosniff"}
BUSY, INTERNAL = (503, b'{"error":"busy"}'), (500, b'{"error":"internal"}')
door, sign = at_door.door, at_door.sign


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.delenv(binding.DATABASE_URL, raising=False)
    with at_door._database(monkeypatch):
        box = Container(tmp_path)
        box.owner = box.init()
        yield box
        box.close()


@pytest.fixture
def owner():
    with psycopg.connect(at_door.POSTGRES, autocommit=True) as db:
        yield db


def _bearer(c) -> dict[str, str]:
    agent = c.auth.mint(principal="client", owner=OWNER, client="probe", role="admin",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    return {"Authorization": f"Bearer {agent.secret}"}


def _end(c, owner) -> None:
    """The container's session ended by the server, and gone before this returns."""
    pid = c.backend.db.info.backend_pid
    assert owner.execute("SELECT pg_terminate_backend(%s)", (pid,)).fetchone()[0]
    for _ in range(5000):
        if not owner.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s",
                             (pid,)).fetchone()[0]:
            return
    pytest.fail("the container's session was not ended")


def _stored(owner) -> tuple[int, int]:
    """How many items and chain entries the database holds, read as the owner."""
    return owner.execute(SQL("SELECT (SELECT count(*) FROM {0}.items), (SELECT count(*) FROM "
                             "{0}.audit)").format(Identifier(binding.SCHEMA))).fetchone()


def _shape(r, answer) -> None:
    assert (r.status_code, r.content) == answer
    assert {k: r.headers.get(k) for k in FOUR} == FOUR
    assert r.headers.get("retry-after") == ("1" if answer is BUSY else None)


def test_every_request_while_the_database_is_away_is_busy_and_writes_nothing(
        c, door, sign, owner, monkeypatch):
    bearer, person = _bearer(c), sign()
    assert door.post("/v1/items", headers=bearer, json={"body": "before"}).status_code == 200
    connect, attempts, stored = c.backend._connect, [], _stored(owner)

    def away():
        attempts.append(1)
        raise psycopg.OperationalError("the database does not answer")

    monkeypatch.setattr(c.backend, "_connect", away)
    _end(c, owner)
    # Each stops at the door's first read, whatever it carries: the allowed origins for the one
    # that names an origin, the throttle's for the rest.
    answers = [
        door.get("/v1/fetch", headers=bearer),  # its statement is the one that finds it ended
        door.post("/v1/items", headers=bearer, json={"body": "lost"}),  # from here, the pause
        door.get("/v1/scopes", headers=person),  # a provider's token
        door.get("/v1/fetch"),  # no credential: nothing was read to refuse it by
        door.get("/v1/fetch", headers={"Authorization": "Bearer nothing"}),
        door.post("/mcp", headers=bearer, json={}),
        door.get("/v1/blobs/nothing"),  # a redemption reads no credential at all
    ]
    for r in answers:
        _shape(r, BUSY)
    assert len(attempts) == 1  # one attempt, then none inside the pause
    monkeypatch.setattr(c.backend, "_connect", connect)
    shift = c.backend._clock() - time.monotonic() + 60  # the clock moved past the pause
    monkeypatch.setattr(c.backend, "_clock", lambda: time.monotonic() + shift)
    assert _stored(owner) == stored  # no item and no entry: none of the seven wrote
    assert door.get("/v1/fetch", headers=bearer).status_code == 200  # no restart
    assert door.post("/v1/items", headers=bearer, json={"body": "after"}).status_code == 200
    assert _stored(owner)[0] == stored[0] + 1  # `lost` was never saved; `after` once


def test_a_container_its_binding_stopped_answers_internal_never_busy(c, door, owner):
    bearer = _bearer(c)
    assert door.get("/v1/fetch", headers=bearer).status_code == 200
    owner.execute(SQL("ALTER TABLE {0}.audit DISABLE TRIGGER audit_append_only; UPDATE {0}.audit "
                      "SET hash = 'theirs' WHERE seq = 1; ALTER TABLE {0}.audit ENABLE TRIGGER "
                      "audit_append_only").format(Identifier(binding.SCHEMA)))
    _end(c, owner)
    for r in (door.get("/v1/fetch", headers=bearer), door.get("/v1/fetch"),
              door.post("/v1/items", headers=bearer, json={"body": "never"})):
        _shape(r, INTERNAL)  # storage.md §3.7: for good, and never an invitation to ask again
    assert c.backend.stopped == "mismatch"
