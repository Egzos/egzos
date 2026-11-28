# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The settle after a removal's COMMIT (storage.md §4, v0.7 §AN), on every backend and every blob
store: in a short block under the lock, the promoted copy goes where nothing holds its address and
its deleted copy is there, and the record is marked settled whether the copy went or was kept.
A settle that fails leaves the record not settled and reaches no caller, nor the work queued after
it. What a removal at the door queues is `tests/api/test_settle_after_commit.py`'s."""

from __future__ import annotations

import hashlib
import logging
from types import SimpleNamespace

import pytest

from egzos._types import StorageBusy
from egzos.ledger import Ledger
from egzos.model import ContextItem
from egzos.store.deleted import move, settle

DATA = b"an agent's kept file\n"
SHA = hashlib.sha256(DATA).hexdigest()
ITEM = SimpleNamespace(id="i-kept", scope="n-a")


def _set_aside(backend, blobs):
    """A removal's block that set the bytes aside, committed; how many entries the chain holds."""
    blobs.put(DATA)
    ledger = Ledger(backend)
    with backend.atomic():
        entry = ledger.append("item.tombstone", subject=ITEM.id, scope=ITEM.scope,
                              kind="artifact", status="unverified", actor="user:alice",
                              principal="interactive")
        assert move(backend, blobs, ledger, item=ITEM, sha=SHA, tombstone=entry) is True
    return len(list(backend.audit_iter()))


def _fail(*_):
    raise OSError("the store refused")


def test_the_settle_deletes_the_promoted_copy_marks_the_record_settled_and_appends_nothing(
        backend, blobs, raw):
    entries = _set_aside(backend, blobs)
    settle(backend, blobs, SHA)
    assert blobs.get(SHA) is None and not blobs.exists(SHA)
    assert raw(blobs, f"deleted/{SHA}") == DATA and backend.get_deleted(SHA)["settled"] is True
    assert len(list(backend.audit_iter())) == entries


def test_bytes_an_item_names_by_the_settle_stay_and_the_record_is_settled_all_the_same(
        backend, blobs):
    _set_aside(backend, blobs)  # the same bytes written again between the COMMIT and the settle
    backend.put(ContextItem(id="i-again", kind="artifact", scope="n-a", content={"sha256": SHA}))
    settle(backend, blobs, SHA)
    assert blobs.get(SHA) == DATA and backend.get_deleted(SHA)["settled"] is True


def test_a_record_whose_deleted_copy_is_not_there_keeps_the_promoted_copy_and_is_settled(
        backend, blobs):
    _set_aside(backend, blobs)
    blobs.purge(SHA)
    settle(backend, blobs, SHA)
    assert blobs.get(SHA) == DATA and backend.get_deleted(SHA)["settled"] is True


def test_a_record_already_settled_or_purged_or_absent_is_left_as_it_is(backend, blobs, caplog):
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        settle(backend, blobs, SHA)  # no record: nothing to do, nothing written, nothing logged
    assert backend.get_deleted(SHA) is None and caplog.records == []
    _set_aside(backend, blobs)
    for marks in ({"settled": True}, {"purged": True}):
        before = {**backend.get_deleted(SHA), "settled": False, **marks}
        backend.put_deleted(before)
        settle(backend, blobs, SHA)
        assert backend.get_deleted(SHA) == before and blobs.get(SHA) == DATA


@pytest.mark.parametrize("fault", ["the lock busy", "a lookup", "the store's delete"])
def test_a_settle_that_fails_is_logged_leaves_the_record_not_settled_and_raises_nothing(
        brief_lock, make_backend, blobs, monkeypatch, caplog, fault):
    backend, holder = make_backend(), make_backend()
    _set_aside(backend, blobs)
    if fault == "a lookup":
        monkeypatch.setattr(backend, "items_naming", lambda sha: _fail())
    elif fault == "the store's delete":
        monkeypatch.setattr(blobs, "_unpromote", _fail)
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        if fault == "the lock busy":
            with holder.atomic():
                holder.put_config("held", 1)
                settle(backend, blobs, SHA)
        else:
            settle(backend, blobs, SHA)
    kind = "StorageBusy" if fault == "the lock busy" else "OSError"
    assert [r.getMessage() for r in caplog.records] == [
        f"a removal's bytes were not settled ({kind}); the pass settles them"]
    assert backend.get_deleted(SHA)["settled"] is False and blobs.get(SHA) == DATA
    monkeypatch.undo()  # the pass, later, settles it the same way
    settle(backend, blobs, SHA)
    assert backend.get_deleted(SHA)["settled"] is True and blobs.get(SHA) is None


def test_a_mark_that_fails_keeps_the_promoted_copy_and_the_record_not_settled(
        backend, blobs, monkeypatch):
    _set_aside(backend, blobs)
    monkeypatch.setattr(backend, "put_deleted", _fail)
    settle(backend, blobs, SHA)
    monkeypatch.undo()
    assert blobs.get(SHA) == DATA and backend.get_deleted(SHA)["settled"] is False


def test_the_settle_reads_the_record_and_its_holders_and_deletes_only_under_the_lock(
        brief_lock, make_backend, blobs, monkeypatch):
    backend, other = make_backend(), make_backend()
    _set_aside(backend, blobs)
    seen = []

    def probed(name, real):
        """`real`, after another connection tries a write: refused while the settle holds the
        lock."""
        def call(*args):
            try:
                with other.atomic():
                    other.put_config("probe", 1)
                seen.append((name, "free"))
            except StorageBusy:
                seen.append((name, "held"))
            return real(*args)
        return call

    for name in ("get_deleted", "items_naming"):
        monkeypatch.setattr(backend, name, probed(name, getattr(backend, name)))
    monkeypatch.setattr(blobs, "_unpromote", probed("_unpromote", blobs._unpromote))
    settle(backend, blobs, SHA)
    assert seen == [("get_deleted", "held"), ("items_naming", "held"), ("_unpromote", "held")]
    assert blobs.get(SHA) is None


def test_work_queued_after_a_settle_that_fails_still_runs_once_the_block_commits(
        backend, blobs, monkeypatch):
    _set_aside(backend, blobs)
    monkeypatch.setattr(blobs, "_unpromote", _fail)
    ran = []
    with backend.atomic():
        backend.put_config("an act", 1)
        backend.after_commit(lambda: settle(backend, blobs, SHA))
        backend.after_commit(lambda: ran.append("after"))
    assert ran == ["after"] and backend.get_deleted(SHA)["settled"] is False
