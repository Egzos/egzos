# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 2 on every backend: each transfer is admitted, in one step, before its body
is read. Counting it, its opener reads one body, its person two, and the `client` principals
serving that person one between them; a read is the transfer's receiving mark, freed when the
mark is cleared or lapses. Each container here is a connection of its own to one store, as a
process is. The door is driven through its ASGI app, with a `receive` and a clock the test owns."""

from __future__ import annotations

import asyncio
import hashlib
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from egzos._ids import ulid
from egzos._types import StorageBusy
from egzos.api.app import create_app
from egzos.binding import HomeBinding
from egzos.container import OWNER, Container
from egzos.identity import Jwks, principal_id
from egzos.model import Node, Token
from egzos.store.uploads import MAX_HELD, TRANSFER_CUTOFF_SECONDS, UPLOAD_TTL_SECONDS, Admission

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
        return c
    return one


def _admit(uploads, token):
    return uploads.admit(token, uploads.open(token, scope=PLACE, **SHAPE)["id"])


def _marks(c) -> list:
    return [r["receiving"] for r in c.backend.list_uploads() if r.get("receiving")]


def _reasons(uploads):
    return [e["details"].get("reason") for e in uploads.ledger.tail(50)
            if e["event"] == "upload.put"]


def test_an_opener_reads_one_body_a_person_two_and_her_agents_one_between_them(home):
    one, two = home().uploads, home().uploads
    assert isinstance(agent := _admit(one, AGENT), Admission)
    assert _admit(two, OTHER) == "too_many_transfers"  # her agents' one, though she has one left
    assert isinstance(_admit(two, ALICE), Admission)  # an agent never takes her last read
    assert _admit(one, ALICE) == "too_many_transfers"  # the opener's one
    assert _admit(one, TERMINAL) == "too_many_transfers"  # the person's two
    one.unmark(agent.record["id"], agent.name)
    assert isinstance(_admit(two, TERMINAL), Admission)
    assert _admit(one, OTHER) == "too_many_transfers"  # nor once she reads two
    assert _reasons(one) == ["too_many_transfers"] * 4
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
    assert one.record(ALICE, uid, copy, first.name) == "stalled"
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
        assert uploads.record(token, taken.record["id"], staged, taken.name) == end
    else:
        monkeypatch.setattr(uploads.blobs, "settle", lambda name, sha: 1 / 0)
        with pytest.raises(ZeroDivisionError):
            uploads.record(token, taken.record["id"], staged, taken.name)
    record = uploads.backend.get_upload(taken.record["id"])
    assert "receiving" not in record and not record["staged"] and uploads.blobs._own_names() == []
    again = uploads.admit(token, record["id"])  # counted again at its admission: the sixteen
    assert (again if isinstance(again, str) else "admitted") == (
        "too_many_uploads" if token is AGENT else "admitted")


@pytest.mark.parametrize("then", ["its next admission", "the door's closer"])
def test_a_locked_step_answered_busy_frees_its_read_and_the_bytes_stage(home, brief_lock, then):
    one, two = home().uploads, home().uploads
    taken = _admit(one, ALICE)
    staged = one.stage(DATA, taken.record, taken.name)
    with two.backend.atomic():
        with pytest.raises(StorageBusy):  # and its clear apart is busy too
            one.record(ALICE, taken.record["id"], staged, taken.name)
        one.unmark()  # the door's closer, while the lock is still held
    assert _marks(two) and one.blobs._own_names() == []
    if then == "the door's closer":
        one.unmark()
        assert _marks(two) == []
    assert one.put(ALICE, taken.record["id"], DATA) == "staged" and _marks(two) == []
    assert _reasons(two) == [None]  # one entry, `staged`: the busy step appended nothing


def test_the_open_time_sweep_deletes_a_transfers_copy_once_no_live_mark_names_it(home, clock):
    uploads = home().uploads
    taken = _admit(uploads, ALICE)
    marked = uploads.stage(DATA, taken.record, taken.name).name
    record = uploads.open(TERMINAL, scope=PLACE, **SHAPE)
    unnamed = uploads.stage(DATA, record).name  # a transfer that set no mark
    assert uploads.sweep() == 0 and sorted(uploads.blobs._own_names()) == sorted([marked, unnamed])
    clock.now += TRANSFER_CUTOFF_SECONDS  # the mark lapses: no transfer runs under it
    assert uploads.sweep() == 1 and uploads.blobs._own_names() == [unnamed]
    clock.now += UPLOAD_TTL_SECONDS - TRANSFER_CUTOFF_SECONDS  # its upload's hour has passed
    assert uploads.sweep() == 1 and uploads.blobs._own_names() == []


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


def _put(c, uid: str, bearer: str, body: Body):
    """The door's answer to a PUT of `uid`, as a coroutine: (status, body)."""
    app, sent = create_app(c), []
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
def test_many_puts_at_once_read_at_most_two_bodies_for_one_person_and_the_rest_read_nothing(home):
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
    assert _marks(c) == []


@pytest.mark.parametrize("end", ["staged", "disconnect", "cut-off", "a failed write"])
def test_a_transfer_at_the_door_frees_its_read_at_every_end(home, end, monkeypatch):
    c = home()
    bearer, root = f"Bearer {c.owner.secret}", c.nodes.user_root()
    part = {"type": "http.request", "body": DATA[:4], "more_body": True}
    body = {"staged": Body({"type": "http.request", "body": DATA}),
            "disconnect": Body(part, {"type": "http.disconnect"}), "cut-off": Body(part),
            "a failed write": Body({"type": "http.request", "body": DATA})}[end]
    monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    if end == "a failed write":
        monkeypatch.setattr(c.blobs, "stage_as", lambda name, data: 1 / 0)

    async def run():
        first = asyncio.ensure_future(_put(c, c.uploads.open(c.owner, scope=root, **SHAPE)["id"],
                                           bearer, body))
        while end == "cut-off" and body.calls < 2:  # its second receive never returns
            await asyncio.sleep(0.01)
        c.uploads.clock.now += TRANSFER_CUTOFF_SECONDS * (end == "cut-off")
        return await asyncio.wait_for(first, 5)  # a hang is a failure

    status = asyncio.run(run())[0]
    put = [e["details"] for e in c.ledger.tail(5) if e["event"] == "upload.put"]
    assert (status, put[-1].get("reason", put[-1]["outcome"]) if put else None) == {
        "staged": (200, "staged"), "disconnect": (400, "length"), "cut-off": (400, "stalled"),
        "a failed write": (500, None)}[end]
    assert _marks(c) == [] and c.blobs._own_names() == []
    monkeypatch.undo()
    again = c.uploads.open(c.owner, scope=root, **SHAPE)["id"]
    r = TestClient(create_app(c)).put(f"/v1/uploads/{again}", content=DATA,
                                      headers={"Authorization": bearer})
    assert r.status_code == 200  # the opener's one read is free again
