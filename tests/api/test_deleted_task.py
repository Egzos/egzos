# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The pass for deleted bytes at least once a day while a door runs (storage.md §4, v0.7 §AN): on
the REST door and on the lifeboat, each run with its lifespan, and through `passing` on a clock of
the test's own; on sqlite and, when `EGZOS_TEST_POSTGRES` names a database, on postgres, with
`test_pass_at_open.py`'s files."""

from __future__ import annotations

import asyncio
import logging
import threading
import time

import test_pass_at_open as at_open
from fastapi.testclient import TestClient

from egzos import container
from egzos.api import app as rest
from egzos.container import PASS_EVERY_SECONDS, PASS_LOOKS_EVERY_SECONDS, Container, passing
from egzos.store import deleted
from egzos.web.app import Lifeboat
from egzos.web.app import create_app as lifeboat

c, door, sign, places = at_open.c, at_open.door, at_open.sign, at_open.places
SHA, _removed, _events = at_open.SHA, at_open._removed, at_open._events


def _ending(c, monkeypatch, *, every=0.01):
    """An event set each time a pass of `c`'s ends, and the doors' turn shortened to `every`."""
    ended, real = threading.Event(), c.passes

    def passes():
        yield from real()
        ended.set()

    monkeypatch.setattr(c, "passes", passes)
    monkeypatch.setattr(container, "PASS_EVERY_SECONDS", every)
    return ended


def _turns(c, until, *, clock=None, asleep=0.0):
    """`passing` on `c` with a clock that never waits, each nap moving `clock` on by its seconds
    and the first by `asleep` more, as a machine's sleep would, until `until()` says so: the waits
    asked, and whether the container's pass was free again as soon as the task had ended."""
    waits: list[float] = []
    clock = [0.0] if clock is None else clock

    async def nap(seconds):
        clock[0] += seconds + (asleep if not waits else 0)
        waits.append(seconds)
        await asyncio.sleep(0)

    async def run():
        async with passing(c, sleep=nap, clock=lambda: clock[0]):
            for _ in range(10_000):  # a turn that never comes fails the test, not hangs it
                if until():
                    break
                await asyncio.sleep(0)
            else:
                raise AssertionError("the turn did not come")
        return not c._passing.locked()

    return waits, asyncio.run(run())


def _purged_for_good(c):
    assert c.backend.get_deleted(SHA)["purged"] is True and not c.blobs._deleted_has(SHA)
    assert len(_events(c, "blob.purge")) == 1 and c.ledger.verify()["ok"] is True


def test_while_the_rest_door_runs_its_pass_purges_what_falls_due_with_no_reopen(
        c, door, sign, places, monkeypatch):
    due = _removed(c, door, sign, places)
    monkeypatch.setattr(deleted, "now_iso", lambda: due)
    ended = _ending(c, monkeypatch)
    with TestClient(rest.create_app(c)):
        assert ended.wait(60)
    _purged_for_good(c)


def test_while_the_lifeboat_runs_its_pass_purges_what_falls_due_with_no_reopen(
        c, door, sign, places, monkeypatch):
    due = _removed(c, door, sign, places)
    monkeypatch.setattr(deleted, "now_iso", lambda: due)
    ended = _ending(c, monkeypatch)
    with TestClient(lifeboat(Lifeboat(c, key="k" * 32, host="testserver"), "http://testserver")):
        assert ended.wait(60)
    _purged_for_good(c)


def test_a_door_runs_the_pass_every_twelve_hours_on_its_own_event_loop_thread(c, monkeypatch):
    threads, at, real = [], [], c.passes

    def passes():
        threads.append(threading.get_ident())
        at.append(clock[0])
        yield from real()

    monkeypatch.setattr(c, "passes", passes)
    clock = [0.0]
    waits, _ = _turns(c, lambda: len(threads) == 3, clock=clock)
    assert PASS_EVERY_SECONDS == 12 * 60 * 60 and PASS_LOOKS_EVERY_SECONDS == 10 * 60
    assert at == [PASS_EVERY_SECONDS * n for n in (1, 2, 3)]  # the first waits its twelve hours
    assert {w for w in waits if w} == {PASS_LOOKS_EVERY_SECONDS}
    assert threads == [threading.get_ident()] * 3


def test_a_doors_pass_counts_the_hours_its_machine_slept(c, monkeypatch):
    at, clock, real = [], [0.0], c.passes

    def passes():
        at.append(clock[0])
        yield from real()

    monkeypatch.setattr(c, "passes", passes)
    waits, _ = _turns(c, lambda: bool(at), clock=clock, asleep=PASS_EVERY_SECONDS)
    assert waits[0] == PASS_LOOKS_EVERY_SECONDS  # one nap, slept through
    assert at == [PASS_EVERY_SECONDS + PASS_LOOKS_EVERY_SECONDS]


def test_a_pass_asked_while_another_runs_in_the_same_container_does_nothing(c, monkeypatch):
    taken = []

    def steps(*_a, **_k):
        for n in range(2):
            taken.append(n)
            yield

    monkeypatch.setattr(deleted, "steps", steps)
    first = c.passes()
    next(first)
    assert list(c.passes()) == [] and taken == [0]
    first.close()  # closed between records, as a door's end closes it
    assert list(c.passes()) == [None, None] and taken == [0, 0, 1]


def test_a_doors_pass_runs_at_once_when_its_clock_is_set_back(c, monkeypatch):
    at, clock, real = [], [0.0], c.passes

    def passes():
        at.append(clock[0])
        yield from real()

    monkeypatch.setattr(c, "passes", passes)
    waits, _ = _turns(c, lambda: bool(at), clock=clock, asleep=-PASS_EVERY_SECONDS)
    assert waits[0] == PASS_LOOKS_EVERY_SECONDS  # one nap, then the pass
    assert at == [PASS_LOOKS_EVERY_SECONDS - PASS_EVERY_SECONDS]


def _one(*_a, **_k):
    yield


def test_a_pass_asked_while_another_runs_never_waits_for_the_lock(c, monkeypatch):
    asked, real = [], c._passing

    class Lock:
        def acquire(self, blocking=True, timeout=-1):
            asked.append((blocking, timeout))
            return real.acquire(blocking=False)

        def release(self):
            real.release()

    monkeypatch.setattr(deleted, "steps", _one)
    monkeypatch.setattr(c, "_passing", Lock())
    first = c.passes()
    next(first)
    assert list(c.passes()) == [] and asked == [(False, -1)] * 2
    first.close()


def test_a_pass_closed_between_records_logs_nothing_and_frees_the_container(
        c, monkeypatch, caplog):
    monkeypatch.setattr(deleted, "steps", _one)
    with caplog.at_level(logging.WARNING, logger="egzos.container"):
        first = c.passes()
        next(first)
        first.close()
    assert caplog.messages == [] and not c._passing.locked()


def test_a_pass_running_in_one_container_leaves_another_free(c, monkeypatch):
    monkeypatch.setattr(deleted, "steps", _one)
    other = Container(c.home)
    try:
        first = c.passes()
        next(first)
        assert list(other.passes()) == [None]
        first.close()
    finally:
        other.close()


def test_a_slow_pass_holds_the_rest_doors_closer_up_for_one_records_blocks_at_most(
        c, monkeypatch):
    trace, done, runs = [], threading.Event(), []

    def steps(*_a, **_k):
        runs.append(1)
        for _ in range(4) if len(runs) == 1 else ():
            time.sleep(0.05)  # one record's block, slow, on the door's loop
            trace.append("record")
            yield
        if len(runs) == 1:
            done.set()

    monkeypatch.setattr(deleted, "steps", steps)
    monkeypatch.setattr(container, "PASS_EVERY_SECONDS", 0.01)
    monkeypatch.setattr(rest, "CLOSE_EVERY_SECONDS", 0)
    monkeypatch.setattr(c.uploads, "unmark", lambda *_a, **_k: trace.append("close"))
    with TestClient(rest.create_app(c)):
        assert done.wait(60)
    records = [i for i, step in enumerate(trace) if step == "record"]
    assert len(records) == 4
    assert all("close" in trace[a:b] for a, b in zip(records, records[1:], strict=False))


def test_a_pass_that_raises_is_logged_by_its_kind_and_runs_again_at_the_next_turn(
        c, monkeypatch, caplog):
    runs = []

    def steps(*_a, **_k):
        runs.append("began")
        yield
        if len(runs) == 1:
            raise OSError("the store is not there")
        runs.append("ended")

    monkeypatch.setattr(deleted, "steps", steps)
    with caplog.at_level(logging.WARNING, logger="egzos.container"):
        _turns(c, lambda: "ended" in runs)
    assert runs == ["began", "began", "ended"]
    assert caplog.messages == ["the pass for deleted bytes did not run (OSError)"]


def test_a_door_ending_cancels_its_pass_between_records_and_frees_it_for_the_next(
        c, monkeypatch):
    taken = []

    def steps(*_a, **_k):
        for n in range(3):
            with c.backend.atomic():  # a record's block, whole
                taken.append(n)
            yield

    monkeypatch.setattr(deleted, "steps", steps)
    _, freed = _turns(c, lambda: bool(taken))
    assert freed and taken == [0] and c.backend._depth == 0
    assert list(c.passes()) == [None] * 3 and taken == [0, 0, 1, 2]


def test_where_the_place_is_not_there_a_doors_pass_does_nothing_and_says_so_once_an_open(
        c, door, sign, places, monkeypatch, caplog):
    due = _removed(c, door, sign, places)
    monkeypatch.setattr(deleted, "now_iso", lambda: due)
    if type(c.backend).__name__ == "PostgresBackend":  # the container's role cannot drop it
        monkeypatch.setattr(c.backend, "_place_missing", lambda role: "index deleted_blobs_due")
    else:
        c.backend.db.execute("DROP INDEX deleted_blobs_due")
    turns, real = [], c.passes

    def passes():
        yield from real()
        turns.append(1)

    monkeypatch.setattr(c, "passes", passes)
    with caplog.at_level(logging.WARNING):
        c._deleted()  # the open's pass reads it first
        _turns(c, lambda: len(turns) == 4)
    assert [m for m in caplog.messages if "deleted bytes" in m] == [
        "the place for deleted bytes is not ready: index deleted_blobs_due"]
    assert _events(c, "blob.purge") == [] and c.blobs._deleted_has(SHA)  # nothing moved
