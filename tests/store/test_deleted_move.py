# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The move to the place for deleted bytes (storage.md §4, v0.7 §AN), on every backend and every
blob store: inside a removal's block, after its `item.tombstone`, the bytes are copied whole to
`deleted/<hash>`, the address is recorded with its `purge_after`, and `blob.delete` is appended.
What the door decides to send there is `tests/api/test_deleted_bytes.py`'s."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from egzos._types import StorageBusy
from egzos.ledger import Ledger
from egzos.store.deleted import move, purge_after

DATA = b"an agent's kept file\n"
SHA = hashlib.sha256(DATA).hexdigest()
ITEM = SimpleNamespace(id="i-kept", scope="n-a")
WHO = {"actor": "user:alice", "principal": "interactive"}


def _remove(backend, blobs, ledger, ts=None):
    """A removal's block: its `item.tombstone`, then the move, which answers whether it recorded."""
    with backend.atomic():
        entry = ledger.append("item.tombstone", subject=ITEM.id, scope=ITEM.scope,
                              kind="artifact", status="unverified", **WHO)
        return move(backend, blobs, ledger, item=ITEM, sha=SHA,
                    tombstone=entry if ts is None else {**entry, "ts": ts}), entry


def _events(backend, name):
    return [e for e in backend.audit_iter() if e["event"] == name]


def test_purge_after_is_thirty_days_after_the_removal_in_the_chains_form():
    assert purge_after("2026-02-01T00:00:00Z") == "2026-03-03T00:00:00Z"
    assert purge_after("2026-12-31T23:59:59Z") == "2027-01-30T23:59:59Z"


def test_the_move_copies_the_bytes_whole_records_the_address_and_appends_blob_delete(
        backend, blobs, raw):
    blobs.put(DATA)
    recorded, tombstone = _remove(backend, blobs, Ledger(backend))
    assert recorded is True and raw(blobs, f"deleted/{SHA}") == DATA
    assert blobs.get(SHA) == DATA  # the promoted copy goes after COMMIT, which is not this step's
    [entry] = _events(backend, "blob.delete")
    after = purge_after(tombstone["ts"])
    assert (entry["subject"], entry["scope"], entry["actor"], entry["principal"]) == (
        SHA, ITEM.scope, "user:alice", "interactive")
    assert entry["details"] == {"item": ITEM.id, "tombstone": tombstone["seq"],
                                "purge_after": after}
    assert backend.get_deleted(SHA) == {
        "sha256": SHA, "purge_after": after, "settled": False, "purged": False, "item": ITEM.id,
        "delete": entry["seq"], **WHO}


@pytest.mark.parametrize("fault", ["lost", "not the bytes"])
def test_bytes_the_promoted_store_lost_or_that_do_not_hash_move_nothing_and_append_nothing(
        backend, blobs, raw, plant, monkeypatch, fault):
    if fault == "not the bytes":  # a store whose own copy or link would carry them along
        plant(blobs, f"sha256/{SHA}", b"other bytes at this address")
    asked = []
    monkeypatch.setattr(blobs, "set_aside", lambda sha: asked.append(sha) or True)
    recorded, _ = _remove(backend, blobs, Ledger(backend))
    assert recorded is False and asked == [] and raw(blobs, f"deleted/{SHA}") is None
    assert backend.get_deleted(SHA) is None and _events(backend, "blob.delete") == []
    assert len(_events(backend, "item.tombstone")) == 1  # the removal itself proceeds


def test_a_copy_that_fails_fails_the_removal_as_storage_busy_and_nothing_is_written(
        backend, blobs, raw, monkeypatch):
    blobs.put(DATA)
    monkeypatch.setattr(blobs, "set_aside", lambda sha: (_ for _ in ()).throw(OSError("full")))
    with pytest.raises(StorageBusy):
        _remove(backend, blobs, Ledger(backend))
    assert _events(backend, "item.tombstone") == [] and _events(backend, "blob.delete") == []
    assert backend.get_deleted(SHA) is None and raw(blobs, f"deleted/{SHA}") is None


def test_a_removal_while_the_record_is_not_purged_copies_nothing_and_after_purge_copies_afresh(
        backend, blobs, raw, monkeypatch):
    ledger, real, copies = Ledger(backend), blobs.set_aside, []
    monkeypatch.setattr(blobs, "set_aside", lambda sha: copies.append(sha) or real(sha))
    blobs.put(DATA)
    _remove(backend, blobs, ledger)
    backend.put_deleted({**backend.get_deleted(SHA), "settled": True})
    blobs._unpromote(SHA)  # the record decides a second removal, not either copy
    recorded, again = _remove(backend, blobs, ledger, ts="2027-01-01T00:00:00Z")
    record = backend.get_deleted(SHA)
    assert recorded is True and copies == [SHA]
    assert (record["purge_after"], record["settled"], record["delete"]) == (
        "2027-01-31T00:00:00Z", False, _events(backend, "blob.delete")[-1]["seq"])
    assert _events(backend, "blob.delete")[-1]["details"]["tombstone"] == again["seq"]
    blobs.put(DATA)
    blobs.purge(SHA)
    backend.put_deleted({**record, "settled": True, "purged": True})
    assert _remove(backend, blobs, ledger)[0] is True and copies == [SHA, SHA]
    assert raw(blobs, f"deleted/{SHA}") == DATA
    assert (backend.get_deleted(SHA)["purged"], len(_events(backend, "blob.delete"))) == (False, 3)


def test_a_copy_the_store_answers_it_did_not_make_records_nothing_and_appends_nothing(
        backend, blobs, raw, monkeypatch):
    blobs.put(DATA)
    monkeypatch.setattr(blobs, "set_aside", lambda sha: False)
    recorded, _ = _remove(backend, blobs, Ledger(backend))
    assert recorded is False and backend.get_deleted(SHA) is None
    assert _events(backend, "blob.delete") == [] and len(_events(backend, "item.tombstone")) == 1


@pytest.mark.parametrize("step", ["get_deleted", "put_deleted"])
def test_a_failure_of_any_kind_in_the_move_fails_the_removal_as_storage_busy(
        backend, blobs, raw, monkeypatch, step):
    blobs.put(DATA)
    monkeypatch.setattr(backend, step, lambda *a: (_ for _ in ()).throw(ValueError("refused")))
    with pytest.raises(StorageBusy):
        _remove(backend, blobs, Ledger(backend))
    assert _events(backend, "item.tombstone") == [] and _events(backend, "blob.delete") == []


def test_a_removal_while_the_record_is_not_purged_records_the_latest_item_and_remover(
        backend, blobs, raw):
    ledger = Ledger(backend)
    blobs.put(DATA)
    _remove(backend, blobs, ledger)
    other = SimpleNamespace(id="i-other", scope="n-b")
    bob = {"actor": "user:bob", "principal": "interactive"}
    with backend.atomic():
        entry = ledger.append("item.tombstone", subject=other.id, scope=other.scope,
                              kind="artifact", status="unverified", **bob)
        assert move(backend, blobs, ledger, item=other, sha=SHA, tombstone=entry) is True
    [_, latest] = _events(backend, "blob.delete")
    assert (latest["actor"], latest["scope"], latest["details"]["item"]) == (
        "user:bob", "n-b", other.id)
    assert backend.get_deleted(SHA) == {
        "sha256": SHA, "purge_after": purge_after(entry["ts"]), "settled": False,
        "purged": False, "item": other.id, "delete": latest["seq"], **bob}
