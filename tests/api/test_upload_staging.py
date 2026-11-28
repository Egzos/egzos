# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A bearer PUT's bytes at the REST door (rest.md §4.4 items 2 and 2a; storage.md §3.6): read
whole into memory once, then hashed and staged under the transfer's own name on a worker thread,
before the write lock is taken; the step under the lock moves them to their address."""

from __future__ import annotations

import asyncio
import hashlib
import threading
import tracemalloc
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import _staged, create_app
from egzos.container import Container
from egzos.store.blobs import BlobStore

SIZE = 8 * 1024 * 1024
CHUNK = b"\x5a" * 65536  # one chunk object, sent SIZE // len(CHUNK) times


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    return box


def _open(c, data_sha: str, size: int, token=None) -> str:
    return c.uploads.open(token or c.owner, scope=c.nodes.user_root(), name="f", mime="a/b",
                          size=size, sha256=data_sha)["id"]


def _scope(c, uid: str, size: int, token=None) -> dict:
    """A bearer PUT of a declared `size` to the door's ASGI app."""
    return {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": "PUT",
            "scheme": "http", "path": f"/v1/uploads/{uid}", "raw_path": b"", "query_string": b"",
            "root_path": "", "client": ("127.0.0.1", 1), "server": ("testserver", 80),
            "headers": [(b"host", b"testserver"), (b"content-length", str(size).encode()),
                        (b"authorization", f"Bearer {(token or c.owner).secret}".encode())]}


def test_a_puts_bytes_are_staged_on_a_worker_thread_before_the_write_lock_is_taken(c, monkeypatch):
    calls: list[tuple[str, int, int]] = []

    def spy(name, fn):
        def run(*args):
            calls.append((name, threading.get_ident(), c.backend._depth))  # the blocks open now
            return fn(*args)
        return run

    for owner, name in ((c.blobs, "stage_as"), (c.blobs, "settle"), (c.uploads, "commit_bytes")):
        monkeypatch.setattr(owner, name, spy(name, getattr(owner, name)))
    monkeypatch.setattr(BlobStore, "digest", staticmethod(spy("digest", BlobStore.digest)))
    data = b"a file's bytes"
    uid = _open(c, hashlib.sha256(data).hexdigest(), len(data))
    r = TestClient(create_app(c)).put(f"/v1/uploads/{uid}", content=data,
                                      headers={"Authorization": f"Bearer {c.owner.secret}"})
    worker, loop = calls[0][1], calls[2][1]  # hashed once, on the worker, before the lock
    assert r.status_code == 200 and worker != loop and calls == [
        ("digest", worker, 0), ("stage_as", worker, 0), ("commit_bytes", loop, 0),
        ("settle", loop, 1)]
    assert c.blobs._own_names() == [] and c.blobs._staged_names() == [r.json()["sha256"]]


def test_the_doors_memory_for_a_body_follows_the_bytes_that_have_arrived(c):
    """Through the door's ASGI app, a whole body sent in chunks that are one object is held in one
    buffer, never its chunks and their join, and three that sent one byte of SIZE hold about it."""
    sha = hashlib.sha256(CHUNK * (SIZE // len(CHUNK))).hexdigest()
    uid, app, sent, waiting = _open(c, sha, SIZE), create_app(c), [], []
    others = [c.auth.mint(principal="interactive", owner=f"user:t{i}", client="t", role="curator",
                          scopes=["*"], actor="owner", by_principal="interactive")
              for i in range(3)]  # three more people: one opener reads one body at a time

    def body(chunks: list[bytes], stall: bool = False):
        it = iter(chunks)

        async def receive():
            chunk = next(it, None)
            if chunk is None and stall:  # nothing more, and no end
                waiting.append(1)
                await asyncio.Event().wait()
            return {"type": "http.request", "body": chunk or b"", "more_body": chunk is not None}
        return receive

    async def send(message):
        sent.append(message)

    async def run():
        stalled = [asyncio.ensure_future(app(_scope(c, _open(c, sha, SIZE, t), SIZE, t),
                                             body([b"x"], True), send)) for t in others]
        for _ in range(500):
            if len(waiting) < 3:
                await asyncio.sleep(0.01)
        await app(_scope(c, uid, SIZE), body([CHUNK] * (SIZE // len(CHUNK))), send)
        for task in stalled:
            task.cancel()
        await asyncio.gather(*stalled, return_exceptions=True)

    tracemalloc.start()
    try:
        asyncio.run(run())
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(waiting) == 3 and [m["status"] for m in sent if "status" in m] == [200]
    assert peak < 1.5 * SIZE


def test_a_cancelled_puts_copy_is_deleted_and_its_read_freed_once_its_write_ends(c, monkeypatch):
    data = b"cancelled"
    taken = c.uploads.admit(c.owner, _open(c, hashlib.sha256(data).hexdigest(), len(data)))
    writing, go, stage_as = threading.Event(), threading.Event(), c.blobs.stage_as

    def slow(name, body):
        stage_as(name, body)
        writing.set()
        go.wait(5)

    monkeypatch.setattr(c.blobs, "stage_as", slow)

    async def cancelled():
        task = asyncio.ensure_future(_staged(c.uploads, bytearray(data), taken,
                                             ThreadPoolExecutor(1)))
        await asyncio.to_thread(writing.wait, 5)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert len(c.blobs._own_names()) == 1  # still the worker's: never deleted under it
        assert "receiving" in c.backend.get_upload(taken.record["id"])  # and still its read
        go.set()
        for _ in range(100):
            if c.blobs._own_names():
                await asyncio.sleep(0.01)

    asyncio.run(cancelled())
    assert c.blobs._own_names() == [] and c.blobs._staged_names() == []
    assert "receiving" not in c.backend.get_upload(taken.record["id"])
