# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""`Transactional` (storage.md §3.6) on every backend: the container's one write lock. A nested
block joins the outer one, an exception leaving the outermost block undoes every write in it, a
write outside any block commits alone, a second writer waits for the first's commit and then reads
it, a writer that cannot take the lock in time raises `StorageBusy` and writes nothing, no grant
is spent inside a block (§3.5), and work queued for after the commit runs once that commit has gone
through, never without it. Not pinned: how long a writer waits before it raises, which
the contract bounds without naming the bound (ten seconds on sqlite)."""

from __future__ import annotations

import inspect
import logging
import threading

import pytest

from egzos._types import GENESIS_HASH, ChainConflict, StorageBusy, Transactional
from egzos.ledger import Ledger
from egzos.model import ContextItem, Node

AT = "2026-10-24T00:00:00Z"
WHEN = "2026-10-23T00:05:00.000000Z"
GRANT = {"sub": "alice", "name": "alice", "capabilities": ["fetch"], "scopes": ["*"],
         "created_at": AT, "revoked": False}


class Boom(Exception):
    """An act failing partway."""


def _append(backend):
    return Ledger(backend).append("context.fetch", actor="self", principal="interactive")


def test_the_backend_runs_the_protocol(backend_class):
    expected = list(inspect.signature(Transactional.atomic).parameters)
    assert list(inspect.signature(backend_class.atomic).parameters) == expected


def test_a_nested_block_joins_the_outer_one_and_is_no_savepoint(make_backend):
    backend, other = make_backend(), make_backend()
    with backend.atomic():
        with backend.atomic():
            backend.put_config("inner", 1)
        assert other.get_config() == {}  # leaving the inner block committed nothing
        with pytest.raises(Boom), backend.atomic():
            backend.put_config("raised", 2)
            raise Boom  # it leaves the inner block only, which undoes nothing of its own
        backend.put_config("outer", 3)
    assert other.get_config() == {"inner": 1, "raised": 2, "outer": 3}  # one commit, at the end


def test_an_exception_leaving_the_outermost_block_undoes_every_write_in_it(make_backend):
    backend = make_backend()
    with pytest.raises(Boom), backend.atomic():
        backend.put(ContextItem(id="i", kind="memory", scope="n", content={"body": "b"}))
        backend.put_node(Node(id="n", type="thread", name="t", parent=None, created_at=AT))
        backend.put_config("k", 1)
        _append(backend)
        with backend.atomic():
            backend.put_user_grant(GRANT)
            backend.throttle_incr("rest", "global", "w1")  # its own block joins this one too
        raise Boom
    for reader in (backend, make_backend()):  # undone, not merely unseen by another connection
        assert reader.get("i") is None and reader.get_node("n") is None
        assert reader.get_config() == {} and reader.audit_last() is None
        assert reader.get_user_grant("alice") is None
        assert reader.throttle_count("rest", "global", "w1") == 0
    assert _append(backend)["prev_hash"] == GENESIS_HASH  # the chain goes on from its old head


def test_a_write_outside_any_block_commits_alone(make_backend):
    backend, other = make_backend(), make_backend()
    head = _append(backend)
    backend.put_config("kept", 1)
    assert other.get_config() == {"kept": 1}  # committed at once
    with other.atomic():  # the lock was held for that write only
        other.put_config("other", 2)
    rival = {**{k: v for k, v in head.items() if k != "seq"}, "hash": "0" * 64}  # after GENESIS too
    with pytest.raises(ChainConflict):  # a lone write that fails takes no earlier one with it
        backend.audit_append(rival)
    with pytest.raises(Boom), backend.atomic():  # nor does a later block's rollback
        backend.put_config("kept", "lost")
        raise Boom
    assert other.get_config() == {"kept": 1, "other": 2} and other.audit_last() == head


@pytest.mark.parametrize("lone", [False, True], ids=["block", "lone-write"])
def test_a_second_writer_waits_for_the_first_commit_then_reads_it(make_backend, lone):
    first, second, third = make_backend(), make_backend(), make_backend()
    trying = threading.Event()

    def write():
        trying.set()
        if lone:  # a write outside any block takes the same lock
            second.put_config("second", "waited")
        else:  # the lock is taken before the block's first read
            with second.atomic():
                second.put_config("second", f"saw {second.get_config().get('first')}")

    with first.atomic():
        first.put_config("first", 1)
        waiter = threading.Thread(target=write)
        waiter.start()
        assert trying.wait(10)
        waiter.join(0.5)
        assert waiter.is_alive() and third.get_config() == {}  # held off while the block is open
    waiter.join(10)
    assert not waiter.is_alive()
    assert third.get_config() == {"first": 1, "second": "waited" if lone else "saw 1"}


@pytest.mark.parametrize("lone", [False, True], ids=["block", "lone-write"])
def test_a_writer_that_cannot_take_the_lock_in_time_raises_storage_busy(make_backend, brief_lock,
                                                                        lone):
    holder, waiter = make_backend(), make_backend()
    with holder.atomic():
        holder.put_config("held", 1)
        with pytest.raises(StorageBusy):  # never the driver's own error (storage.md §3.6)
            if lone:
                waiter.put_config("late", 2)
            else:
                with waiter.atomic():
                    waiter.put_config("late", 2)
    assert waiter.get_config() == {"held": 1}  # nothing was written, and nothing was left open
    waiter.put_config("after", 3)  # the next write takes the lock afresh
    assert holder.get_config() == {"held": 1, "after": 3}


def test_a_grant_is_refused_in_a_nested_block_and_the_refusal_spends_nothing(make_backend):
    backend, other = make_backend(), make_backend()
    with backend.atomic():
        backend.put_config("k", 1)
        with backend.atomic(), pytest.raises(RuntimeError):
            backend.spend_grant("h", WHEN)  # a rollback would unspend it: refused at any depth
        backend.put_config("j", 2)  # the refusal wrote nothing, and the block goes on
    assert other.get_config() == {"k": 1, "j": 2}
    assert backend.spend_grant("h", WHEN) is True  # the refused spend recorded nothing
    assert other.spend_grant("h", WHEN) is False  # and this one committed alone, at once


def test_work_queued_for_after_the_commit_runs_once_the_outermost_block_commits(make_backend):
    """storage.md §3.6: a block's deletes wait for its COMMIT. A nested block joins the outer one,
    the work runs in the order queued with no block open, and outside any block it runs at once."""
    backend, other = make_backend(), make_backend()
    ran: list[object] = []

    def after() -> None:
        ran.append(other.get_config().get("k"))  # the commit is there for any connection
        with backend.atomic():  # no block is open: this one commits on its own
            backend.put_config("after", len(ran))

    with backend.atomic():
        backend.put_config("k", 1)
        with backend.atomic():
            backend.after_commit(after)
        backend.after_commit(lambda: ran.append("second"))
        assert ran == []  # leaving the inner block ran nothing
    assert ran == [1, "second"] and other.get_config()["after"] == 1
    backend.after_commit(lambda: ran.append("at once"))
    assert ran[-1] == "at once"
    with backend.atomic():
        pass
    assert len(ran) == 3  # run once, never again


def test_work_queued_for_after_the_commit_that_fails_is_logged_and_stops_nothing(make_backend,
                                                                                caplog):
    """The act it followed is committed, so its failure is never the act's: the block ends as it
    would have, what was queued after it still runs, and the line carries the kind alone."""
    backend, other = make_backend(), make_backend()
    ran: list[str] = []

    def fails() -> None:
        raise OSError("/a/path/that/is/not/logged")

    with caplog.at_level(logging.WARNING, logger="egzos.backends.base"):
        with backend.atomic():
            backend.put_config("k", 1)
            backend.after_commit(fails)
            backend.after_commit(lambda: ran.append("after"))
    assert ran == ["after"] and other.get_config() == {"k": 1}  # committed, and the next ran
    assert [r.getMessage() for r in caplog.records] == [
        "work queued for after a commit failed (OSError)"]
    assert "/a/path" not in caplog.text
    with backend.atomic():  # nothing of it is carried into the next block
        backend.put_config("j", 2)
    assert ran == ["after"] and len(caplog.records) == 1


def test_queued_work_that_fails_inside_a_block_of_its_own_undoes_that_block_alone(make_backend,
                                                                                 caplog):
    backend, other = make_backend(), make_backend()
    ran: list[str] = []

    def writes_then_fails() -> None:
        with backend.atomic():
            backend.put_config("half", 1)
            raise Boom

    with caplog.at_level(logging.WARNING, logger="egzos.backends.base"):
        with backend.atomic():
            backend.put_config("k", 1)
            backend.after_commit(writes_then_fails)
            backend.after_commit(lambda: ran.append("after"))
    assert other.get_config() == {"k": 1} and ran == ["after"]  # its own write is undone, alone
    assert [r.getMessage() for r in caplog.records] == [
        "work queued for after a commit failed (Boom)"]


def test_a_stop_of_the_process_in_queued_work_still_stops(make_backend):
    """Only `Exception` is taken as a failure of the work: anything else leaves the block, past a
    COMMIT that stands, and what was queued behind it is dropped with it."""

    class Stop(BaseException):
        pass

    def stops() -> None:
        raise Stop

    backend, other = make_backend(), make_backend()
    ran: list[str] = []
    with pytest.raises(Stop), backend.atomic():
        backend.put_config("k", 1)
        backend.after_commit(stops)
        backend.after_commit(lambda: ran.append("after"))
    assert other.get_config() == {"k": 1} and ran == []
    with backend.atomic():
        backend.put_config("j", 2)
    assert ran == []  # never carried into the next block


@pytest.mark.parametrize("kind", ["busy", "busy, its other kind"])
def test_a_commit_the_store_refuses_as_busy_wrote_nothing_and_is_storage_busy(make_backend,
                                                                              refuse_commit, kind):
    """storage.md §3.6: a COMMIT refused with the block certain to be rolled back, and the same
    act safe to send again, is `StorageBusy`, as a lock not taken is: nothing was written, nothing
    queued for after it ran, and the next block works."""
    backend, other = make_backend(), make_backend()
    ran: list[int] = []
    refuse_commit(backend, kind)
    with pytest.raises(StorageBusy), backend.atomic():
        backend.put_config("k", 1)
        backend.after_commit(lambda: ran.append(1))
    assert ran == [] and other.get_config() == {}
    with other.atomic():  # the refused block holds no lock: another writer goes on at once
        other.put_config("theirs", 1)
    with backend.atomic():
        backend.put_config("j", 2)
    assert other.get_config() == {"theirs": 1, "j": 2} and ran == []


def test_any_other_refusal_of_a_commit_is_the_backends_own_failure(make_backend, refuse_commit,
                                                                   brief_lock):
    """A refusal the same act would meet again is never answered as "send it again"; and it
    leaves no block open, so no lock is kept from the next writer."""
    backend, other = make_backend(), make_backend()
    refuse_commit(backend, "for good")
    with pytest.raises(Exception) as raised, backend.atomic():
        backend.put_config("k", 1)
    assert not isinstance(raised.value, StorageBusy)
    assert type(raised.value).__name__ in ("OperationalError", "ForeignKeyViolation")
    assert other.get_config() == {}
    with other.atomic():  # at once: the failed block was let go
        other.put_config("theirs", 1)
    with backend.atomic():
        backend.put_config("j", 2)
    assert other.get_config() == {"theirs": 1, "j": 2}


def test_a_rollback_that_fails_behind_a_failed_commit_does_not_replace_its_failure(
        make_backend, refuse_commit, backend_name):
    """storage.md §3.6: the COMMIT's own failure is the one raised. On sqlite, whose block could
    not be let go, it is the driver's error as it is, never `StorageBusy`, and the next block lets
    the open one go at its start. On postgres the server had ended the block, so it is
    `StorageBusy` still. Nothing was written either way."""
    backend, other = make_backend(), make_backend()
    refuse_commit(backend, "busy", rollback_fails=True)
    with pytest.raises(Exception) as raised, backend.atomic():
        backend.put_config("k", 1)
    if backend_name == "sqlite":
        assert type(raised.value).__name__ == "OperationalError"
        assert "locked" in str(raised.value)  # the COMMIT's, not the rollback's
    else:
        assert isinstance(raised.value, StorageBusy)
    assert other.get_config() == {}
    with backend.atomic():
        backend.put_config("j", 2)
    assert other.get_config() == {"j": 2}


@pytest.mark.parametrize("how", ["rollback", "commit-fails"])
def test_work_queued_for_after_the_commit_never_runs_without_it(make_backend, fail_commit, how):
    backend, other = make_backend(), make_backend()
    ran: list[int] = []
    if how == "commit-fails":
        fail_commit(backend)
    with pytest.raises(Boom if how == "rollback" else ConnectionError), backend.atomic():
        backend.put_config("k", 1)
        with backend.atomic():
            backend.after_commit(lambda: ran.append(1))
        if how == "rollback":
            raise Boom
    assert ran == [] and other.get_config() == {}
    with backend.atomic():  # dropped with its block, never carried into the next one
        backend.put_config("j", 2)
    assert ran == [] and other.get_config() == {"j": 2}


def test_close_lets_the_connection_go_on_purpose(make_backend, brief_lock):
    """storage.md §3.6 (#337): a block still open at the close is rolled back, never committed,
    and its lock goes with its connection; a second close does nothing; and the backend opens no
    other connection for a later use."""
    backend, other = make_backend(), make_backend()
    with backend.atomic():
        backend.put_config("kept", 1)
    closed = ("ProgrammingError", "OperationalError")  # sqlite's and psycopg's, of a closed one
    with pytest.raises(Exception) as at_its_end, backend.atomic():
        backend.put_config("lost", 2)
        backend.close()
    assert type(at_its_end.value).__name__ in closed
    backend.close()
    assert other.get_config() == {"kept": 1}
    with other.atomic():  # at once
        other.put_config("theirs", 3)
    with pytest.raises(Exception) as later:
        backend.get_config()
    assert type(later.value).__name__ in closed
    assert other.get_config() == {"kept": 1, "theirs": 3}
