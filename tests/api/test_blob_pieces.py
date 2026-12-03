# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §6, check 8 and the bytes sent, in one read: bytes that are not there, and a file of
one piece or less that does not hash to its address, are refused before any byte goes out; a
longer file goes out a piece at a time as it is read, off the loop, under its `Content-Length`,
hashed as it goes, and its last piece goes only once every byte has hashed to the address."""

from __future__ import annotations

import asyncio
import contextlib
import itertools
import os
import shutil
import subprocess
import sys
import threading
from urllib.parse import urlsplit

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.api.blobs import Unsent
from egzos.container import OWNER, Container
from egzos.store.blobs import PIECE, grant_url

MIB = 1 << 20
NAMES = itertools.count()
KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path / "home")
    box.owner = box.init()
    box.p = box.nodes.create("project", "p", box.nodes.user_root(), token=box.owner, **KW)
    yield box
    box.close()
    shutil.rmtree(tmp_path, ignore_errors=True)  # no large file stays on disk


def _url(c, tmp_path, data: bytes) -> str:
    path = tmp_path / f"f{next(NAMES)}.bin"  # two files in one place do not have the same name
    path.write_bytes(data)
    item = c.store.add(file=path, scope=c.p, token=c.owner, **KW)
    path.unlink()
    return grant_url(c.trust.authorize_pull(c.owner, item))


async def _get(app, url: str, sent: list, *, keep: bool = True, token=None) -> None:
    """One GET through the ASGI app, its client staying; `sent` takes each message (a body's
    length only, unless `keep`)."""
    parts, asked = urlsplit(url), []

    async def receive():
        if not asked:
            asked.append(1)
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()

    async def send(message):
        if not keep and message["type"] == "http.response.body":
            message = {**message, "body": len(message.get("body", b""))}
        sent.append(message)

    headers = [(b"host", b"testserver")]
    if token is not None:
        headers.append((b"authorization", f"Bearer {token.secret}".encode()))
    await app({"type": "http", "method": "GET", "path": parts.path, "headers": headers,
               "query_string": parts.query.encode(), "client": ("127.0.0.1", 1)}, receive, send)


def _answer(sent: list) -> tuple[int, dict[str, str], list[bytes]]:
    start = next(m for m in sent if m["type"] == "http.response.start")
    return (start["status"], {k.decode(): v.decode() for k, v in start["headers"]},
            [m["body"] for m in sent if m["type"] == "http.response.body" and m.get("body")])


def _events(c, name):
    return [e for e in c.ledger.tail(10_000) if e["event"] == name]


def _stored(c, url: str):
    return c.home / "blobs" / "sha256" / urlsplit(url).path.rsplit("/", 1)[1]


def _since(c, seq: int) -> list[tuple[str, int | None]]:
    return [(e["event"], e["details"].get("check")) for e in c.ledger.tail(10_000)
            if e["seq"] > seq]


@pytest.mark.parametrize("size", [0, 1, PIECE, PIECE + 1, 3 * MIB + 5])
def test_a_file_arrives_whole_under_its_length_and_is_read_once(c, tmp_path, monkeypatch, size):
    data = os.urandom(size)
    url, sent, opened, real = _url(c, tmp_path, data), [], [], c.blobs._pieces
    monkeypatch.setattr(c.blobs, "_pieces", lambda sha: opened.append(sha) or real(sha))
    asyncio.run(_get(create_app(c), url, sent))
    status, headers, body = _answer(sent)
    assert status == 200 and headers["content-length"] == str(size) and b"".join(body) == data
    assert all(len(piece) <= PIECE for piece in body) and len(opened) == 1
    assert _events(c, "blob.pull")[-1]["details"]["size"] == size


@pytest.mark.parametrize("size,stored", [
    (1, None), (3 * PIECE, None), (1, 1), (PIECE, PIECE), (PIECE + 1, 3 * PIECE)],
    ids=["one byte, not there", "long, not there", "one byte, other bytes",
         "one piece, other bytes", "far longer than its item says"])
def test_what_can_be_decided_before_the_first_byte_is_refused_there(c, tmp_path, size, stored):
    data = os.urandom(size)
    url, sent = _url(c, tmp_path, data), []
    _stored(c, url).unlink()
    if stored is not None:  # other bytes at its address, never the same ones
        _stored(c, url).write_bytes(bytes(b ^ 1 for b in data[:stored]).ljust(stored, b"x"))
    seq = c.ledger.tail(1)[-1]["seq"]
    asyncio.run(_get(create_app(c), url, sent))
    status, _, body = _answer(sent)
    assert status == 404 and b"".join(body) == b'{"error":"not_found"}'
    assert _since(c, seq) == [("context.fetch", 8)]


def _answering(c, monkeypatch, piece: int, fail_at: int | None = None) -> None:
    """The store's reader answering `piece` bytes at a time, and failing at read `fail_at`."""
    real, reads = c.blobs._pieces, []

    @contextlib.contextmanager
    def short(sha):
        with real(sha) as read:
            if read is None:
                yield None
                return
            whole = b"".join(iter(read, b""))

            def some():
                reads.append(1)
                if len(reads) == fail_at:
                    raise OSError("the store went away")
                at = (len(reads) - 1) * piece
                return whole[at:at + piece]
            yield some
    monkeypatch.setattr(c.blobs, "_pieces", short)


@pytest.mark.parametrize("damaged", [False, True])
def test_a_small_file_a_store_answers_in_short_pieces_is_still_decided_whole(
    c, tmp_path, monkeypatch, damaged
):
    data = os.urandom(5000)
    url, sent = _url(c, tmp_path, data), []
    if damaged:
        _stored(c, url).write_bytes(bytes(b ^ 1 for b in data))
    _answering(c, monkeypatch, 1000)
    asyncio.run(_get(create_app(c), url, sent))
    status, headers, body = _answer(sent)
    assert (status, b"".join(body)) == ((404, b'{"error":"not_found"}') if damaged else (200, data))
    assert damaged or headers["content-length"] == "5000"


def test_a_read_that_fails_after_the_first_byte_ends_the_body_short_and_is_recorded(
    c, tmp_path, monkeypatch
):
    data = os.urandom(4 * PIECE)
    url, sent = _url(c, tmp_path, data), []
    _answering(c, monkeypatch, PIECE, fail_at=4)
    seq = c.ledger.tail(1)[-1]["seq"]
    with pytest.raises(Unsent):
        asyncio.run(_get(create_app(c), url, sent))
    status, headers, body = _answer(sent)
    assert status == 200 and int(headers["content-length"]) == len(data)
    assert b"".join(body) == data[:2 * PIECE]  # what had gone out, and no more
    assert _since(c, seq) == [("blob.pull", None), ("context.fetch", 8)]


@pytest.mark.parametrize("change", ["other bytes", "cut short", "longer"])
def test_a_longer_file_that_does_not_hash_ends_short_of_its_length_and_is_recorded(
    c, tmp_path, change
):
    data = os.urandom(3 * PIECE)
    other = {"other bytes": data[:-1] + bytes([data[-1] ^ 1]), "cut short": data[:-1],
             "longer": data + b"x"}[change]
    url, sent = _url(c, tmp_path, data), []
    _stored(c, url).write_bytes(other)
    seq = c.ledger.tail(1)[-1]["seq"]
    with pytest.raises(Unsent):
        asyncio.run(_get(create_app(c), url, sent))
    status, headers, body = _answer(sent)
    assert status == 200 and int(headers["content-length"]) == len(data)
    assert b"".join(body) == data[:2 * PIECE]  # every piece but the last, and never a byte more
    # No byte left unrecorded, and the cut is on the chain beside it.
    assert _since(c, seq) == [("blob.pull", None), ("context.fetch", 8)]
    again = TestClient(create_app(c)).get(url)
    assert again.status_code == 404 and _events(c, "context.fetch")[-1]["details"]["check"] == 4


async def _until(condition, seconds: float = 10) -> None:
    for _ in range(int(seconds / 0.01)):
        if condition():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("not reached")


@pytest.mark.parametrize("at", [1, 3], ids=["before the first byte", "between two pieces"])
def test_while_a_file_is_read_the_door_answers_others_and_a_reader_gone_closes_the_store(
    c, tmp_path, monkeypatch, at
):
    url, app, other = _url(c, tmp_path, os.urandom(4 * MIB)), create_app(c), []
    reading, go, closed, real, reads = threading.Event(), threading.Event(), [], c.blobs._pieces, []

    @contextlib.contextmanager
    def held(sha):
        with real(sha) as read:
            def slow():
                reads.append(1)
                if len(reads) == at:  # this read is held, off the loop
                    reading.set()
                    assert go.wait(10)
                return read()
            yield slow
        closed.append(sha)
    monkeypatch.setattr(c.blobs, "_pieces", held)

    async def run():
        task = asyncio.ensure_future(_get(app, url, []))
        await _until(reading.is_set)
        await asyncio.wait_for(_get(app, "/v1/scopes", other, token=c.owner), 5)
        task.cancel()  # the reader goes away while a read is in flight
        with contextlib.suppress(asyncio.CancelledError):
            await task
        assert not closed  # never closed under the read
        go.set()
        await _until(lambda: closed)

    asyncio.run(run())
    assert _answer(other)[0] == 200 and len(closed) == 1


#: In a fresh process on a directory-backed object store an earlier process wrote: how far its
#: memory rises over one redemption through the door's ASGI app, the body discarded as it comes,
#: or (`argv[2]` "whole") over `get` of the same bytes. On Linux it reads `VmHWM`, reset first.
_CHILD = """
import asyncio, contextlib, json, resource, sys
from pathlib import Path
from urllib.parse import urlsplit
from egzos.api.app import create_app
from egzos.backends.sqlite import SqliteBackend
from egzos.binding import HomeBinding
from egzos.container import Container
from egzos.store.blobs import grant_url
from egzos.store.objects import ObjectBlobStore, fs_operator
home, how = Path(sys.argv[1]), sys.argv[2]
HomeBinding.open = lambda self: (SqliteBackend(home / "container.db"),
                                 ObjectBlobStore(fs_operator(home / "objects")))
c = Container(home)
if how == "write":
    c.owner, out = c.init(), []
    for name, size in (("w", 1), ("big", int(sys.argv[3]))):
        f = home / name
        f.write_bytes(b"\\x5a" * size)
        item = c.store.add(file=f, scope=c.nodes.user_root(), token=c.owner, actor="owner",
                           principal="interactive")
        f.unlink()
        out.append(grant_url(c.trust.authorize_pull(c.owner, item)))
    print(json.dumps(out))
    sys.exit()
small, big = json.loads(sys.argv[3])
app, got = create_app(c), []
def pull(url):
    parts, asked = urlsplit(url), []
    async def receive():
        if not asked:
            asked.append(1)
            return {"type": "http.request", "body": b"", "more_body": False}
        await asyncio.Event().wait()
    async def send(m):
        got.append((m.get("status"), len(m.get("body", b""))))
    asyncio.run(app({"type": "http", "method": "GET", "path": parts.path, "headers": [],
                     "query_string": parts.query.encode()}, receive, send))
pull(small)  # the door's first request, before the mark
def rss():
    if sys.platform == "darwin":
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    with open("/proc/self/status") as f:
        return next(int(line.split()[1]) for line in f if line.startswith("VmHWM:")) * 1024
with contextlib.suppress(OSError), open("/proc/self/clear_refs", "w") as f:
    f.write("5")
before = rss()
if how == "whole":
    assert c.blobs.get(urlsplit(big).path.rsplit("/", 1)[1]) is not None
else:
    got.clear()
    pull(big)
    assert got[0][0] == 200 and sum(n for _, n in got) == int(sys.argv[4]), got[:3]
print(rss() - before)
"""


def test_a_large_download_raises_a_fresh_process_by_a_few_pieces_on_an_object_store(tmp_path):
    """Neither the object store's reader nor the door grows with the file; the control must."""
    size = 32 * MIB

    def child(home, *args) -> str:
        run = subprocess.run([sys.executable, "-I", "-c", _CHILD, str(home), *args], text=True,
                             capture_output=True, check=False)
        assert run.returncode == 0, run.stderr[-2000:]
        return run.stdout.strip().splitlines()[-1]

    def rise(how: str) -> int:
        (home := tmp_path / how).mkdir()
        urls = child(home, "write", str(size))
        try:
            return int(child(home, how, urls, str(size)))
        finally:
            shutil.rmtree(home, ignore_errors=True)

    whole = rise("whole")
    if whole < 0.8 * size:
        pytest.skip(f"a file read whole rose {whole} bytes here: this harness sees too little")
    assert rise("pieces") < 24 * MIB, whole
