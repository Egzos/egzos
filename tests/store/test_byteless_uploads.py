# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 1 on every backend: a `client` principal's uploads whose bytes have not
arrived are its own to count, at most 4, and hold no slot of its person's 16 until their bytes are
staged. Both caps and the open's record are one atomic step, and the step that records an agent's
staged bytes counts the 16 again under the same lock: of two concurrent acts that together pass a
cap, at most one is recorded. Each act runs on a connection of its own, as two processes would."""

from __future__ import annotations

import hashlib
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from egzos._ids import ulid
from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import Node, Token
from egzos.store.items import FileNameTaken, Store, StoreError
from egzos.store.nodes import NodeService
from egzos.store.uploads import AGENT_BYTELESS_MAX, MAX_HELD, TooManyBytes, TooManyUploads, Uploads

DATA = b"agent bytes"
SHAPE = {"name": "n", "mime": "a/b", "size": len(DATA), "sha256": hashlib.sha256(DATA).hexdigest()}
PLACE = Node(id=ulid(), type="project", name="p", parent=None)
ALICE = Token(id=principal_id(None, "alice"), principal="interactive", owner="user:alice",
              client="box", capabilities=["remember"], scopes=["*"])
AGENT, OTHER = (Token(id=principal_id(a, "alice"), principal="client", owner=f"agent:{a}",
                      client=a, capabilities=["remember"], scopes=["*"]) for a in ("a1", "a2"))


def _uploads(make_backend: Callable[[], Any], blobs: Any) -> Uploads:
    backend = make_backend()
    backend.put_node(PLACE)  # an open finds its place under its lock (rest.md §4.4 item 1)
    ledger = Ledger(backend)
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)
    # this fixture stands in for the trust engine: every caller covers every place
    store.covers = lambda token, node: True
    return Uploads(backend, ledger, blobs, store)


def _race(make_backend, blobs, acts: list[Callable[[Uploads], bool]], widen: str) -> list[bool]:
    """Runs each act at once on a connection of its own, the count it passes slowed."""
    took: list[bool] = []
    gate = threading.Barrier(len(acts))

    def run(act):
        uploads = _uploads(make_backend, blobs)
        count = getattr(uploads, widen)

        def slow(record):  # widens the window between the count and the write
            time.sleep(0.005)
            return count(record)

        setattr(uploads, widen, slow)
        gate.wait()
        took.append(act(uploads))

    threads = [threading.Thread(target=run, args=(act,)) for act in acts]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return sorted(took)


def _open(token: Token) -> Callable[[Uploads], bool]:
    def act(uploads: Uploads) -> bool:
        try:
            uploads.open(token, scope=PLACE, **SHAPE)
        except TooManyUploads:
            return False
        return True
    return act


def test_two_concurrent_byteless_opens_never_both_take_an_agents_fourth(make_backend, blobs):
    first = _uploads(make_backend, blobs)
    for _ in range(AGENT_BYTELESS_MAX - 1):
        first.open(AGENT, scope=PLACE, **SHAPE)
    assert _race(make_backend, blobs, [_open(AGENT), _open(AGENT)], "byteless") == [False, True]
    assert len(first.backend.list_uploads(principal=AGENT.id)) == AGENT_BYTELESS_MAX


@pytest.mark.parametrize("rival", ["its person's open", "another agent's bytes"])
def test_an_agents_bytes_and_a_rival_never_both_take_the_sixteenth(make_backend, blobs, rival):
    first = _uploads(make_backend, blobs)
    for _ in range(MAX_HELD - 1):
        first.open(ALICE, scope=PLACE, **SHAPE)

    def put(token: Token) -> Callable[[Uploads], bool]:
        waiting = first.open(token, scope=PLACE, **SHAPE)["id"]  # holds no slot yet
        return lambda uploads: uploads.put(token, waiting, DATA) == "staged"

    other = _open(ALICE) if rival == "its person's open" else put(OTHER)
    assert _race(make_backend, blobs, [put(AGENT), other], "holds") == [False, True]
    held = [r for r in first.backend.list_uploads() if first.holds(r)]
    assert len(held) == MAX_HELD


def test_an_agents_bytes_refused_at_the_sixteen_leave_its_upload_byteless(make_backend, blobs):
    uploads = _uploads(make_backend, blobs)
    for _ in range(MAX_HELD):
        uploads.open(ALICE, scope=PLACE, **SHAPE)
    waiting = uploads.open(AGENT, scope=PLACE, **SHAPE)["id"]
    assert uploads.put(AGENT, waiting, DATA[:-1]) == "too_many_uploads"  # before its length
    entry = uploads.ledger.tail(1)[-1]
    assert (entry["event"], entry["details"]["reason"]) == ("upload.put", "too_many_uploads")
    record = uploads.backend.get_upload(waiting)
    assert record["staged"] is False and uploads.byteless(record)
    assert uploads.backend.spend_upload(waiting, "bytes") is True  # the bytes step was not spent


@pytest.mark.parametrize("acts", [("open", "open"), ("open", "add_file"), ("add_file", "add_file")])
def test_two_concurrent_agent_files_never_both_pass_its_kept_bytes_bound(make_backend, blobs, acts):
    def one(act: str) -> Callable[[Uploads], bool]:
        def run(uploads: Uploads) -> bool:
            try:
                if act == "open":
                    uploads.open(AGENT, scope=PLACE, name="n", mime="a/b", size=600,
                                 sha256="0" * 64, kept_max=1000)
                else:
                    uploads.add_file(AGENT, scope=PLACE, name="n", mime="a/b", data=b"x" * 600,
                                     key=None, tags=[], kept_max=1000)
            except TooManyBytes:
                return False
            return True
        return run

    first = _uploads(make_backend, blobs)
    first.backend.put_node(PLACE)
    assert _race(make_backend, blobs, [one(a) for a in acts], "kept_bytes") == [False, True]
    assert first.kept_bytes(AGENT) == 600


def test_an_open_is_refused_where_nothing_judges_who_covers_its_place(make_backend, blobs):
    """rest.md §4.4 item 1: an open records nothing where its caller does not cover its place,
    and a store that was given nothing to judge coverage with covers no caller."""
    backend = make_backend()
    backend.put_node(PLACE)
    ledger = Ledger(backend)
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)  # given no coverage check
    uploads = Uploads(backend, ledger, blobs, store)
    before = ledger.verify()["entries"]
    with pytest.raises(StoreError):
        uploads.open(ALICE, scope=PLACE, **SHAPE)
    assert ledger.verify()["entries"] == before


def test_a_write_is_refused_where_nothing_judges_who_covers_its_place(make_backend, blobs):
    """rest.md §4.8: a write lands nowhere a store given nothing to judge coverage with is asked
    to put it, since such a store covers no caller; it writes no item and no entry."""
    backend = make_backend()
    backend.put_node(PLACE)
    ledger = Ledger(backend)
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)  # given no coverage check
    before = ledger.verify()["entries"]
    with pytest.raises(StoreError):
        store.add(body="text", kind="memory", scope=PLACE, token=ALICE, actor=ALICE.owner,
                  principal=ALICE.principal)
    assert ledger.verify()["entries"] == before
    assert backend.query([PLACE.id]) == []


def test_a_name_meets_nothing_where_nothing_judges_who_covers_its_place(
        make_backend, blobs, tmp_path):
    """rest.md §4.4: a save's name meets no file in a place whose store was given nothing to
    judge coverage with, as it meets none where its caller does not cover the place."""
    uploads = _uploads(make_backend, blobs)
    store = uploads.store
    store.read = lambda token, item, node: True  # every file there is shown to its caller
    path = tmp_path / "n"
    path.write_bytes(DATA)
    store.add(file=path, scope=PLACE, token=ALICE, actor=ALICE.owner, principal=ALICE.principal)
    with pytest.raises(FileNameTaken):  # judged, the name is taken there
        uploads.held(ALICE, PLACE, "n")
    store.covers = None  # given nothing to judge coverage with
    assert uploads.held(ALICE, PLACE, "n") is None

