# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A store's private piece reader and writer (storage.md §4), on every blob store: `_pieces`
reads the promoted bytes at an address a piece at a time, holding a few pieces whatever the
file's size, and `_receive` takes a transfer's own copy under `staging/<name>` a piece at a time,
which `close` keeps whole and `drop` deletes at every end, holding a few pieces whatever the
copy's size. Memory is measured in a fresh process."""

from __future__ import annotations

import random
import shutil
from concurrent.futures import ThreadPoolExecutor

import pytest

from egzos._ids import ulid

PIECE = 1 << 20  # what a store reads at once
MIB = 1 << 20
SIZE = 64 * MIB  # the file the memory cases move
BOUND = 16 * MIB  # what a process may rise by while it reads one


def _bytes(size: int) -> bytes:
    return random.Random(size).randbytes(size)


@pytest.fixture(autouse=True)
def _emptied(tmp_path):
    """Nothing a case writes stays on disk after it."""
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)


@pytest.mark.parametrize("piece", [PIECE, 64 << 10], ids=["1 MiB", "64 KiB"])
@pytest.mark.parametrize("size", [0, 1, 5 * MIB - 1, 5 * MIB, 5 * MIB + 1, 12 * MIB])
def test_a_copy_written_a_piece_at_a_time_lands_byte_for_byte_under_its_own_name_only(
        blobs, raw, staged, size, piece):
    data, name = _bytes(size), ulid()
    copy = blobs._receive(name, size)
    for at in range(0, size, piece):
        copy.write(data[at:at + piece])
    copy.close()
    copy.close()  # a second close keeps what the first kept
    sha = blobs.digest(data)
    assert raw(blobs, f"staging/{name}") == data and blobs._own_names() == [name]
    assert staged(blobs, sha) is None and not blobs.exists(sha) and blobs.get(sha) is None
    if size:  # settling an empty copy is not this writer's case
        blobs.settle(name, sha)
        assert staged(blobs, sha) == data and blobs._own_names() == []


def test_a_copy_takes_no_more_than_its_size(blobs, raw):
    name = ulid()
    copy = blobs._receive(name, 10)
    copy.write(b"0" * 6)
    with pytest.raises(ValueError):
        copy.write(b"1" * 5)  # refused before any of it is written
    copy.write(b"2" * 4)
    copy.close()
    assert raw(blobs, f"staging/{name}") == b"0" * 6 + b"2" * 4


@pytest.mark.parametrize("name", ["../x", "", "sha256/" + "0" * 64, "not-a-name",
                                  "01arz3ndektsv4rrffq69g5fav",
                                  "staging/01ARZ3NDEKTSV4RRFFQ69G5FAV"])
def test_receive_takes_only_an_own_name(blobs, tmp_path, name):
    with pytest.raises(ValueError):
        blobs._receive(name, 10)
    assert blobs._own_names() == []
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []


def test_a_copy_whose_close_fails_is_dropped_and_the_failure_raised(blobs, raw, fail_close):
    name = ulid()
    fail_close(blobs)
    copy = blobs._receive(name, 10)
    copy.write(b"0123456789")
    with pytest.raises(OSError):
        copy.close()
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []
    with pytest.raises(ValueError):
        copy.close()  # nothing is left to keep


class _Ended(Exception):
    """A body that ends before its size."""


@pytest.mark.parametrize("when", ["before any write", "after an error at 7 MiB", "after close",
                                  "twice"])
def test_a_dropped_copy_leaves_nothing_at_its_name(blobs, raw, tmp_path, when):
    name = ulid()
    copy = blobs._receive(name, 8 * PIECE)
    if when == "after an error at 7 MiB":
        with pytest.raises(_Ended):
            try:
                for i in range(8):
                    if i == 7:
                        raise _Ended
                    copy.write(bytes([i]) * PIECE)
            except _Ended:
                copy.drop()
                raise
    elif when == "after close":
        copy.write(b"some bytes")
        copy.close()
        copy.drop()
    else:
        copy.drop()
        if when == "twice":
            copy.drop()
            with pytest.raises(ValueError):
                copy.close()  # nothing is left to keep
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []
    assert [p for p in tmp_path.rglob("*") if p.is_file()] == []  # no temporary file either


def test_two_copies_written_by_turns_from_two_threads_each_land_whole(blobs, raw):
    a, b = ulid(), ulid()
    data = {a: _bytes(6 * MIB + 3), b: _bytes(6 * MIB + 4)}
    copies = {name: blobs._receive(name, len(data[name])) for name in (a, b)}
    with ThreadPoolExecutor(1) as one, ThreadPoolExecutor(1) as two:
        for turn, at in enumerate(range(0, 6 * MIB + 4, PIECE)):
            first, second = (one, two) if turn % 2 == 0 else (two, one)
            writes = [first.submit(copies[a].write, data[a][at:at + PIECE]),
                      second.submit(copies[b].write, data[b][at:at + PIECE])]
            for write in writes:
                write.result()
        one.submit(copies[a].close).result()
        two.submit(copies[b].close).result()
    assert raw(blobs, f"staging/{a}") == data[a] and raw(blobs, f"staging/{b}") == data[b]


@pytest.mark.parametrize("size", [0, 1, PIECE, 3 * PIECE + 5])
def test_pieces_reads_the_promoted_bytes_a_piece_at_a_time(blobs, size):
    data = _bytes(size)
    sha = blobs.put(data)
    read_back = []
    with blobs._pieces(sha) as read:
        while piece := read():
            assert len(piece) <= PIECE
            read_back.append(piece)
        assert read() == b""
    assert b"".join(read_back) == data and blobs._intact(sha) is True


def test_pieces_finds_nothing_where_no_promoted_bytes_are_and_judges_nothing(blobs, plant):
    data = _bytes(3 * PIECE)
    sha = blobs.digest(data)
    with blobs._pieces(sha) as found:
        assert found is None
    plant(blobs, sha[3:], data)  # where "sha256/../" + sha[3:] would lead
    plant(blobs, "sha256/not-a-digest", data)
    for where in ("../" + sha[3:], "not-a-digest"):
        with blobs._pieces(where) as found:
            assert found is None  # never read from a value that is not a digest
        assert blobs._intact(where) is False
    blobs.stage(data)
    with blobs._pieces(sha) as found:
        assert found is None  # staged bytes are at no address
    other = bytes(b ^ 1 for b in data)  # as many bytes, hashing to another address
    plant(blobs, f"sha256/{sha}", other)
    with blobs._pieces(sha) as read:
        assert b"".join(iter(read, b"")) == other
    assert blobs._intact(sha) is False and blobs.get(sha) is None  # the reader's caller judges


#: In a fresh process: the high-water mark of its own memory, in bytes, wherever it runs. On Linux
#: the process's own mark is read (`VmHWM`), started again from where the process stands, since
#: the mark `getrusage` gives there also counts the process that started it.
_RSS = """
import resource
def rss():
    if sys.platform == "darwin":
        return resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    with open("/proc/self/status") as f:
        return next(int(line.split()[1]) for line in f if line.startswith("VmHWM:")) * 1024
store.exists("0" * 64)
if sys.platform != "darwin":
    try:
        with open("/proc/self/clear_refs", "w") as f:
            f.write("5")
    except OSError:
        pass
before = rss()
"""


def _rise(in_child, act: str) -> int:
    """How far a fresh process's memory rises over `act`, from after its store is opened."""
    return int(in_child(_RSS + act + "\nprint(rss() - before)").split()[-1])


def _measured(in_child):
    if in_child is None:
        pytest.skip("no other process reaches this store, so its setup cannot be kept apart")


def test_pieces_reads_a_large_file_holding_a_few_pieces(blobs, in_child):
    _measured(in_child)
    sha = in_child(f"print(store.put(bytes(range(256)) * {SIZE // 256}))").split()[-1]
    whole = _rise(in_child, f"assert len(store.get({sha!r})) == {SIZE}")
    if whole < 0.8 * SIZE:
        pytest.skip(f"a whole read rose {whole} bytes here: this harness sees too little")
    rise = _rise(in_child, f"""
with store._pieces({sha!r}) as read:
    n = 0
    while piece := read():
        n += len(piece)
assert n == {SIZE}""")
    assert rise < BOUND, (rise, whole)


def test_receive_writes_a_large_file_holding_a_few_pieces(blobs, in_child, receive_bound):
    """Every store holds a few pieces, an object store also the parts its writer has in flight,
    never the copy whole."""
    _measured(in_child)
    held, piecewise = ulid(), ulid()
    whole = _rise(in_child, f"store.stage_as({held!r}, bytearray(b'Z') * {SIZE})")
    blobs._drop(held)
    if whole < 0.8 * SIZE:
        pytest.skip(f"a whole write rose {whole} bytes here: this harness sees too little")
    rise = _rise(in_child, f"""
copy = store._receive({piecewise!r}, {SIZE})
for i in range({SIZE // PIECE}):
    copy.write(bytes([i]) * {PIECE})
copy.close()""")
    assert blobs._own_names() == [piecewise]
    blobs._drop(piecewise)
    assert rise < receive_bound, (rise, whole)
