# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 2 on every backend: each transfer is admitted, in one step, before its body
is read. Counting it, its opener reads one body, its person two, and the `client` principals
serving that person one between them; a read is the transfer's receiving mark, freed when the
mark is cleared or lapses. Each container here is a connection of its own to one store, as a
process is. The door is driven through its ASGI app, with a `receive` and a clock the test owns."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import random
import shutil
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from egzos._ids import ulid
from egzos._types import StorageBusy
from egzos.api import app as door
from egzos.api.app import create_app
from egzos.api.throttle import Throttle
from egzos.binding import HomeBinding
from egzos.container import OWNER, Container
from egzos.identity import Jwks, principal_id
from egzos.model import Node, Token
from egzos.store.blobs import put_url
from egzos.store.uploads import (
    MAX_HELD,
    SWEEP_GRACE_SECONDS,
    TRANSFER_CUTOFF_SECONDS,
    UPLOAD_TTL_SECONDS,
    Admission,
    Receiving,
)

DATA = b"a body read once admitted"
SHAPE = {"name": "n", "mime": "a/b", "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}
ISSUER = "https://project.supabase.co/auth/v1"
PLACE = Node(id=ulid(), type="project", name="p", parent=None)
ALICE = Token(id=principal_id(None, "alice"), principal="interactive", owner="user:alice",
              client="box", capabilities=["remember"], scopes=["*"])
TERMINAL = Token(id=principal_id("t1", "alice", "terminal"), principal="interactive",
                 owner="user:alice", client="t1", capabilities=["remember"], scopes=["*"])
AGENT, OTHER = (Token(id=principal_id(a, "alice"), principal="client", owner=f"agent:{a}",
                      client=a, capabilities=["remember"], scopes=["*"]) for a in ("a1", "a2"))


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
        for token in (ALICE, TERMINAL, AGENT, OTHER):
            c.backend.put_token(token)
        return c
    return one


def _admit(uploads, token):
    return uploads.admit(token, uploads.open(token, scope=PLACE, **SHAPE)["id"])


def _marks(c) -> list:
    return [r["receiving"] for r in c.backend.list_uploads() if r.get("receiving")]


def _reasons(uploads):
    return [e["details"].get("reason") for e in uploads.ledger.tail(50)
            if e["event"] == "upload.put"]


def test_an_opener_reads_one_body_a_person_two_and_her_agents_one_between_them(home, monkeypatch):
    one, two = home().uploads, home().uploads
    assert isinstance(agent := _admit(one, AGENT), Admission)
    assert _admit(two, OTHER) == "too_many_transfers"  # her agents' one, though she has one left
    assert isinstance(_admit(two, ALICE), Admission)  # an agent never takes her last read
    assert _admit(one, ALICE) == "too_many_transfers"  # the opener's one
    assert _admit(one, TERMINAL) == "too_many_transfers"  # the person's two
    one.unmark(agent.record["id"], agent.name)
    assert isinstance(_admit(two, TERMINAL), Admission)
    assert _admit(one, OTHER) == "too_many_transfers"  # nor once she reads two
    uid, listed, every = one.open(ALICE, scope=PLACE, **SHAPE)["id"], [], one.backend.list_uploads
    monkeypatch.setattr(one.backend, "list_uploads", lambda *a, **k: listed.append(k) or every(
        *a, **k))  # a person's reads are counted from the records found marked alone
    assert one.admit(ALICE, uid) == "too_many_transfers" and listed == [{"receiving": True}]
    assert _reasons(one) == ["too_many_transfers"] * 5
    assert one.backend.get_upload(agent.record["id"]).get("receiving") is None


def test_a_live_mark_refuses_its_upload_receiving_and_a_lapsed_one_frees_its_read(home, clock):
    one, two = home().uploads, home().uploads
    first = _admit(one, ALICE)  # and its process then dies: nothing clears the mark
    assert first.until == clock.now + 1800
    uid = first.record["id"]
    copy = one.stage(DATA, first.record, first.name)
    assert two.admit(ALICE, uid) == "receiving" and _admit(two, ALICE) == "too_many_transfers"
    assert two.backend.get_upload(uid)["receiving"]["by"] == first.name
    clock.now += TRANSFER_CUTOFF_SECONDS
    again = two.admit(ALICE, uid)
    assert isinstance(again, Admission) and again.name != first.name
    # The first transfer's locked step finds its mark another's: stalled, its copy gone alone.
    assert one.commit_bytes(ALICE, uid, copy, first.name) == "stalled"
    assert one.blobs._own_names() == [] and _marks(two)[0]["by"] == again.name
    assert two.put(ALICE, uid, DATA) == "receiving"
    assert _reasons(one) == ["receiving", "too_many_transfers", "stalled", "receiving"]


@pytest.mark.parametrize("end", ["hash", "too_many_uploads", "stalled",
                                 "a failure in the locked step"])
def test_a_transfer_frees_its_read_at_every_end_of_its_locked_step(home, end, monkeypatch, clock):
    uploads, token = home().uploads, AGENT if end == "too_many_uploads" else ALICE
    for _ in range((MAX_HELD - 1) * (token is AGENT)):
        uploads.open(ALICE, scope=PLACE, **SHAPE)
    taken = _admit(uploads, token)  # a running transfer holds no slot of the sixteen
    if token is AGENT:
        uploads.open(ALICE, scope=PLACE, **SHAPE)  # her sixteenth, while its body is read
    staged = uploads.stage(DATA if end != "hash" else DATA[::-1], taken.record, taken.name)
    clock.now += TRANSFER_CUTOFF_SECONDS * (end == "stalled")  # its own mark lapses meanwhile
    if end != "a failure in the locked step":
        assert uploads.commit_bytes(token, taken.record["id"], staged, taken.name) == end
    else:
        monkeypatch.setattr(uploads.blobs, "settle", lambda name, sha: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            uploads.commit_bytes(token, taken.record["id"], staged, taken.name)
    record = uploads.backend.get_upload(taken.record["id"])
    assert "receiving" not in record and not record["staged"] and uploads.blobs._own_names() == []
    again = uploads.admit(token, record["id"])  # counted again at its admission: the sixteen
    assert (again if isinstance(again, str) else "admitted") == (
        "too_many_uploads" if token is AGENT else "admitted")


@pytest.mark.parametrize("then", ["its next admission", "the door's closer",
                                  "another transfer's locked step", "another transfer's cut-off"])
def test_a_locked_step_answered_busy_frees_its_read_and_the_bytes_stage(home, brief_lock, then):
    one, two = home().uploads, home().uploads
    taken, other = _admit(one, ALICE), _admit(one, TERMINAL)
    staged = one.stage(DATA, taken.record, taken.name)
    with two.backend.atomic():
        with pytest.raises(StorageBusy):  # and its clear apart is busy too
            one.commit_bytes(ALICE, taken.record["id"], staged, taken.name)
        one.unmark()  # the door's closer, while the lock is still held
    assert taken.name in [m["by"] for m in _marks(two)] and one.blobs._own_names() == []
    ends = {"the door's closer": one.unmark,
            "another transfer's locked step": lambda: one.commit_bytes(
                TERMINAL, other.record["id"], None, other.name),
            "another transfer's cut-off": lambda: one.cut(TERMINAL, other.record["id"], other.name)}
    if then in ends:
        ends[then]()
        assert taken.name not in [m["by"] for m in _marks(two)]
    assert one.put(ALICE, taken.record["id"], DATA) == "staged"
    assert [m["by"] for m in _marks(two)] == [other.name] * (then in ("its next admission",
                                                                      "the door's closer"))
    assert _reasons(two) == {"another transfer's locked step": ["length"],  # the busy step: none
                             "another transfer's cut-off": ["stalled"]}.get(then, []) + [None]


def test_the_doors_closer_frees_a_read_whose_clear_was_busy(home, brief_lock, monkeypatch):
    c, other = home(), home()
    taken = _admit(c.uploads, c.owner)
    with other.backend.atomic():
        c.uploads.unmark(taken.record["id"], taken.name)  # busy: it lapses, or the closer clears
    assert _marks(c)
    monkeypatch.setattr("egzos.api.app.CLOSE_EVERY_SECONDS", 0.01)
    with TestClient(create_app(c)):  # the door running, with nothing asked of it
        for _ in range(500):
            if _marks(other):  # read on a connection of its own
                time.sleep(0.01)
    assert _marks(other) == []


def test_a_transfer_frees_its_read_at_already_and_when_its_upload_is_gone_meanwhile(home):
    uploads = home().uploads
    uid = uploads.open(ALICE, scope=PLACE, **SHAPE)["id"]
    assert [uploads.put(ALICE, uid, DATA) for _ in range(3)] == ["staged", "already", "already"]
    taken = _admit(uploads, ALICE)
    staged = uploads.stage(DATA, taken.record, taken.name)
    assert uploads.discard(ALICE, taken.record["id"], admin=False)
    assert uploads.commit_bytes(ALICE, taken.record["id"], staged, taken.name) is None
    assert _marks(uploads) == [] and uploads.blobs._own_names() == []
    assert isinstance(_admit(uploads, ALICE), Admission)


def test_a_mark_not_yet_admitted_refuses_its_upload_receiving_and_holds_no_read(home, clock):
    uploads = home().uploads
    uid = uploads.open(ALICE, scope=PLACE, **SHAPE)["id"]
    uploads.backend.put_upload({**uploads.backend.get_upload(uid), "receiving": {
        "by": ulid(), "until": clock.now + 60, "admitted": False}})
    assert uploads.admit(ALICE, uid) == "receiving"
    assert isinstance(_admit(uploads, ALICE), Admission)


def test_the_open_time_sweep_deletes_a_transfers_copy_once_no_live_mark_names_it(home, clock):
    uploads = home().uploads
    taken = _admit(uploads, ALICE)
    marked = uploads.stage(DATA, taken.record, taken.name).name
    record = uploads.open(TERMINAL, scope=PLACE, **SHAPE)
    unnamed = uploads.stage(DATA, record).name  # a transfer that set no mark
    assert uploads.sweep() == 0 and sorted(uploads.blobs._own_names()) == sorted([marked, unnamed])
    clock.now += TRANSFER_CUTOFF_SECONDS  # the mark lapses, on a clock that may run ahead
    assert uploads.sweep() == 0 and len(uploads.blobs._own_names()) == 2
    clock.now += SWEEP_GRACE_SECONDS  # and a minute more: no transfer runs under it
    assert uploads.sweep() == 1 and uploads.blobs._own_names() == [unnamed]
    clock.now += UPLOAD_TTL_SECONDS - TRANSFER_CUTOFF_SECONDS - SWEEP_GRACE_SECONDS
    assert uploads.sweep() == 1 and uploads.blobs._own_names() == []


def test_the_open_time_sweep_ends_an_unfinished_upload_by_its_names_rule(home, clock, monkeypatch):
    """An object store's unfinished upload of a transfer's copy is its name's: one a live mark
    names stays, one a lapsed mark names, or one whose name is older than an upload's hour, ends;
    a key that is no transfer's own name is never asked to end."""
    uploads = home().uploads
    taken = _admit(uploads, ALICE)
    lapsed = ulid(int(clock.now * 1000))
    record = uploads.open(TERMINAL, scope=PLACE, **SHAPE)
    uploads.backend.put_upload({**uploads.backend.get_upload(record["id"]), "receiving": {
        "by": lapsed, "until": clock.now - SWEEP_GRACE_SECONDS - 1, "admitted": True}})
    old, young = ulid(int((clock.now - UPLOAD_TTL_SECONDS - 1) * 1000)), ulid(int(clock.now * 1000))
    listed = [(taken.name, "live"), (lapsed, "lapsed"), (old, "old"), (young, "young"),
              ("staging/" + old, "foreign"), ("0" * 25, "short")]
    ended = []
    monkeypatch.setattr(uploads.blobs, "_own_uploads", lambda until: list(listed), raising=False)
    monkeypatch.setattr(uploads.blobs, "_end_upload",
                        lambda name, upload_id, until: ended.append(upload_id) or True,
                        raising=False)
    assert uploads.sweep() == 2 and sorted(ended) == ["lapsed", "old"]


@pytest.mark.parametrize("meanwhile", ["renewed", "still lapsed", "busy", "live all along"])
def test_the_sweep_ends_nothing_on_marks_read_with_no_lock(home, clock, monkeypatch, meanwhile):
    """With nothing staged, the sweep's first look at the marks takes no lock. What that look
    calls stale is ended only on a second read under the lock, which waits for a renewal still
    being written: a mark renewed in between spares its upload, a lock not taken in time ends
    nothing, and where nothing looks stale the lock is never taken."""
    uploads = home().uploads
    name = ulid(int(clock.now * 1000))
    record = uploads.open(TERMINAL, scope=PLACE, **SHAPE)

    def mark(until: float) -> None:
        uploads.backend.put_upload({**uploads.backend.get_upload(record["id"]), "receiving": {
            "by": name, "until": until, "admitted": True}})

    mark(clock.now + 60 if meanwhile == "live all along" else clock.now - SWEEP_GRACE_SECONDS - 1)
    ended: list[str] = []
    looks: list[bool] = []  # each look at the marks: whether the lock was held for it
    atomic, marks, held = uploads.backend.atomic, uploads._marks, [0]

    @contextlib.contextmanager
    def counted():
        if meanwhile == "busy" and looks:
            raise StorageBusy("a writer holds the lock past its bound")
        with atomic():
            held[0] += 1
            try:
                yield
            finally:
                held[0] -= 1

    def look():
        looks.append(held[0] > 0)
        found = marks()
        if len(looks) == 1 and meanwhile == "renewed":
            mark(clock.now + 60)  # the renewal that was being written lands before the lock is had
        return found

    monkeypatch.setattr(uploads.backend, "atomic", counted)
    monkeypatch.setattr(uploads, "_marks", look)
    monkeypatch.setattr(uploads.blobs, "_own_uploads", lambda until: [(name, "u")], raising=False)
    monkeypatch.setattr(uploads.blobs, "_end_upload",
                        lambda name, upload_id, until: ended.append(upload_id) or True,
                        raising=False)
    assert uploads.sweep() == (1 if meanwhile == "still lapsed" else 0)
    assert ended == (["u"] if meanwhile == "still lapsed" else [])
    assert looks == {"renewed": [False, True], "still lapsed": [False, True], "busy": [False],
                     "live all along": [False]}[meanwhile]


def test_one_open_time_sweep_ends_a_bounded_number_of_unfinished_uploads_past_its_block(
        home, clock, monkeypatch):
    """The store's own calls are made past the sweep's block, and one open ends at most
    `SWEEP_ENDS_MOST`; the rest go at the next open."""
    from egzos.store.uploads import SWEEP_ENDS_MOST
    uploads = home().uploads
    stamp = int((clock.now - UPLOAD_TTL_SECONDS - 1) * 1000)
    listed = [(ulid(stamp - i), str(i)) for i in range(SWEEP_ENDS_MOST + 5)]
    depth, ended, atomic = [0], [], uploads.backend.atomic

    @contextlib.contextmanager
    def counted():
        depth[0] += 1
        try:
            with atomic():
                yield
        finally:
            depth[0] -= 1

    def end(name, upload_id, until):
        ended.append((upload_id, depth[0]))
        listed.remove((name, upload_id))
        return True

    monkeypatch.setattr(uploads.backend, "atomic", counted)
    monkeypatch.setattr(uploads.blobs, "_own_uploads", lambda until: list(listed), raising=False)
    monkeypatch.setattr(uploads.blobs, "_end_upload", end, raising=False)
    assert uploads.sweep() == SWEEP_ENDS_MOST and len(listed) == 5
    assert uploads.sweep() == 5 and listed == []
    assert {inside for _, inside in ended} == {0}


def test_the_listing_and_the_ends_of_one_sweep_share_one_time(home, clock, monkeypatch):
    """The listing is given the time `SWEEP_ENDS_SECONDS` from before it, each end the same
    time, and no end starts once it has passed: a slow listing leaves the ends to the next open."""
    from egzos.store import uploads as module
    uploads = home().uploads
    stamp = int((clock.now - UPLOAD_TTL_SECONDS - 1) * 1000)
    listed = [(ulid(stamp - i), str(i)) for i in range(3)]
    now, given = [1000.0], []

    def own_uploads(until):
        given.append(("list", until))
        now[0] += 15  # the listing takes fifteen of the twenty seconds
        return list(listed)

    def end(name, upload_id, until):
        given.append(("end", until))
        now[0] += 4
        return True

    monkeypatch.setattr(module.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(uploads.blobs, "_own_uploads", own_uploads, raising=False)
    monkeypatch.setattr(uploads.blobs, "_end_upload", end, raising=False)
    deadline = 1000.0 + module.SWEEP_ENDS_SECONDS
    assert uploads.sweep() == 2  # ends at 1015 and 1019; the third, at 1023, never starts
    assert given == [("list", deadline), ("end", deadline), ("end", deadline)]


def test_the_sweep_leaves_a_transfers_copy_one_minute_past_its_mark(home, clock):
    uploads = home().uploads
    taken = _admit(uploads, ALICE)
    uploads.stage(DATA, taken.record, taken.name)
    clock.now = taken.until + 59.9  # rest.md §4.4 item 2a: a minute past its mark's time
    assert uploads.sweep() == 0 and uploads.blobs._own_names() == [taken.name]
    clock.now = taken.until + 60
    assert uploads.sweep() == 1 and uploads.blobs._own_names() == []


def test_a_puts_copy_is_written_under_its_marks_name(home, monkeypatch):
    uploads = home().uploads
    uid, seen = uploads.open(ALICE, scope=PLACE, **SHAPE)["id"], []
    stage_as = uploads.blobs.stage_as
    monkeypatch.setattr(uploads.blobs, "stage_as", lambda name, data: seen.append(
        (name, uploads.backend.get_upload(uid)["receiving"]["by"])) or stage_as(name, data))
    assert uploads.put(ALICE, uid, DATA) == "staged" and len(seen) == 1 and seen[0][0] == seen[0][1]


def _signed(c):
    """Alice signed in through the provider, and two agents registered for her (identity.md §3)."""
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = {**jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True), "kid": "k1",
           "alg": "ES256"}
    c.set_config("identity.issuer", ISSUER, token=c.owner)
    c.set_config("identity.client_id", "box", token=c.owner)
    jwks = Jwks("x", fetch=lambda url: {"keys": [jwk]})
    c.identity._jwks_for = lambda url: jwks
    c.identity.grant_user("alice", name="alice", role="contributor", scopes=["*"], actor=OWNER,
                          principal="interactive")
    for client_id in ("a1", "a2"):
        c.backend.put_agent_registration({
            "client_id": client_id, "sub": "alice", "name": client_id, "scopes": ["*"],
            "capabilities": ["fetch", "remember"], "created_at": "2026-10-23T00:00:00Z",
            "revoked": False})
    return [f"Bearer {jwt.encode({'iss': ISSUER, 'aud': 'authenticated', 'exp': int(time.time()) + 600, 'iat': int(time.time()), 'sub': 'alice', 'client_id': cid}, key, 'ES256', {'kid': 'k1'})}"  # noqa: E501
            for cid in ("box", "a1", "a2")]


def _open(c, bearer: str) -> str:
    r = TestClient(create_app(c)).post("/v1/uploads", headers={"Authorization": bearer},
                                       json={"scope": c.nodes.user_root().id, **SHAPE})
    return r.json()["upload"]


class Body:
    """An ASGI `receive`: `messages` in turn, then nothing ever; `calls` counts what was read."""

    def __init__(self, *messages):
        self.messages, self.calls = list(messages), 0

    async def __call__(self):
        self.calls += 1
        if not self.messages:
            await asyncio.Event().wait()
        return self.messages.pop(0)


def _put(c, uid: str, bearer: str, body: Body, app=None):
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


# -- at the door --------------------------------------------------------------------------------
def test_many_puts_at_once_read_at_most_two_bodies_for_one_person_and_the_rest_read_nothing(
        home, monkeypatch):
    counted = []  # a refusal at admission counts in no bucket
    for name in ("count", "count_token"):
        monkeypatch.setattr(Throttle, name, lambda self, *a, **k: counted.append(a))
    bearers = _signed(c := home())
    puts = [(b, Body(), _open(c, b)) for b in bearers for _ in range(3)]  # alice, and her agents
    puts[1] = (bearers[0], puts[1][1], puts[0][2])  # one of hers to an upload another PUT reads

    async def run():
        tasks = [asyncio.ensure_future(_put(c, uid, b, body)) for b, body, uid in puts]
        for _ in range(500):  # until the seven refused have answered
            if sum(t.done() for t in tasks) < 7:
                await asyncio.sleep(0.01)
        held = [t for t in tasks if not t.done()]
        for task in held:
            task.cancel()  # their clients go away
        await asyncio.wait(held)
        return sorted(t.result() for t in tasks if not t.cancelled()), len(held)

    answers, held = asyncio.run(run())
    assert held == 2 and answers == [(400, b'{"error":"invalid_request"}')] + [
        (429, b'{"error":"too_many_transfers"}')] * 6
    read = [b for b, body, _ in puts if body.calls]
    assert len(read) == 2 and read[0] == bearers[0] and read[1] != bearers[0]
    assert sorted(_reasons(c.uploads)) == ["receiving"] + ["too_many_transfers"] * 6
    assert _marks(c) == [] and counted == []


@pytest.mark.parametrize("end", ["staged", "disconnect", "cut-off", "a failed write", "too long",
                                 "cut-off, discarded"])
def test_a_transfer_at_the_door_frees_its_read_at_every_end(home, end, monkeypatch):
    c = home()
    bearer, root = f"Bearer {c.owner.secret}", c.nodes.user_root()
    part = {"type": "http.request", "body": DATA[:4], "more_body": True}
    body = {"staged": Body({"type": "http.request", "body": DATA}),
            "disconnect": Body(part, {"type": "http.disconnect"}), "cut-off": Body(part),
            "a failed write": Body({"type": "http.request", "body": DATA}),
            "too long": Body({"type": "http.request", "body": DATA + b"x", "more_body": True}),
            "cut-off, discarded": Body(part)}[end]
    monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    named, receive = [], c.blobs._receive  # its copy is written under its mark's name

    def write(name, size):
        named.append((name, _marks(c)[0]["by"]))
        return receive(name, size) if end != "a failed write" else 1 / 0
    monkeypatch.setattr(c.blobs, "_receive", write)

    async def run():
        uid = c.uploads.open(c.owner, scope=root, **SHAPE)["id"]
        first = asyncio.ensure_future(_put(c, uid, bearer, body))
        while end.startswith("cut-off") and body.calls < 2 and not first.done():
            await asyncio.sleep(0.01)
        if end == "cut-off, discarded":
            assert c.uploads.discard(c.owner, uid, admin=False)
        cut = c.uploads.clock.now + TRANSFER_CUTOFF_SECONDS * end.startswith("cut-off")
        while c.uploads.clock.now < cut:  # its lease renewed every 15 seconds, as the closer does
            c.uploads.clock.now = min(c.uploads.clock.now + 15, cut)
            c.uploads.renew()
        return await asyncio.wait_for(first, 5)  # a hang is a failure

    status = asyncio.run(run())[0]
    put = [e["details"] for e in c.ledger.tail(5) if e["event"] == "upload.put"]
    assert (status, put[-1].get("reason", put[-1]["outcome"]) if put else None) == {
        "staged": (200, "staged"), "disconnect": (400, "length"), "cut-off": (400, "stalled"),
        "a failed write": (500, None), "too long": (400, "length"),
        "cut-off, discarded": (404, None)}[end]
    assert body.calls == 1 + (end == "disconnect" or end.startswith("cut-off"))  # none past `size`
    assert all(a == b for a, b in named) and len(named) == (end in ("staged", "a failed write"))
    assert _marks(c) == [] and c.blobs._own_names() == []
    monkeypatch.undo()
    again = c.uploads.open(c.owner, scope=root, **SHAPE)["id"]
    r = TestClient(create_app(c)).put(f"/v1/uploads/{again}", content=DATA,
                                      headers={"Authorization": bearer})
    assert r.status_code == 200  # the opener's one read is free again


def test_a_bodys_hashing_and_writing_wait_behind_no_other_part_of_the_program(home):
    c = home()
    uid = c.uploads.open(c.owner, scope=c.nodes.user_root(), **SHAPE)["id"]

    async def run():
        loop, held = asyncio.get_running_loop(), threading.Event()
        loop.set_default_executor(ThreadPoolExecutor(1))
        busy = loop.run_in_executor(None, held.wait)  # the program's shared workers, all taken
        try:
            return await asyncio.wait_for(_put(c, uid, f"Bearer {c.owner.secret}", Body(
                {"type": "http.request", "body": DATA})), 5)
        finally:
            held.set()
            await busy
    assert asyncio.run(run()) == (200, b'{"upload":"%s","sha256":"%s"}' % (
        uid.encode(), SHAPE["sha256"].encode()))


def test_bodies_are_hashed_and_written_on_two_workers_of_each_run_of_the_door(home, monkeypatch):
    c, made, ran = home(), [], []
    pool, take = door.ThreadPoolExecutor, Receiving.take
    monkeypatch.setattr(door, "ThreadPoolExecutor", lambda n, **k: made.append(
        (n, p := pool(n, **k))) or p)
    monkeypatch.setattr(Receiving, "take", lambda self, piece: ran.append(
        threading.current_thread().name) or take(self, piece))
    app, bearer = create_app(c), {"Authorization": f"Bearer {c.owner.secret}"}
    for _ in range(2):  # the same door, run twice in one program
        uid = c.uploads.open(c.owner, scope=c.nodes.user_root(), **SHAPE)["id"]
        with TestClient(app) as client:
            assert client.put(f"/v1/uploads/{uid}", content=DATA, headers=bearer).status_code == 200
        assert _marks(c) == []
    assert [n for n, _ in made] == [2, 2, 2] and len(ran) == 2
    assert all(name.startswith("stage") for name in ran)
    for _, ended in made[:2]:  # each run's workers end with it
        with pytest.raises(RuntimeError):
            ended.submit(int)
    uid = c.uploads.open(c.owner, scope=c.nodes.user_root(), **SHAPE)["id"]
    made[-1][1].shutdown()  # a body no worker takes frees its read
    r = TestClient(app, raise_server_exceptions=False).put(
        f"/v1/uploads/{uid}", content=DATA, headers=bearer)
    assert r.status_code == 500 and _marks(c) == []


def test_a_door_that_stops_while_a_body_stages_frees_its_read_first(home, monkeypatch):
    c, writing, go = home(), threading.Event(), threading.Event()
    uid = c.uploads.open(c.owner, scope=c.nodes.user_root(), **SHAPE)["id"]
    receive, app = c.blobs._receive, create_app(c)
    monkeypatch.setattr(c.blobs, "_receive", lambda name, size: _Watched(receive(name, size), (
        lambda what, n: (writing.set(), go.wait(5)) if what == "write" else None)))

    async def run():
        told, said = asyncio.Queue(), asyncio.Queue()
        await told.put({"type": "lifespan.startup"})
        life = asyncio.ensure_future(app({"type": "lifespan", "asgi": {"version": "3.0"}},
                                         told.get, said.put))
        assert (await said.get())["type"] == "lifespan.startup.complete"
        put = asyncio.ensure_future(_put(c, uid, f"Bearer {c.owner.secret}", Body(
            {"type": "http.request", "body": DATA}), app))
        while not writing.is_set() and not put.done():
            await asyncio.sleep(0.01)
        put.cancel()  # the server's own end cuts the request while its body is written
        await asyncio.wait([put])
        await told.put({"type": "lifespan.shutdown"})
        asyncio.get_running_loop().call_later(0.2, go.set)
        assert (await asyncio.wait_for(said.get(), 10))["type"] == "lifespan.shutdown.complete"
        await life
    try:
        asyncio.run(run())
    finally:
        go.set()
    assert _marks(c) == [] and c.blobs._own_names() == []


def test_a_put_while_the_ending_doors_workers_shut_down_is_staged_on_the_next_runs(
        home, monkeypatch):
    c, made, go = home(), [], threading.Event()
    pool = door.ThreadPoolExecutor
    monkeypatch.setattr(door, "ThreadPoolExecutor", lambda n, **k: made.append(p := pool(n, **k))
                        or p)
    app, uid = create_app(c), c.uploads.open(c.owner, scope=c.nodes.user_root(), **SHAPE)["id"]

    async def shutting(ended: ThreadPoolExecutor) -> None:
        while True:  # until the ending workers take no more
            try:
                ended.submit(int)
            except RuntimeError:
                return
            await asyncio.sleep(0.01)

    async def run():
        told, said = asyncio.Queue(), asyncio.Queue()
        await told.put({"type": "lifespan.startup"})
        life = asyncio.ensure_future(app({"type": "lifespan", "asgi": {"version": "3.0"}},
                                         told.get, said.put))
        assert (await said.get())["type"] == "lifespan.startup.complete"
        made[0].submit(go.wait, 5)  # the ending workers wait on this before they are shut
        await told.put({"type": "lifespan.shutdown"})
        await asyncio.wait_for(shutting(made[0]), 5)
        answer = await asyncio.wait_for(_put(c, uid, f"Bearer {c.owner.secret}", Body(
            {"type": "http.request", "body": DATA}), app), 5)
        go.set()
        assert (await asyncio.wait_for(said.get(), 10))["type"] == "lifespan.shutdown.complete"
        await life
        return answer
    try:
        assert asyncio.run(run())[0] == 200
    finally:
        go.set()
    assert _marks(c) == [] and len(made) == 2


def test_a_put_to_an_upload_that_is_not_the_callers_reads_no_byte_of_its_body(home):
    bearers, body = _signed(c := home()), Body()
    assert asyncio.run(asyncio.wait_for(_put(c, ulid(), bearers[0], body), 5)) == (
        404, b'{"error":"not_found"}')
    assert body.calls == 0


def test_a_receive_cut_off_leaves_no_receive_running(monkeypatch):
    monkeypatch.setattr(door, "RECEIVE_WAIT_SECONDS", 0.01)
    now = [0.0]

    async def run():
        async def receive():
            now[0] = 10.0  # the clock passes `until` while the receive waits
            await asyncio.Event().wait()
        with pytest.raises(door.Stalled):
            await door._received(receive, 5.0, lambda: now[0])
        await asyncio.sleep(0)
        return [t for t in asyncio.all_tasks() if t is not asyncio.current_task() and not t.done()]
    assert asyncio.run(run()) == []


# -- a body taken a piece at a time, at every end, on every store -------------------------------
BIG = random.Random(3).randbytes(3 * (1 << 20) + 5)  # three pieces and five bytes
TURNED = BIG[1:] + BIG[:1]  # as many bytes, another sha256
CHUNK = 1 << 16
INVALID, NOT_FOUND = b'{"error":"invalid_request"}', b'{"error":"not_found"}'


@pytest.fixture
def served(request, backend_name, blob_store_name, tmp_path, clock, monkeypatch):
    """The door's container on this test's backend and blob store, its uploads on `clock`: every
    store kind with sqlite, and with Postgres the directory store and a named object store, since
    a transfer's record is written the same whichever kind of store holds its copy."""
    if backend_name == "postgres" and blob_store_name not in ("fs", "opendal-s3"):
        pytest.skip("with Postgres: the directory store and a named object store")
    make_backend, blobs = (request.getfixturevalue(n) for n in ("make_backend", "blobs"))
    monkeypatch.setattr(HomeBinding, "open", lambda self: (make_backend(), blobs))
    c = Container(tmp_path)
    c.owner, c.uploads.clock = c.init(), clock
    c.agent = c.auth.mint(principal="client", owner="bot", client="probe", role="contributor",
                          scopes=["*"], actor=OWNER, by_principal="interactive")
    yield c
    c.close()
    shutil.rmtree(tmp_path, ignore_errors=True)


def _parts(data: bytes, more: bool = False) -> list[dict]:
    return [{"type": "http.request", "body": data[at:at + CHUNK], "more_body":
             more or at + CHUNK < len(data)} for at in range(0, len(data), CHUNK)] or [
        {"type": "http.request", "body": b""}]


class _Watched:
    """A copy's writer that tells `act` of each write, before and after, its close and drop."""

    def __init__(self, copy, act):
        self.copy, self.act, self.writes = copy, act, 0

    def write(self, piece):
        self.writes += 1
        self.act("write", self.writes)
        self.copy.write(piece)
        self.act("written", self.writes)

    def close(self):
        self.act("close", 0)
        kept = self.copy.close()
        self.act("closed", 0)
        return kept

    def drop(self):
        self.act("drop", 0)
        self.copy.drop()
        self.act("dropped", 0)


ENDS = ["match", "hash", "gone after 2 MiB", "declared over size", "longer than declared",
        "discarded", "cut-off", "lease lapsed", "cancelled mid-piece", "take raises",
        "done raises", "0 bytes", "cancelled between pieces", "cancelled at done",
        "cancelled at a stalled end's drop"]


@pytest.mark.parametrize("end", ENDS)
@pytest.mark.parametrize("who", ["person", "agent"])
@pytest.mark.parametrize("route", ["bearer", "address"])
def test_a_body_taken_a_piece_at_a_time_leaves_a_copy_at_a_match_alone(served, route, who, end,
                                                                        monkeypatch):
    c, writing, go, lapsed = served, threading.Event(), threading.Event(), []
    token, data = (c.owner if who == "person" else c.agent), b"" if end == "0 bytes" else BIG
    shape = {**SHAPE, "size": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    uid = c.uploads.open(token, scope=c.nodes.user_root(), **shape)["id"]
    monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    monkeypatch.setattr(c.uploads, "leased", lambda name: not lapsed)
    sent = {"hash": TURNED, "longer than declared": BIG + b"x"}.get(end, data)
    stall = end in ("discarded", "cut-off", "lease lapsed", "cancelled between pieces",
                    "cancelled at a stalled end's drop")
    hold = {"cancelled mid-piece": ("write", 2), "cancelled at done": ("close", 0),
            "cancelled at a stalled end's drop": ("drop", 0)}.get(end)
    body = Body(*_parts(sent[:2 << 20], True)) if stall else Body(*_parts(sent[:2 << 20]) + [
        {"type": "http.disconnect"}]) if end == "gone after 2 MiB" else Body(*_parts(sent))
    named, receive, seen, on, parts = [], c.blobs._receive, [], [], len(body.messages)

    def act(what, n):
        seen.append((what, n))
        if what == "drop":  # a stage worker's, never the loop's: it waits on the copy's lock
            on.append(threading.current_thread().name)
        if (what, n) == hold:
            writing.set()
            go.wait(5)
        if (end, what, n) in (("take raises", "write", 2), ("done raises", "close", 0)):
            raise ZeroDivisionError
    monkeypatch.setattr(c.blobs, "_receive", lambda name, size: named.append(
        (name, _marks(c)[0]["by"])) or _Watched(receive(name, size), act))
    unmark = c.uploads.unmark
    monkeypatch.setattr(c.uploads, "unmark", lambda *a: seen.append(("unmark", 0)) or unmark(*a))
    if route == "bearer":
        path, query = f"/v1/uploads/{uid}", b""
        headers = [(b"authorization", f"Bearer {token.secret}".encode())]
    else:
        url = urlsplit(put_url("http://x", c.trust.address(c.backend.get_upload(uid), token)))
        path, query, headers = url.path, url.query.encode(), []
    length = len(data) + (end == "declared over size")
    scope = {"type": "http", "method": "PUT", "path": path, "query_string": query,
             "headers": [*headers, (b"content-length", str(length).encode())]}
    app, out = create_app(c), []

    async def send(message):
        out.append(message)

    async def run():
        task = asyncio.ensure_future(app(scope, body, send))
        while stall and body.calls <= parts and not task.done():
            await asyncio.sleep(0.01)  # every part read and taken, and the next awaited
        began = time.monotonic()
        if end == "discarded":
            assert c.uploads.discard(token, uid, admin=False)
        elif end == "lease lapsed":
            lapsed.append(1)
        elif end in ("cut-off", "cancelled at a stalled end's drop"):
            c.uploads.clock.now = c.backend.get_upload(uid)["receiving"]["until"]
        if end.startswith("cancelled"):
            assert hold is None or await asyncio.to_thread(writing.wait, 5)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            if hold:  # never deleted under its write or close, its read freed only after
                assert _marks(c) and (("drop", 0) in seen) == (hold == ("drop", 0))
            go.set()
        with contextlib.suppress(ZeroDivisionError, asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        assert end != "discarded" or time.monotonic() - began < 1  # within a second
        for _ in range(500):  # a cancelled transfer's copy and read are freed once dropped
            if c.blobs._own_names() or _marks(c):
                await asyncio.sleep(0.01)

    asyncio.run(run())
    status = (out[0]["status"], b"".join(m.get("body", b"") for m in out[1:])) if out else None
    put = [e["details"] for e in c.ledger.tail(5) if e["event"] == "upload.put"]
    stored = (200, b'{"upload":"%s","sha256":"%s"}' % (uid.encode(), shape["sha256"].encode()))
    assert (status if end not in ("take raises", "done raises") else status[0],
            put[-1].get("reason", put[-1]["outcome"]) if put else None) == {
        "match": (stored, "staged"), "0 bytes": (stored, "staged"),
        "hash": ((400, INVALID), "hash"), "gone after 2 MiB": ((400, INVALID), "length"),
        "declared over size": ((400, INVALID), "length"),
        "longer than declared": ((400, INVALID), "length"), "discarded": ((404, NOT_FOUND), None),
        "cut-off": ((400, INVALID), "stalled"), "lease lapsed": ((400, INVALID), "stalled"),
        "cancelled mid-piece": (None, None), "cancelled between pieces": (None, None),
        "cancelled at done": (None, None), "cancelled at a stalled end's drop": (None, None),
        "take raises": (500, None),
        "done raises": (500, None)}[end]
    assert all(a == b for a, b in named) and len(named) == (end != "declared over size")
    assert all(name.startswith("stage") for name in on) and len(on) == (end not in (
        "match", "0 bytes", "declared over size"))
    if hold and hold != ("drop", 0):
        assert seen.index(("written", 2) if hold[0] == "write" else ("closed", 0)) < seen.index(
            ("drop", 0))
    if end.startswith("cancelled"):
        assert seen.index(("dropped", 0)) < seen.index(("unmark", 0))
    assert body.calls == 0 if end == "declared over size" else body.calls > 0
    assert _marks(c) == [] and c.blobs._own_names() == [] and not c.uploads.dropped
    assert c.blobs._staged_names() == ([shape["sha256"]] if status == stored else [])
    monkeypatch.undo()
    small = c.uploads.open(token, scope=c.nodes.user_root(), **SHAPE)["id"]
    r = TestClient(create_app(c)).put(f"/v1/uploads/{small}", content=DATA,
                                      headers={"Authorization": f"Bearer {token.secret}"})
    assert r.status_code == 200  # the read is free again at once
    if put and put[-1].get("reason") != "stalled":  # the same entry and record as bytes whole
        twin = c.uploads.open(token, scope=c.nodes.user_root(), **shape)["id"]
        whole = sent if put[-1].get("reason") != "length" else None
        c.uploads.put(token, twin, whole)
        again = [e["details"] for e in c.ledger.tail(5) if e["event"] == "upload.put"][-1]
        assert {**put[-1], "subject": 0} == {**again, "subject": 0}
        assert [{k: v for k, v in c.backend.get_upload(u).items() if k not in (
            "id", "opened_at", "expires_at")} for u in (uid, twin)] == [{**{
                k: v for k, v in c.backend.get_upload(twin).items() if k not in (
                    "id", "opened_at", "expires_at")}}] * 2
