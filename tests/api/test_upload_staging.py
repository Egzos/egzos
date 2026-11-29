# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A bearer PUT's bytes at the REST door (rest.md §4.4 items 2 and 2a; storage.md §3.6): taken a
piece at a time, each piece hashed and written under the transfer's own name on one of the door's
stage workers, before the write lock is taken; the step under the lock moves them to their
address. The door holds a few pieces of a body at once, whatever its size."""

from __future__ import annotations

import asyncio
import hashlib
import shutil
import subprocess
import sys
import threading
import tracemalloc
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import _Pieces, create_app
from egzos.container import Container
from egzos.store.uploads import Receiving

MIB = 1 << 20
SIZE = 32 * MIB
CHUNK = b"\x5a" * 65536  # one chunk object, sent SIZE // len(CHUNK) times


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    yield box
    box.close()
    shutil.rmtree(tmp_path, ignore_errors=True)  # no large copy stays on disk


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


def test_each_piece_is_hashed_and_written_on_a_stage_worker_before_the_write_lock(c, monkeypatch):
    calls: list[tuple] = []

    def spy(name, fn):
        def run(*args):
            sizes = [len(a) for a in args if isinstance(a, bytes | bytearray)]
            calls.append((name, threading.current_thread().name, c.backend._depth, *sizes))
            return fn(*args)
        return run

    for owner, name in ((Receiving, "take"), (Receiving, "done")):
        monkeypatch.setattr(owner, name, spy(name, getattr(owner, name)))
    for owner, name in ((c.blobs, "settle"), (c.uploads, "commit_bytes")):
        monkeypatch.setattr(owner, name, spy(name, getattr(owner, name)))
    data = bytes(range(256)) * (3 * MIB // 256)  # three pieces
    uid = _open(c, hashlib.sha256(data).hexdigest(), len(data))
    r = TestClient(create_app(c)).put(f"/v1/uploads/{uid}", content=data,
                                      headers={"Authorization": f"Bearer {c.owner.secret}"})
    assert r.status_code == 200 and [(n, t.startswith("stage"), *x) for n, t, *x in calls] == [
        ("take", True, 0, MIB)] * 3 + [("done", True, 0), ("commit_bytes", False, 0),
                                       ("settle", False, 1)]
    assert calls[-1][1] == calls[-2][1]  # the locked step and its move, on the loop
    assert c.blobs._own_names() == [] and c.blobs._staged_names() == [r.json()["sha256"]]


def test_the_doors_memory_for_a_body_is_a_few_pieces_whatever_has_arrived(c):
    """Through the door's ASGI app, three bodies that stall a chunk short of their end, and a
    fourth taken whole, hold a few pieces each, never the bytes that have arrived; the stalled
    ones hold no stage worker, so the fourth is staged beside them."""
    sha = hashlib.sha256(CHUNK * (SIZE // len(CHUNK))).hexdigest()
    uid, app, sent, waiting = _open(c, sha, SIZE), create_app(c), [], []
    others = [c.auth.mint(principal="interactive", owner=f"user:t{i}", client="t", role="curator",
                          scopes=["*"], actor="owner", by_principal="interactive")
              for i in range(3)]  # three more people: one opener reads one body at a time

    def body(count: int, stall: bool = False):
        left = [count]

        async def receive():
            if not left[0] and stall:  # nothing more, and no end
                waiting.append(1)
                await asyncio.Event().wait()
            left[0] -= 1
            return {"type": "http.request", "body": CHUNK, "more_body": left[0] > 0 or stall}
        return receive

    async def send(message):
        sent.append(message)

    async def run():
        whole = SIZE // len(CHUNK)
        stalled = [asyncio.ensure_future(app(_scope(c, _open(c, sha, SIZE, t), SIZE, t),
                                             body(whole - 1, True), send)) for t in others]
        for _ in range(3000):
            if len(waiting) < 3:
                await asyncio.sleep(0.01)
        await asyncio.wait_for(app(_scope(c, uid, SIZE), body(whole), send), 60)
        for task in stalled:
            task.cancel()
        await asyncio.gather(*stalled, return_exceptions=True)
        for _ in range(500):  # their copies dropped on the workers, and their reads freed
            if c.blobs._own_names():
                await asyncio.sleep(0.01)

    tracemalloc.start()
    try:
        asyncio.run(run())
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(waiting) == 3 and [m["status"] for m in sent if "status" in m] == [200]
    assert c.blobs._own_names() == [] and peak < 4 * 4 * MIB, peak


#: In a fresh process on a directory-backed object store: how far its own memory rises over one
#: PUT of `argv[2]` bytes in 64 KiB messages through the door's ASGI app, or with `argv[3]`
#: "whole" over the same bytes gathered whole and staged in one write, as a door once took them;
#: a body of one byte goes through the door first. On Linux the process's own high-water mark
#: (`VmHWM`) is read, started again first.
_CHILD = """
import asyncio, hashlib, resource, sys
from pathlib import Path
from egzos._ids import ulid
from egzos.api.app import create_app
from egzos.backends.sqlite import SqliteBackend
from egzos.binding import HomeBinding
from egzos.container import Container
from egzos.store.objects import ObjectBlobStore, fs_operator
home, size, how = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3]
HomeBinding.open = lambda self: (SqliteBackend(home / "container.db"),
                                 ObjectBlobStore(fs_operator(home / "objects")))
c = Container(home)
c.owner = c.init()
chunk, n, sha = bytes(65536), size // 65536, hashlib.sha256()
for _ in range(n):  # the body is never held here before the mark is read
    sha.update(chunk)
app, sent = create_app(c), []
def put(body: bytes, count: int, digest: str):
    uid = c.uploads.open(c.owner, scope=c.nodes.user_root(), name="f", mime="a/b",
                         size=len(body) * count, sha256=digest)["id"]
    left = [count]
    async def receive():
        left[0] -= 1
        return {"type": "http.request", "body": body, "more_body": left[0] > 0}
    async def send(message):
        sent.append(message)
    asyncio.run(app({"type": "http", "method": "PUT", "path": f"/v1/uploads/{uid}",
                     "query_string": b"", "headers": [
                         (b"authorization", f"Bearer {c.owner.secret}".encode()),
                         (b"content-length", str(len(body) * count).encode())]}, receive, send))
    assert [m["status"] for m in sent if "status" in m][-1] == 200, sent
put(b"w", 1, hashlib.sha256(b"w").hexdigest())  # the door's first request, before the mark
def rss():
    if sys.platform == "darwin":
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    with open("/proc/self/status") as f:
        return next(int(line.split()[1]) for line in f if line.startswith("VmHWM:")) * 1024
if sys.platform != "darwin":
    try:
        with open("/proc/self/clear_refs", "w") as f:
            f.write("5")
    except OSError:
        pass
before = rss()
if how == "whole":
    body = bytearray()
    for _ in range(n):
        body += chunk
    c.blobs.stage_as(ulid(), body)
else:
    put(chunk, n, sha.hexdigest())
print(rss() - before)
"""


def test_a_large_put_raises_a_fresh_process_by_a_few_pieces_on_an_object_store(tmp_path):
    """The object store's writer keeps its parts in flight beside the door's pieces; neither
    grows with the body. The control, the body held whole, must rise by most of it."""
    size = 64 * MIB

    def rise(how: str) -> int:
        home = tmp_path / how
        home.mkdir()
        done = subprocess.run([sys.executable, "-I", "-c", _CHILD, str(home), str(size), how],
                              capture_output=True, text=True, check=False)
        shutil.rmtree(home, ignore_errors=True)
        assert done.returncode == 0, done.stderr[-2000:]
        return int(done.stdout.split()[-1])

    whole = rise("whole")
    if whole < 0.8 * size:
        pytest.skip(f"a body held whole rose {whole} bytes here: this harness sees too little")
    assert rise("pieces") < 24 * MIB, whole


def test_a_transfer_ending_once_its_workers_take_no_more_still_ends():
    """Its copy is left to a later open's sweep, never deleted on the loop; its end resolves."""
    dropped, pool = [], ThreadPoolExecutor(1)

    class Copy:
        def take(self, piece):
            return True

        def drop(self):
            dropped.append(threading.current_thread().name)

    async def run():
        pieces = _Pieces(Copy(), lambda: pool)
        assert await pieces.run(pieces.receiving.take, b"x")
        pool.shutdown()
        await asyncio.wait_for(pieces.end(), 1)
    asyncio.run(run())
    assert dropped == []
