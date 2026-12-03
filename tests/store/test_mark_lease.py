# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 2 on every backend: a door that sets a receiving mark writes with it a lease
at most 60 seconds ahead, never past the mark's cut-off, and moves it forward while the transfer is
its own. A mark lapses at its cut-off or at its lease, whichever comes first; one written with no
lease lapses at its cut-off. A door that cannot move a lease forward stops reading that body
before the lease lapses. Each container here is a connection of its own to one store, as a process
is; only the door turns leases on, so the store-level cases set `lease_seconds` by hand. The door
is driven through its ASGI app, with a `receive` and a clock the test owns."""

from __future__ import annotations

import asyncio
import hashlib
import logging
import time

import pytest

from egzos._ids import ulid
from egzos._types import StorageBusy
from egzos.api import app as door
from egzos.api.app import create_app
from egzos.binding import HomeBinding
from egzos.container import Container
from egzos.identity import principal_id
from egzos.model import Node, Token
from egzos.store import uploads as store
from egzos.store.uploads import SWEEP_GRACE_SECONDS, TRANSFER_CUTOFF_SECONDS, Admission

LEASE, MARGIN = 60, 2  # as the door sets them
DATA = b"a body read once admitted"
SHAPE = {"name": "n", "mime": "a/b", "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}
PLACE = Node(id=ulid(), type="project", name="p", parent=None)
ALICE = Token(id=principal_id(None, "alice"), principal="interactive", owner="user:alice",
              client="box", capabilities=["remember"], scopes=["*"])
TERMINAL = Token(id=principal_id("t1", "alice", "terminal"), principal="interactive",
                 owner="user:alice", client="t1", capabilities=["remember"], scopes=["*"])


@pytest.fixture
def clock():
    """The containers' clock, which the test owns: `clock.now`."""
    def clock() -> float:
        return clock.now
    clock.now = time.time()
    return clock


@pytest.fixture
def home(make_backend, tmp_path, clock, monkeypatch):
    """Each call opens one more container on this test's store and home, as a process does."""
    monkeypatch.setattr(HomeBinding, "_backend", lambda self: make_backend())

    def one():
        c = Container(tmp_path)
        c.owner, c.uploads.clock = c.init(), clock
        c.backend.put_node(PLACE)  # an open finds its place, and its caller, under its lock
        for token in (ALICE, TERMINAL):
            c.backend.put_token(token)
        return c
    return one


def _leasing(c):
    c.uploads.lease_seconds = LEASE  # as the door sets it
    return c.uploads


def _admit(uploads, token):
    return uploads.admit(token, uploads.open(token, scope=PLACE, **SHAPE)["id"])


def _mark(uploads, upload_id) -> dict:
    return uploads.backend.get_upload(upload_id).get("receiving") or {}


class Body:
    """An ASGI `receive`: `messages` in turn, then nothing ever; `calls` counts what was read."""

    def __init__(self, *messages):
        self.messages, self.calls = list(messages), 0

    async def __call__(self):
        self.calls += 1
        if not self.messages:
            await asyncio.Event().wait()
        return self.messages.pop(0)


class Fed:
    """An ASGI `receive` the test feeds one message at a time; `calls` counts what was read."""

    def __init__(self):
        self.queue, self.calls = asyncio.Queue(), 0

    async def __call__(self):
        self.calls += 1
        return await self.queue.get()


def _put(c, uid: str, bearer: str, body, app=None):
    """The door's answer to a PUT of `uid`, as a coroutine: (status, body)."""
    app, sent = app or create_app(c), []
    scope = {"type": "http", "method": "PUT", "path": f"/v1/uploads/{uid}", "query_string": b"",
             "headers": [(b"authorization", bearer.encode()),
                         (b"content-length", str(len(DATA)).encode())]}

    async def send(message):
        sent.append(message)

    async def run():
        await app(scope, body, send)
        await asyncio.sleep(0)  # a worker's done-callback, if one was queued
        return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])
    return run()


def _reasons(c):
    return [e["details"].get("reason", e["details"]["outcome"]) for e in c.ledger.tail(50)
            if e["event"] == "upload.put"]


# -- in the store -------------------------------------------------------------------------------
def test_a_leased_mark_no_one_renews_frees_its_read_a_minute_after_it_was_written(home, clock):
    one, two = _leasing(home()), home().uploads
    first = _admit(one, ALICE)  # and its process then dies: nothing renews the lease
    uid = first.record["id"]
    assert _mark(one, uid).get("lease") == clock.now + LEASE
    assert _mark(one, uid)["until"] == first.until == clock.now + TRANSFER_CUTOFF_SECONDS
    clock.now += LEASE - 1
    assert two.admit(ALICE, uid) == "receiving" and _admit(two, ALICE) == "too_many_transfers"
    clock.now += 2
    assert isinstance(_admit(two, ALICE), Admission)
    # The lapsed mark stays written, and is found among the marked records, as lapsed marks are.
    assert _mark(two, uid)["by"] == first.name
    assert uid in {r["id"] for r in two.backend.list_uploads(receiving=True)}
    lapsed = _mark(one, uid)
    one.renew()  # a lease that lapsed is not moved again: its read may be another's now
    assert _mark(one, uid) == lapsed and not one.leased(first.name)
    assert one.commit_bytes(ALICE, uid, one.stage(DATA, first.record, first.name),
                            first.name) == "stalled"


def test_renewing_moves_a_lease_forward_never_past_its_cut_off_and_the_cut_off_still_ends_it(
        home, clock):
    one, two = _leasing(home()), home().uploads
    first = _admit(one, ALICE)
    uid, copy = first.record["id"], one.stage(DATA, first.record, first.name)
    for _ in range(8):  # two minutes, renewed every 15 seconds
        clock.now += 15
        one.renew()
        assert _mark(one, uid)["lease"] == clock.now + LEASE and one.leased(first.name)
    assert two.admit(ALICE, uid) == "receiving"
    while clock.now < first.until - 10:  # renewed every 15 seconds up to its cut-off
        clock.now = min(clock.now + 15, first.until - 10)
        one.renew()
    assert _mark(one, uid)["lease"] == first.until and one.leased(first.name)
    assert _mark(one, uid)["until"] == first.until
    clock.now = first.until - 1
    assert two.admit(ALICE, uid) == "receiving" and one.leased(first.name)
    clock.now = first.until  # the cut-off: the mark lapses as it always did
    assert one.commit_bytes(ALICE, uid, copy, first.name) == "stalled"
    assert one.blobs._own_names() == [] and "receiving" not in _mark(one, uid)


def test_renewing_writes_nothing_on_a_mark_cleared_or_anothers_and_forgets_its_name(
        home, clock, monkeypatch):
    one, two = _leasing(home()), home().uploads
    cleared, replaced = _admit(one, ALICE), _admit(one, TERMINAL)
    two.unmark(cleared.record["id"], cleared.name)  # cleared by another process
    two.backend.put_upload({**two.backend.get_upload(replaced.record["id"]), "receiving": {
        "by": ulid(), "until": clock.now + 30, "admitted": True}})  # another transfer's mark
    before = {u: two.backend.get_upload(u) for u in (cleared.record["id"], replaced.record["id"])}
    written, put_upload = [], one.backend.put_upload
    monkeypatch.setattr(one.backend, "put_upload", lambda r: written.append(r) or put_upload(r))
    clock.now += 15
    one.renew()
    assert written == [] and not one._leased
    assert {u: two.backend.get_upload(u) for u in before} == before
    blocks, atomic = [], one.backend.atomic
    monkeypatch.setattr(one.backend, "atomic", lambda: blocks.append(1) or atomic())
    one.renew()  # nothing left to renew: no locked block at all
    assert blocks == [] and written == []


def test_a_transfer_ended_here_whose_clear_waits_keeps_its_lease_where_it_was(
        home, clock, monkeypatch):
    uploads = _leasing(home())
    taken = _admit(uploads, ALICE)
    uid, atomic = taken.record["id"], uploads.backend.atomic

    def busy():
        raise StorageBusy("the lock is held")
    monkeypatch.setattr(uploads.backend, "atomic", busy)
    uploads.unmark(uid, taken.name)  # it ended; its clear waits for a later round
    monkeypatch.setattr(uploads.backend, "atomic", atomic)
    written = _mark(uploads, uid)
    for _ in range(3):
        clock.now += 15
        uploads.renew()
        assert _mark(uploads, uid) == written
    uploads.unmark()
    assert "receiving" not in _mark(uploads, uid) and not uploads._leased


def test_an_address_check_five_mark_carries_a_lease_and_lapses_with_it_unadmitted(home, clock):
    uploads = _leasing(home())
    uid = uploads.open(ALICE, scope=PLACE, **SHAPE)["id"]
    until = clock.now + 1800
    marked = uploads.mark(ALICE, uid, SHAPE["size"], SHAPE["sha256"], until)
    assert _mark(uploads, uid) == {"by": marked.name, "until": until, "admitted": False,
                                   "lease": clock.now + LEASE}
    clock.now += LEASE - 1
    assert uploads.mark(ALICE, uid, SHAPE["size"], SHAPE["sha256"], until) is None
    assert uploads.admit(ALICE, uid) == "receiving"
    clock.now += 1
    assert uploads.admit(ALICE, uid, marked) is None  # its own mark lapsed: cleared
    again = uploads.mark(ALICE, uid, SHAPE["size"], SHAPE["sha256"], until)
    assert isinstance(again, Admission)
    taken = uploads.admit(ALICE, uid, again)  # its admission writes a lease of its own
    assert _mark(uploads, uid) == {"by": again.name, "until": until, "admitted": True,
                                   "lease": clock.now + LEASE} and taken.name == again.name


def test_a_lease_is_written_no_later_than_its_cut_off_and_kept_in_memory_only_once_written(
        home, clock):
    uploads = _leasing(home())
    uid, other = (uploads.open(t, scope=PLACE, **SHAPE)["id"] for t in (ALICE, TERMINAL))
    marked = uploads.mark(ALICE, uid, SHAPE["size"], SHAPE["sha256"], clock.now + 30)
    assert _mark(uploads, uid)["lease"] == clock.now + 30 and uploads.leased(marked.name)
    with pytest.raises(RuntimeError), uploads.backend.atomic():
        assert isinstance(uploads.admit(TERMINAL, other), Admission)
        raise RuntimeError("the block rolls back")
    assert "receiving" not in _mark(uploads, other) and list(uploads._leased) == [marked.name]
    uploads.unmark(uid, marked.name)
    uploads._renewed({marked.name: (uid, clock.now + LEASE, clock.now + 30)}, [])
    assert not uploads._leased  # a name cleared while its renewal ran stays cleared


def test_a_mark_written_with_no_lease_counts_until_its_cut_off_beside_one_that_lapsed(
        home, clock):
    uploads = _leasing(home())
    leased = _admit(uploads, ALICE)
    uid = uploads.open(TERMINAL, scope=PLACE, **SHAPE)["id"]
    until = clock.now + TRANSFER_CUTOFF_SECONDS
    uploads.backend.put_upload({**uploads.backend.get_upload(uid), "receiving": {
        "by": ulid(), "until": until, "admitted": True}})  # as a door with no leases writes it
    assert "lease" in _mark(uploads, leased.record["id"])
    clock.now += LEASE + 1
    assert _admit(uploads, TERMINAL) == "too_many_transfers"  # its opener's one, still read
    assert isinstance(_admit(uploads, ALICE), Admission)  # the lapsed lease freed hers
    clock.now = until - 1
    assert _admit(uploads, TERMINAL) == "too_many_transfers"
    clock.now = until
    assert isinstance(_admit(uploads, TERMINAL), Admission)


def test_the_sweep_leaves_a_copy_whose_lease_lapsed_until_its_cut_off_and_a_minute(home, clock):
    one, two = _leasing(home()), home().uploads
    taken = _admit(one, ALICE)
    one.stage(DATA, taken.record, taken.name)
    clock.now += LEASE + 1
    assert isinstance(_admit(two, ALICE), Admission)  # its read is freed
    assert two.sweep() == 0 and two.blobs._own_names() == [taken.name]
    clock.now = taken.until + SWEEP_GRACE_SECONDS - 0.1
    assert two.sweep() == 0 and two.blobs._own_names() == [taken.name]
    clock.now = taken.until + SWEEP_GRACE_SECONDS
    assert two.sweep() == 1 and two.blobs._own_names() == []


# -- at the door --------------------------------------------------------------------------------
def test_a_door_whose_lease_is_not_renewed_stops_reading_a_body_before_it_lapses(
        home, clock, monkeypatch):
    c = home()
    monkeypatch.setattr(door, "RECEIVE_WAIT_SECONDS", 0.01)
    app = create_app(c)
    assert getattr(c.uploads, "lease_seconds", None) == LEASE  # the door turns leases on
    assert (getattr(store, "LEASE_SECONDS", None), getattr(store, "LEASE_MARGIN_SECONDS", None)
            ) == (LEASE, MARGIN)
    uid = c.uploads.open(c.owner, scope=c.nodes.user_root(), **SHAPE)["id"]
    body = Body({"type": "http.request", "body": DATA[:1], "more_body": True})
    written = clock.now  # with no lifespan the app runs no closer: nothing renews

    async def run():
        task = asyncio.ensure_future(_put(c, uid, f"Bearer {c.owner.secret}", body, app))
        try:
            while body.calls < 2 and not task.done():
                await asyncio.sleep(0.01)
            assert _mark(c.uploads, uid).get("lease") == written + LEASE
            clock.now = written + LEASE - MARGIN - 0.5
            await asyncio.sleep(0.1)
            assert not task.done()  # still read, short of the margin
            clock.now = written + LEASE - MARGIN + 0.5
            done, _ = await asyncio.wait({task}, timeout=3)
            assert task in done
            return task.result()
        finally:
            task.cancel()
    assert asyncio.run(run()) == (400, b'{"error":"invalid_request"}')
    assert _reasons(c)[-1] == "stalled" and body.calls == 2
    assert "receiving" not in _mark(c.uploads, uid) and c.blobs._own_names() == []


def test_a_slow_body_whose_lease_is_renewed_every_15_seconds_is_read_past_two_minutes(
        home, clock, monkeypatch):
    c = home()
    monkeypatch.setattr(door, "RECEIVE_WAIT_SECONDS", 0.01)
    app, body = create_app(c), Fed()
    uid = c.uploads.open(c.owner, scope=c.nodes.user_root(), **SHAPE)["id"]

    async def run():
        task = asyncio.ensure_future(_put(c, uid, f"Bearer {c.owner.secret}", body, app))
        try:
            await body.queue.put({"type": "http.request", "body": DATA[:4], "more_body": True})
            while body.calls < 2 and not task.done():
                await asyncio.sleep(0.01)
            for _ in range(10):  # 150 seconds, as the closer renews
                clock.now += 15
                c.uploads.renew()
                await asyncio.sleep(0.03)
                assert not task.done()
                assert _mark(c.uploads, uid)["lease"] == clock.now + LEASE
            await body.queue.put({"type": "http.request", "body": DATA[4:]})
            return await asyncio.wait_for(task, 5)
        finally:
            task.cancel()
    assert asyncio.run(run()) == (200, b'{"upload":"%s","sha256":"%s"}' % (
        uid.encode(), SHAPE["sha256"].encode()))
    assert _reasons(c)[-1] == "staged" and "receiving" not in _mark(c.uploads, uid)
    assert not c.uploads._leased


def test_the_closer_goes_on_renewing_and_clearing_after_a_round_that_raised(
        home, monkeypatch, caplog):
    c = home()
    monkeypatch.setattr(door, "CLOSE_EVERY_SECONDS", 0.01)
    app, calls = create_app(c), {"renew": 0, "unmark": 0}

    def failing_once(step):
        def run(*args, **kw):
            calls[step] += 1
            if calls[step] == 1:
                raise RuntimeError(f"{step} detail not for the log")
        return run
    for step in calls:
        monkeypatch.setattr(c.uploads, step, failing_once(step), raising=False)

    async def run():
        told, said = asyncio.Queue(), asyncio.Queue()
        await told.put({"type": "lifespan.startup"})
        life = asyncio.ensure_future(app({"type": "lifespan", "asgi": {"version": "3.0"}},
                                         told.get, said.put))
        assert (await said.get())["type"] == "lifespan.startup.complete"
        for _ in range(300):
            if min(calls.values()) >= 3:
                break
            await asyncio.sleep(0.01)
        await told.put({"type": "lifespan.shutdown"})
        assert (await asyncio.wait_for(said.get(), 10))["type"] == "lifespan.shutdown.complete"
        await life
    with caplog.at_level(logging.WARNING):
        asyncio.run(run())
    assert min(calls.values()) >= 3  # each ran again after its first round raised
    for said in ("leases were not renewed", "marks were not cleared"):
        assert f"{said} this round (RuntimeError)" in caplog.text
    assert "detail" not in caplog.text
