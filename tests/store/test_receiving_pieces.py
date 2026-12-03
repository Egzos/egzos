# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A transfer's body taken a piece at a time (rest.md §4.4 item 2a; storage.md §4), on every
backend and blob store: `Uploads.receiving` hashes and counts each piece and writes it under the
transfer's own name, refusing the piece that would pass the declared size with nothing of it
written; `done` keeps the copy only where length and hash are the record's, and `commit_bytes`
answers from it exactly as from the same bytes staged whole. Every other end leaves nothing under
the name. Memory is measured in a fresh process."""

from __future__ import annotations

import hashlib
import logging
import random
import shutil
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

import pytest
from test_pieces import _RSS  # the high-water mark the piece writer's memory cases read

from egzos._ids import ulid
from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import Node, Token
from egzos.store.items import Store
from egzos.store.nodes import NodeService
from egzos.store.uploads import Staged, Uploads

PIECE = MIB = 1 << 20  # what the door reads at once
SIZE = 64 * MIB  # the body the memory case takes
EMPTY = hashlib.sha256(b"").hexdigest()
PLACE = Node(id=ulid(), type="project", name="p", parent=None)
ALICE = Token(id=principal_id(None, "alice"), principal="interactive", owner="user:alice",
              client="box", capabilities=["remember"], scopes=["*"])


def _bytes(size: int) -> bytes:
    return random.Random(size).randbytes(size)


DATA = _bytes(2 * PIECE + 3)
SHA = hashlib.sha256(DATA).hexdigest()


@pytest.fixture(autouse=True)
def _emptied(tmp_path):
    """Nothing a case writes stays on disk after it."""
    yield
    shutil.rmtree(tmp_path, ignore_errors=True)


def _uploads(backend: Any, blobs: Any) -> Uploads:
    backend.put_node(PLACE)  # an open finds its place under its lock (rest.md §4.4 item 1)
    ledger = Ledger(backend)
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)
    # this fixture stands in for the trust engine: every caller covers every place
    store.covers = lambda token, node: True
    uploads = Uploads(backend, ledger, blobs, store)
    blobs.defer = lambda sha: backend.after_commit(lambda: uploads.release(sha))  # as Container
    return uploads


@pytest.fixture
def uploads(make_backend, blobs) -> Uploads:
    return _uploads(make_backend(), blobs)


def _open(uploads: Uploads, size: int = len(DATA), sha: str = SHA) -> dict:
    return uploads.open(ALICE, scope=PLACE, name="n", mime="a/b", size=size, sha256=sha)


def _split(data: bytes, how: str) -> list[bytes]:
    """`data` in the door's pieces, or in uneven ones with an empty one among them."""
    if how == "pieces":
        return [data[at:at + PIECE] for at in range(0, len(data), PIECE)]
    cuts, at, step = [], 0, 1
    while at < len(data):
        cuts.append(data[at:at + step])
        at, step = at + step, step * 7 + 3
    return [b"", *cuts[:1], b"", *cuts[1:]]


@pytest.fixture
def writes(monkeypatch, blobs) -> list[int]:
    """The length of every piece the store's copies take."""
    seen: list[int] = []
    real = blobs._receive

    def receive(name: str, size: int) -> Any:
        copy = real(name, size)
        write = copy.write
        copy.write = lambda piece: (write(piece), seen.append(len(piece)))[0]
        return copy
    monkeypatch.setattr(blobs, "_receive", receive)
    return seen


@pytest.mark.parametrize("how", ["pieces", "uneven"])
@pytest.mark.parametrize("size", [0, 1, PIECE, PIECE + 1, 3 * PIECE + 5])
def test_a_body_whose_length_and_hash_match_lands_whole_under_its_own_name(
        uploads, blobs, raw, writes, size, how):
    data, name = _bytes(size), ulid()
    taking = uploads.receiving(_open(uploads, size, hashlib.sha256(data).hexdigest()), name)
    pieces = _split(data, how)
    assert all(taking.take(piece) for piece in pieces)
    assert writes == [len(p) for p in pieces if p]
    assert taking.done() == Staged(name, hashlib.sha256(data).hexdigest(), size)
    assert taking.done() == Staged(name, hashlib.sha256(data).hexdigest(), size)  # as it was
    assert raw(blobs, f"staging/{name}") == data and blobs._own_names() == [name]
    taking.drop()
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []


def test_the_piece_that_would_pass_the_size_is_refused_with_nothing_of_it_written(
        uploads, blobs, writes):
    name = ulid()
    taking = uploads.receiving(_open(uploads), name)
    assert taking.take(DATA[:-1]) is True
    assert taking.take(DATA[-1:] + b"x") is False and taking.take(b"") is False
    assert writes == [len(DATA) - 1]
    assert taking.done() == Staged(None, hashlib.sha256(DATA[:-1]).hexdigest(), len(DATA) + 1)
    assert blobs._own_names() == []


def test_a_body_refused_past_its_size_is_never_kept_though_its_first_bytes_match(uploads, blobs):
    taking = uploads.receiving(_open(uploads), ulid())
    assert taking.take(DATA) is True and taking.take(b"x") is False
    assert taking.done() == Staged(None, SHA, len(DATA) + 1)  # `length`, as a long body is today
    assert blobs._own_names() == []


class _Broken(OSError):
    """A store that fails part-way through a copy."""


def test_a_write_that_fails_part_way_leaves_nothing_under_the_name(
        uploads, blobs, raw, monkeypatch):
    real, name = blobs._receive, ulid()

    def receive(name: str, size: int) -> Any:
        copy, n = real(name, size), []
        write = copy.write

        def failing(piece: bytes) -> None:
            n.append(1)
            if len(n) == 3:
                raise _Broken
            write(piece)
        copy.write = failing
        return copy
    monkeypatch.setattr(blobs, "_receive", receive)
    taking = uploads.receiving(_open(uploads, 4 * PIECE, SHA), name)
    assert taking.take(b"a" * PIECE) and taking.take(b"b" * PIECE)
    with pytest.raises(_Broken):
        taking.take(b"c" * PIECE)
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []
    assert taking.take(b"d" * PIECE) is False  # nothing reopens it
    taking.drop()
    assert taking.done().name is None and blobs._own_names() == []


def test_a_close_that_fails_at_done_leaves_nothing_under_the_name(uploads, blobs, raw,
                                                                    fail_close):
    name = ulid()
    fail_close(blobs)
    taking = uploads.receiving(_open(uploads), name)
    assert taking.take(DATA)
    with pytest.raises(OSError):
        taking.done()
    taking.drop()
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []


def test_a_copy_that_cannot_be_opened_leaves_nothing_and_refuses_later_pieces(
        uploads, blobs, raw, monkeypatch):
    def receive(name: str, size: int) -> Any:
        raise _Broken
    monkeypatch.setattr(blobs, "_receive", receive)
    name = ulid()
    taking = uploads.receiving(_open(uploads), name)
    with pytest.raises(_Broken):
        taking.take(DATA[:PIECE])
    assert taking.take(DATA[:PIECE]) is False and taking.done().name is None
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []


def test_a_close_that_fails_at_done_for_0_bytes_leaves_nothing(uploads, blobs, raw, fail_close):
    name = ulid()
    fail_close(blobs)
    taking = uploads.receiving(_open(uploads, 0, EMPTY), name)
    assert taking.take(b"")
    with pytest.raises(OSError):
        taking.done()
    assert taking.done() == Staged(None, EMPTY, 0)
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []


@pytest.mark.parametrize("when", ["before any take", "part-way", "after done", "after a miss",
                                  "twice"])
def test_drop_leaves_nothing_under_the_name_at_any_end(uploads, blobs, raw, writes, when):
    name = ulid()
    taking = uploads.receiving(_open(uploads), name)
    if when != "before any take":
        taking.take(DATA[:PIECE])
    if when in ("after done", "after a miss"):
        taking.take(DATA[PIECE:] if when == "after done" else DATA[PIECE:-1] + b"?")
        assert (taking.done().name == name) is (when == "after done")
    taking.drop()
    if when == "twice":
        taking.drop()
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []
    taken = list(writes)
    assert taking.take(b"late") is False and writes == taken  # nothing reopens it
    assert taking.done().name is None and blobs._own_names() == []


@pytest.mark.parametrize("sha", [EMPTY, SHA], ids=["its hash", "another hash"])
def test_a_body_of_0_bytes_is_kept_only_where_it_matches(uploads, blobs, raw, staged, sha):
    record, name = _open(uploads, 0, sha), ulid()
    taking = uploads.receiving(record, name)
    assert taking.take(b"") is True
    done = taking.done()
    assert done == Staged(name if sha == EMPTY else None, EMPTY, 0)
    assert raw(blobs, f"staging/{name}") == (b"" if sha == EMPTY else None)
    answer = uploads.commit_bytes(ALICE, record["id"], done)
    assert answer == ("staged" if sha == EMPTY else "hash")
    assert staged(blobs, EMPTY) == (b"" if sha == EMPTY else None)
    assert blobs._own_names() == []


def test_a_body_of_0_bytes_dropped_before_done_leaves_no_copy(uploads, blobs, raw):
    name = ulid()
    taking = uploads.receiving(_open(uploads, 0, EMPTY), name)
    taking.drop()
    assert taking.done() == Staged(None, EMPTY, 0) and raw(blobs, f"staging/{name}") is None


@pytest.mark.parametrize("size", [0, len(DATA)])
def test_a_record_already_staged_is_hashed_and_counted_and_nothing_written(
        uploads, blobs, writes, size):
    data = DATA[:size]
    record = _open(uploads, size, hashlib.sha256(data).hexdigest())
    assert uploads.put(ALICE, record["id"], data) == "staged"
    del writes[:]
    taking = uploads.receiving(uploads.backend.get_upload(record["id"]), ulid())
    assert all(taking.take(piece) for piece in _split(data, "pieces"))
    assert taking.take(b"x") is False  # and refused past its size all the same
    assert taking.done() == Staged(None, hashlib.sha256(data).hexdigest(), size + 1)
    assert writes == [] and blobs._own_names() == []
    taking = uploads.receiving(uploads.backend.get_upload(record["id"]), ulid())
    assert all(taking.take(piece) for piece in _split(data, "pieces"))
    done = taking.done()
    assert done == Staged(None, hashlib.sha256(data).hexdigest(), size)
    assert uploads.commit_bytes(ALICE, record["id"], done) == "already"
    assert writes == [] and blobs._own_names() == []


def test_pieces_taken_by_turns_on_two_threads_land_whole(uploads, blobs, raw):
    data, name = _bytes(5 * PIECE + 7), ulid()
    taking = uploads.receiving(_open(uploads, len(data), hashlib.sha256(data).hexdigest()), name)
    with ThreadPoolExecutor(1) as one, ThreadPoolExecutor(1) as two:
        for turn, piece in enumerate(_split(data, "pieces")):
            assert (one if turn % 2 else two).submit(taking.take, piece).result()
        assert one.submit(taking.done).result().name == name
    assert raw(blobs, f"staging/{name}") == data


def _held(monkeypatch, blobs, where: str) -> tuple[threading.Event, threading.Event]:
    """Holds the next copy's open (`where` "open") or its second write, once written ("write"),
    until the second event is set; the first is set once it is held."""
    real, held, go = blobs._receive, threading.Event(), threading.Event()

    def receive(name: str, size: int) -> Any:
        if where == "open":
            held.set()
            go.wait(10)
        copy, n = real(name, size), []
        write = copy.write

        def holding(piece: bytes) -> None:
            write(piece)
            n.append(1)
            if where == "write" and len(n) == 2:
                held.set()
                go.wait(10)
        copy.write = holding
        return copy
    monkeypatch.setattr(blobs, "_receive", receive)
    return held, go


def test_a_drop_while_the_first_piece_opens_the_copy_leaves_nothing(uploads, blobs, raw,
                                                                    monkeypatch):
    held, go = _held(monkeypatch, blobs, "open")
    name = ulid()
    taking = uploads.receiving(_open(uploads), name)
    taker = threading.Thread(target=taking.take, args=(DATA[:PIECE],))
    taker.start()
    assert held.wait(10)
    dropper = threading.Thread(target=taking.drop)
    dropper.start()
    dropper.join(0.2)  # the drop waits for the take in flight
    go.set()
    taker.join(10)
    dropper.join(10)
    assert raw(blobs, f"staging/{name}") is None and blobs._own_names() == []
    assert taking.take(b"late") is False and taking.done().name is None


def test_two_takes_at_once_keep_only_bytes_in_the_order_hashed(uploads, blobs, raw, monkeypatch):
    held, go = _held(monkeypatch, blobs, "write")
    first, second, name = b"x" * PIECE, b"y" * PIECE, ulid()
    body = b"a" + first + second
    taking = uploads.receiving(_open(uploads, len(body), hashlib.sha256(body).hexdigest()), name)
    assert taking.take(b"a")
    one = threading.Thread(target=taking.take, args=(first,))
    one.start()
    assert held.wait(10)  # `first` is written; its hash is still to come
    two = threading.Thread(target=taking.take, args=(second,))
    two.start()
    two.join(0.2)  # the second take waits for the first
    go.set()
    one.join(10)
    two.join(10)
    assert taking.done() == Staged(name, hashlib.sha256(body).hexdigest(), len(body))
    assert raw(blobs, f"staging/{name}") == body


def test_a_drop_whose_delete_fails_is_left_to_the_sweep(uploads, blobs, monkeypatch, caplog):
    real, name = blobs._receive, ulid()

    def receive(name: str, size: int) -> Any:
        copy = real(name, size)
        drop = copy.drop

        def failing() -> None:
            drop()
            raise _Broken
        copy.drop = failing
        return copy
    monkeypatch.setattr(blobs, "_receive", receive)
    taking = uploads.receiving(_open(uploads), name)
    taking.take(DATA[:PIECE])
    with caplog.at_level(logging.WARNING):
        taking.drop()
        taking.drop()
    assert [r.getMessage() for r in caplog.records].count(
        "a transfer's own copy was not deleted (_Broken); the next open's sweep does") == 1


#: How each end's body is made from `DATA`, what its upload's record declares, and what happens to
#: the upload first ("already": its bytes staged) or between the last piece and `commit_bytes`.
ENDS: dict[str, tuple[Callable[[bytes], bytes], Callable[[bytes], bytes], str | None]] = {
    "match": (lambda d: d, lambda d: d, None),
    "short": (lambda d: d[:-1], lambda d: d, None),
    "long": (lambda d: d + b"!", lambda d: d, None),
    "wrong hash": (lambda d: d[:-1] + bytes([d[-1] ^ 1]), lambda d: d, None),
    "0 bytes": (lambda d: b"", lambda d: b"", None),
    "already": (lambda d: d, lambda d: d, "already"),
    "discarded": (lambda d: d, lambda d: d, "discarded"),
    "expired": (lambda d: d, lambda d: d, "expired"),
}


def _seen(uploads: Uploads, upload_id: str) -> tuple[list, dict | None]:
    """What a home holds after an end, with what differs between homes taken out."""
    entries = [{k: e[k] for k in ("event", "actor", "principal", "scope", "details")}
               | {"subject": e["subject"] == upload_id} for e in uploads.ledger.tail(50)]
    record = uploads.backend.get_upload(upload_id)
    return entries, record and {k: v for k, v in record.items()
                                if k not in ("id", "opened_at", "expires_at")}


@pytest.mark.parametrize("how", ["pieces", "uneven"])
@pytest.mark.parametrize("end", sorted(ENDS))
def test_commit_bytes_answers_from_done_as_from_the_same_bytes_staged_whole(fresh, staged, end,
                                                                           how):
    make, declared, act = ENDS[end]
    body, data = make(DATA), declared(DATA)
    seen = {}
    for way in ("whole", "pieces"):
        backend, blobs = fresh()
        uploads = _uploads(backend, blobs)
        record = _open(uploads, len(data), hashlib.sha256(data).hexdigest())
        if act == "already":
            assert uploads.put(ALICE, record["id"], data) == "staged"
            record, name = uploads.backend.get_upload(record["id"]), ulid()
        else:
            taken = uploads.admit(ALICE, record["id"])
            record, name = taken.record, taken.name
        if way == "whole":
            done = uploads.stage(body, record, name)
        else:
            taking = uploads.receiving(record, name)
            assert all(taking.take(piece) for piece in _split(body, how)) is (end != "long")
            done = taking.done()
        if act == "discarded":
            assert uploads.discard(ALICE, record["id"], admin=False)
        if act == "expired":
            uploads.clock = lambda: time.time() + 10 * 24 * 3600
        answer = uploads.commit_bytes(ALICE, record["id"], done, None if act == "already" else name)
        if way == "pieces":
            taking.drop()  # after the copy moved to its address or was abandoned: nothing to delete
        seen[way] = (answer, *_seen(uploads, record["id"]), staged(blobs, SHA),
                     staged(blobs, EMPTY), blobs._own_names())
    assert seen["pieces"] == seen["whole"]
    assert seen["pieces"][0] == {"match": "staged", "short": "length", "long": "length",
                                 "wrong hash": "hash", "0 bytes": "staged",
                                 "already": "already", "discarded": None, "expired": None}[end]


def _pattern_sha() -> str:
    h = hashlib.sha256()
    for i in range(SIZE // PIECE):
        h.update(bytes([i]) * PIECE)
    return h.hexdigest()


#: Opened before the mark is read, so the rise is the act's alone: the module and the record of
#: the body `SIZE // PIECE` pieces of one byte each make.
_TAKE = f"""
from egzos.store.uploads import Uploads
record = {{"size": {SIZE}, "sha256": {_pattern_sha()!r}, "staged": False}}
"""


def _rise(in_child, act: str) -> int:
    """How far a fresh process's memory rises over `act`, from after its store is opened."""
    return int(in_child(_TAKE + _RSS + act + "\nprint(rss() - before)").split()[-1])


def test_receiving_takes_a_large_body_holding_a_few_pieces(blobs, in_child, receive_bound):
    if in_child is None:
        pytest.skip("no other process reaches this store, so its setup cannot be kept apart")
    held, piecewise = ulid(), ulid()
    whole = _rise(in_child, f"""
data = bytearray()
for i in range({SIZE // PIECE}):
    data += bytes([i]) * {PIECE}
assert Uploads(None, None, store, None).stage(data, record, {held!r}).name == {held!r}""")
    blobs._drop(held)
    if whole < 0.8 * SIZE:
        pytest.skip(f"a whole body rose {whole} bytes here: this harness sees too little")
    rise = _rise(in_child, f"""
taking = Uploads(None, None, store, None).receiving(record, {piecewise!r})
for i in range({SIZE // PIECE}):
    assert taking.take(bytes([i]) * {PIECE})
assert taking.done().name == {piecewise!r}""")
    assert blobs._own_names() == [piecewise]
    blobs._drop(piecewise)
    assert rise < receive_bound, (rise, whole)


def test_pieces_held_in_a_buffer_used_again_land_as_they_were_taken(uploads, blobs, raw):
    name, buffer = ulid(), bytearray()
    taking = uploads.receiving(_open(uploads), name)
    for piece in _split(DATA, "uneven"):
        buffer += piece
        assert taking.take(buffer)
        buffer.clear()  # as a reader gathering the next piece does
    assert taking.done() == Staged(name, SHA, len(DATA))
    assert raw(blobs, f"staging/{name}") == DATA
