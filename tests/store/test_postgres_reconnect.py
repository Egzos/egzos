# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The postgres backend opens a new connection once its own has ended (storage.md §3.6, #420):
a read outside a block runs once more, and one left with no connection to run on raises
`StorageAway` (#508); a block in which a statement before its COMMIT finds the connection ended
raises `StorageBusy` with nothing written, one whose COMMIT finds it ended raises the driver's
error, and the connection string shows in nothing raised, logged or printed. Each
test ends the backend's session from the owner's connection. It reaches the backend's connection
on purpose, so `test_backend_agnostic.py` exempts it. Skipped unless `EGZOS_TEST_POSTGRES` names
a database."""

from __future__ import annotations

import logging
import os
import time
from types import SimpleNamespace

import pytest

from egzos._types import NotIndexed, StorageAway, StorageBusy
from egzos.model import Node

if not os.environ.get("EGZOS_TEST_POSTGRES"):
    pytest.skip("no postgres database is named (EGZOS_TEST_POSTGRES)", allow_module_level=True)

import psycopg  # noqa: E402  (the `postgres` extra's: imported only to run)
from psycopg.conninfo import conninfo_to_dict  # noqa: E402

AT = "2026-10-24T00:00:00Z"


@pytest.fixture
def backend_name() -> str:
    return "postgres"


@pytest.fixture(autouse=True)
def every_log(caplog: pytest.LogCaptureFixture) -> pytest.LogCaptureFixture:
    caplog.set_level(logging.DEBUG)
    return caplog


def _node(nid: str) -> Node:
    return Node(id=nid, type="thread", name=nid, parent=None, created_at=AT)


def _end(backend, where) -> None:
    """The backend's session ended by the server, and gone before this returns: a bounded poll of
    the owner's autocommit connection, never a sleep."""
    pid = backend.db.info.backend_pid
    assert where.owner.execute("SELECT pg_terminate_backend(%s)", (pid,)).fetchone()[0]
    for _ in range(5000):
        if not where.owner.execute("SELECT count(*) FROM pg_stat_activity WHERE pid = %s",
                                   (pid,)).fetchone()[0]:
            return
    pytest.fail("the backend's session was not ended")


def _pause_ends(backend, monkeypatch) -> None:  # the clock moved past a failed attempt's pause
    shift = backend._clock() - time.monotonic() + 60
    monkeypatch.setattr(backend, "_clock", lambda: time.monotonic() + shift)


def _clean(where, caplog, backend, *raised: BaseException) -> None:
    """Neither the password nor the host and port in any message, chained cause, log or repr."""
    parts = conninfo_to_dict(where.conninfo)
    secrets = [parts["password"], f"{parts.get('host')}:{parts.get('port')}"]
    if parts.get("port"):
        secrets.append(f"port={parts['port']}")
    text = [caplog.text, repr(backend), str(vars(backend).get("_reads"))]
    for exc in raised:
        seen: BaseException | None = exc
        while seen is not None:
            text += [str(seen), repr(seen)]
            seen = seen.__cause__ or seen.__context__
    assert not [s for s in secrets if any(s in t for t in text)]


def test_a_read_outside_a_block_runs_once_more_on_a_new_connection(backend, where, every_log):
    backend.put_node(_node("a"))
    before = backend.db
    _end(backend, where)
    assert backend.get_node("a") == _node("a")
    assert backend.db is not before and before.closed
    _end(backend, where)
    assert backend.items_naming("0" * 64) == []  # in a transaction of its own, run once more
    _end(backend, where)
    assert backend.deleted_ready()
    _clean(where, every_log, backend)


def test_a_block_after_the_session_ended_opens_a_new_connection(backend, where, every_log):
    _end(backend, where)
    ran = []
    with backend.atomic():
        backend.put_node(_node("a"))
        backend.after_commit(lambda: ran.append(1))
    assert backend.get_node("a") == _node("a") and ran == [1]
    _clean(where, every_log, backend)


def test_a_session_ended_inside_a_block_is_busy_and_wrote_nothing(backend, where, every_log):
    ran = []
    with pytest.raises(StorageBusy) as busy:
        with backend.atomic():
            backend.put_node(_node("a"))
            backend.after_commit(lambda: ran.append(1))
            _end(backend, where)
            backend.put_node(_node("b"))
    assert backend.get_node("a") is None and backend.get_node("b") is None and ran == []
    with backend.atomic():
        backend.put_node(_node("c"))
    assert backend.get_node("c") == _node("c")
    _clean(where, every_log, backend, busy.value)


def test_a_session_ended_unseen_before_its_commit_is_busy(backend, where, every_log):
    ran = []
    with pytest.raises(StorageBusy) as busy:
        with backend.atomic():
            backend.put_node(_node("a"))
            backend.after_commit(lambda: ran.append(1))
            _end(backend, where)
            backend.deleted_ready()  # its error kept inside: the COMMIT is never sent
    assert backend.get_node("a") is None and ran == []
    assert backend.deleted_ready()  # and its answer from the ended connection was not kept
    _clean(where, every_log, backend, busy.value)


def test_any_driver_error_on_an_ended_session_inside_a_block_is_busy(backend, where, every_log):
    ran = []
    timeout = psycopg.errors.IdleInTransactionSessionTimeout  # what a host's idle bound sends
    assert issubclass(timeout, psycopg.InternalError)
    with pytest.raises(StorageBusy) as busy:
        with backend.atomic():
            backend.put_node(_node("a"))
            backend.after_commit(lambda: ran.append(1))
            _end(backend, where)
            backend.deleted_ready()  # the ended session found, its error kept inside
            raise timeout("the session ended while idle in its transaction")
    assert isinstance(busy.value.__cause__, timeout)
    assert backend.get_node("a") is None and ran == []
    with pytest.raises(ValueError):  # not the driver's: raised as it is
        with backend.atomic():
            backend.put_node(_node("b"))
            _end(backend, where)
            backend.deleted_ready()
            raise ValueError("a store's own")
    assert backend.get_node("b") is None
    _clean(where, every_log, backend, busy.value)


def test_a_session_ended_during_its_commit_is_not_busy(backend, where, every_log):
    real, ran = backend.db, []

    class EndedAtCommit:  # the narrowest point: the real COMMIT, sent on a session just ended
        def __getattr__(self, name: str):
            return getattr(real, name)

        def commit(self) -> None:
            backend.db = real
            _end(backend, where)
            real.commit()

    with pytest.raises(psycopg.OperationalError) as failed:
        with backend.atomic():
            backend.put_node(_node("a"))
            backend.after_commit(lambda: ran.append(1))
            backend.db = EndedAtCommit()
    assert not isinstance(failed.value, StorageBusy) and ran == []
    assert backend.db is not real and not backend.db.closed
    with backend.atomic():
        backend.put_node(_node("b"))
    assert backend.get_node("b") == _node("b")
    _clean(where, every_log, backend, failed.value)


def test_a_database_away_fails_that_use_and_the_next_connects(backend, where, every_log,
                                                              monkeypatch):
    from egzos.backends.postgres import CONNECT_TIMEOUT
    backend.put_node(_node("a"))
    connect, calls, now = backend._connect, [], [0.0]

    def away_once():
        calls.append(1)
        if len(calls) % 2:
            now[0] += CONNECT_TIMEOUT  # a server that never answers takes the attempt's whole bound
            raise psycopg.OperationalError(f"{where.conninfo} refused")  # libpq's can name it
        return connect()

    monkeypatch.setattr(backend, "_connect", away_once)
    monkeypatch.setattr(backend, "_clock", lambda: now[0])
    _end(backend, where)
    with pytest.raises(psycopg.OperationalError) as read:  # its statement found the session ended
        backend.get_node("a")
    assert not isinstance(read.value, StorageBusy) and len(calls) == 1
    with pytest.raises(psycopg.OperationalError) as paused:  # inside the pause: no attempt
        backend.get_node("a")
    # Both are the driver's class, as before, and `StorageAway`, which a door can name (#508).
    assert isinstance(read.value, StorageAway) and isinstance(paused.value, StorageAway)
    assert str(read.value) == str(paused.value) == "the connection to the database has ended"
    assert len(calls) == 1 and not isinstance(paused.value, StorageBusy)
    now[0] += 60
    assert backend.get_node("a") == _node("a") and len(calls) == 2
    _end(backend, where)
    with pytest.raises(StorageBusy) as busy:  # a block: nothing was sent, so nothing written
        backend.put_node(_node("b"))
    now[0] += 60
    backend.put_node(_node("c"))
    assert len(calls) == 4 and backend.get_node("b") is None
    assert backend.get_node("c") == _node("c")
    _clean(where, every_log, backend, read.value, paused.value, busy.value)


def test_a_read_whose_new_connection_ends_too_is_away_and_the_next_use_connects(
        backend, where, every_log, monkeypatch):
    backend.put_node(_node("a"))
    replace = backend._replace

    def replaced_then_ended() -> bool:  # the new connection passes its checks, then ends as well
        opened = replace()
        _end(backend, where)
        return opened

    monkeypatch.setattr(backend, "_replace", replaced_then_ended)
    _end(backend, where)
    with pytest.raises(StorageAway) as twice:  # run once more, never a third time
        backend.get_node("a")
    assert isinstance(twice.value, psycopg.OperationalError)
    assert not isinstance(twice.value, StorageBusy)
    monkeypatch.setattr(backend, "_replace", replace)
    assert backend.get_node("a") == _node("a")  # no pause: that attempt had not failed
    _clean(where, every_log, backend, twice.value)


def test_a_read_that_fails_on_a_live_connection_is_the_drivers_own(backend, where, every_log):
    def refused() -> None:
        raise psycopg.OperationalError("canceling statement due to statement timeout")

    before = backend.db
    with pytest.raises(psycopg.OperationalError) as own:
        backend._read(refused)
    assert not isinstance(own.value, StorageAway) and backend.db is before  # no new connection
    _clean(where, every_log, backend, own.value)


def test_the_place_unread_is_an_error_not_a_missing_index(backend, where, every_log, monkeypatch):
    connect = backend._connect
    def away():
        raise psycopg.OperationalError(f"{where.conninfo} refused")
    monkeypatch.setattr(backend, "_connect", away)
    _end(backend, where)
    assert backend.deleted_ready() is False  # raises nothing, the database away
    with pytest.raises(psycopg.OperationalError) as unread:
        backend.items_naming("0" * 64)  # never NotIndexed, so no caller scans on a guess
    assert not isinstance(unread.value, NotIndexed)
    assert isinstance(unread.value, StorageAway)  # a read outside a block with no connection
    monkeypatch.setattr(backend, "_connect", connect)
    _pause_ends(backend, monkeypatch)
    assert backend.deleted_ready() is True  # read again, not a kept False
    assert backend.items_naming("0" * 64) == []
    _clean(where, every_log, backend, unread.value)

WORDS = {"mismatch": "the mismatch words", "restored": "the restored words"}


def _append(backend, i: int):
    return backend.audit_append({"ts": AT, "hash": f"h{i}", "prev_hash": f"p{i}"})


def _bound(backend) -> None:
    """Two entries, the backend bound at the first as the binding binds it (storage.md §3.7)."""
    backend.bind("h1", _append(backend, 1), WORDS)
    _append(backend, 2)


@pytest.mark.parametrize(("case", "put_back"), [
    ("restored", "DELETE FROM spent_grants; DELETE FROM audit WHERE seq > 2"),
    ("mismatch", "DELETE FROM spent_grants; UPDATE audit SET hash = 'theirs' WHERE seq = 1"),
])
def test_a_later_connection_to_a_database_put_back_stops_for_good(backend, where, every_log,
                                                                  case, put_back):
    from egzos.backends.postgres import DatabaseStopped

    _bound(backend)
    with pytest.raises(ValueError), backend.atomic():  # rolled back: its entry never remembered
        _append(backend, 3)
        raise ValueError("rolled back")
    _end(backend, where)
    assert backend.get_node("a") is None  # no false stop
    assert backend.spend_grant("g", AT)
    _append(backend, 3)  # the spend's entry, remembered once committed
    where.owner.execute("ALTER TABLE audit DISABLE TRIGGER audit_append_only; "
                        f"{put_back}; ALTER TABLE audit ENABLE TRIGGER audit_append_only")
    _end(backend, where)
    raised = [pytest.raises(DatabaseStopped, use).value for use in (
        lambda: backend.get_node("a"), lambda: backend.put_node(_node("a")), backend.audit_last,
        lambda: backend.spend_grant("g", AT))]
    assert {str(e) for e in raised} == {WORDS[case]}  # DatabaseStopped is no StorageBusy
    assert not [e for e in raised if isinstance(e, StorageAway | StorageBusy)]  # nor away (#508)
    with pytest.raises(psycopg.OperationalError) as lookup:  # the place's lookups, as before
        backend.items_naming("0" * 64)
    assert not isinstance(lookup.value, StorageAway | StorageBusy)
    assert backend.deleted_ready() is False and backend.stopped == case
    assert where.owner.execute("SELECT (SELECT count(*) FROM nodes), (SELECT count(*) FROM "
                               "spent_grants)").fetchone() == (0, 0)
    assert [r.getMessage() for r in every_log.records if r.levelno >= 40] == [WORDS[case]]
    _clean(where, every_log, backend, *raised, lookup.value)


def _standby(db):  # a fresh connection to a server in recovery: the check's read fails
    return SimpleNamespace(db=db, close=db.close, execute=lambda q, *a: db.execute(
        "SELECT true" if "recovery" in q else q, *a))


def test_a_standby_or_the_checks_read_failing_is_a_failed_reconnect_not_a_stop(
        backend, where, every_log, monkeypatch):
    _bound(backend)
    connect, opened = backend._connect, []
    monkeypatch.setattr(backend, "_connect", lambda: opened.append(_standby(connect())) or
                        opened[-1])
    _end(backend, where)
    with pytest.raises(psycopg.OperationalError):
        backend.get_node("a")
    assert backend.stopped is None and opened[0].db.closed
    monkeypatch.setattr(backend, "_connect", connect)
    _pause_ends(backend, monkeypatch)
    assert backend.get_node("a") is None  # the next use after the pause tries again, and passes


def test_only_a_later_connection_is_bounded_in_time(backend, where, monkeypatch):
    from egzos.backends.postgres import CONNECT_TIMEOUT, PostgresBackend

    real, opened = psycopg.connect, []
    monkeypatch.setattr(psycopg, "connect", lambda *a, **k: opened.append(k) or real(*a, **k))
    PostgresBackend(where.conninfo, where.schema).db.close()
    _end(backend, where)
    assert backend.get_node("a") is None
    assert [k.get("connect_timeout") for k in opened] == [None, CONNECT_TIMEOUT]


def test_a_run_appended_together_moves_seen_to_its_last_entry_once_committed(backend):
    _bound(backend)
    run = [{"ts": AT, "hash": f"h{i}", "prev_hash": f"p{i}"} for i in (3, 4)]
    with pytest.raises(KeyError), backend.atomic():
        backend.audit_append_all(run)
        raise KeyError
    assert backend.seen[1] == "h2"
    stored = backend.audit_append_all(run)
    assert backend.seen == (stored[-1]["seq"], "h4")
