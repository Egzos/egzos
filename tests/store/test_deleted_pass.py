# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The pass for deleted bytes (storage.md §4, v0.7 §AN), on every backend and every blob store:
each record not settled is settled, then each record due is purged with `blob.purge`, and its copy
in `deleted/` goes after the COMMIT, in a block that checks the record is still purged. A record
that fails is left for the next pass, the kinds logged once a run. What an open runs is
`tests/api/test_pass_at_open.py`'s."""

from __future__ import annotations

import calendar
import hashlib
import json
import logging
import time
from types import SimpleNamespace

import pytest

from egzos._types import StorageBusy
from egzos.ledger import Ledger
from egzos.model import TS_FORMAT, ContextItem
from egzos.store import deleted
from egzos.store.deleted import move, purge_after, run, settle

DATA = (b"an agent's kept file\n", b"another\n", b"a third\n")
SHA = [hashlib.sha256(d).hexdigest() for d in DATA]
T1, T2 = "2026-12-01T00:00:00Z", "2026-12-05T00:00:00Z"


def _remove(backend, blobs, n=0, ts=T1, actor="user:alice", principal="interactive"):
    """A removal of file `n` at `ts` that set its bytes aside and committed; its `blob.delete`."""
    blobs.put(DATA[n])
    ledger, item = Ledger(backend), SimpleNamespace(id=f"i-{n}", scope="n-a")
    with backend.atomic():
        entry = ledger.append("item.tombstone", subject=item.id, scope=item.scope, actor=actor,
                              principal=principal, kind="artifact", status="unverified")
        assert move(backend, blobs, ledger, item=item, sha=SHA[n], tombstone={**entry, "ts": ts})
    return [e for e in backend.audit_iter() if e["event"] == "blob.delete"][-1]


def _at(ts, seconds=0):
    return time.strftime(TS_FORMAT, time.gmtime(calendar.timegm(time.strptime(ts, TS_FORMAT))
                                                + seconds))


def _pass(backend, blobs, now):
    run(backend, blobs, Ledger(backend), now=lambda: now)


def _purges(backend):
    return [e for e in backend.audit_iter() if e["event"] == "blob.purge"]


def _fail(*_):
    raise OSError("the store refused")


def test_nothing_is_purged_a_second_before_purge_after_and_at_it_the_bytes_go_with_blob_purge(
        backend, blobs, raw):
    delete = _remove(backend, blobs)
    settle(backend, blobs, SHA[0])
    _pass(backend, blobs, _at(purge_after(T1), -1))
    assert backend.get_deleted(SHA[0])["purged"] is False and _purges(backend) == []
    _pass(backend, blobs, purge_after(T1))
    [entry] = _purges(backend)
    assert (entry["subject"], entry["scope"], entry["actor"], entry["principal"]) == (
        SHA[0], None, "user:alice", "interactive")
    assert entry["details"] == {"delete": delete["seq"]}
    assert backend.get_deleted(SHA[0])["purged"] is True
    assert raw(blobs, f"deleted/{SHA[0]}") is None and blobs.get(SHA[0]) is None
    assert Ledger(backend).verify()["ok"] is True
    _pass(backend, blobs, _at(purge_after(T1), 86400))  # a purged record is never due again
    assert len(_purges(backend)) == 1


def test_a_later_removal_moves_the_purge_later_and_blob_purge_names_it_and_its_remover(
        backend, blobs):
    _remove(backend, blobs)
    settle(backend, blobs, SHA[0])
    latest = _remove(backend, blobs, ts=T2, actor="agent:a1", principal="client")
    _pass(backend, blobs, purge_after(T1))  # settles the second removal; due only at its time
    assert backend.get_deleted(SHA[0])["settled"] is True and _purges(backend) == []
    _pass(backend, blobs, purge_after(T2))
    [entry] = _purges(backend)
    assert (entry["actor"], entry["principal"], entry["details"]) == (
        "agent:a1", "client", {"delete": latest["seq"]})


@pytest.mark.parametrize("holder", [False, True], ids=["nothing holds", "an item holds"])
def test_a_record_not_settled_is_settled_by_the_pass_and_an_item_that_holds_keeps_the_copy(
        backend, blobs, raw, holder):
    _remove(backend, blobs)
    if holder:  # the same bytes written again after the removal's COMMIT
        backend.put(ContextItem(id="i-again", kind="artifact", scope="n-a",
                                content={"sha256": SHA[0]}))
    _pass(backend, blobs, T1)
    assert backend.get_deleted(SHA[0])["settled"] is True
    assert (blobs.get(SHA[0]) == DATA[0]) is holder and raw(blobs, f"deleted/{SHA[0]}") == DATA[0]
    _pass(backend, blobs, purge_after(T1))  # the purge deletes the copy in deleted/ alone
    assert (blobs.get(SHA[0]) == DATA[0]) is holder and raw(blobs, f"deleted/{SHA[0]}") is None


def test_records_that_cannot_be_settled_are_never_purged_and_never_stop_the_pass(
        backend, blobs, monkeypatch, caplog):
    for n in range(3):
        _remove(backend, blobs, n)
    real = backend.items_naming
    monkeypatch.setattr(backend, "items_naming",
                        lambda sha: _fail() if sha != SHA[1] else real(sha))
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        _pass(backend, blobs, _at(purge_after(T1), 86400))
    assert caplog.messages == ["the pass for deleted bytes left 2 records not settled (OSError)"]
    assert [backend.get_deleted(s)["purged"] for s in SHA] == [False, True, False]
    assert blobs.get(SHA[0]) == DATA[0] and blobs._deleted_has(SHA[0])
    monkeypatch.undo()  # the next good pass settles them, then purges them
    _pass(backend, blobs, _at(purge_after(T1), 86400))
    assert all(backend.get_deleted(s)["purged"] for s in SHA) and len(_purges(backend)) == 3


@pytest.mark.parametrize(("text", "kind"), [
    ('{"sha256": "cut off', "JSONDecodeError"), ("[1]", "AttributeError"), ("{}", "KeyError"),
], ids=["no JSON", "no record", "no address"])
def test_a_record_whose_document_cannot_be_read_is_left_as_it_is_and_the_others_are_taken(
        backend, blobs, raw, caplog, deleted_row, text, kind):
    """One row nobody can read stops neither list: it is counted by the kind of its failure and
    left, not settled and not purged, at every pass, and every other record is taken."""
    for n in range(3):
        _remove(backend, blobs, n)
    good = deleted_row(backend, SHA[1])[2]
    deleted_row(backend, SHA[1], text)
    late = _at(purge_after(T1), 86400)
    for _ in range(2):  # the next pass meets it again and counts it again
        caplog.clear()
        with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
            _pass(backend, blobs, late)
        assert caplog.messages == [
            f"the pass for deleted bytes left 1 records not settled ({kind})"]
        assert text not in caplog.text and SHA[1] not in caplog.text
        assert deleted_row(backend, SHA[1]) == (False, False, text)
        assert blobs.get(SHA[1]) == DATA[1] and raw(blobs, f"deleted/{SHA[1]}") == DATA[1]
        assert [backend.get_deleted(s)["purged"] for s in (SHA[0], SHA[2])] == [True, True]
        assert sorted(e["subject"] for e in _purges(backend)) == sorted([SHA[0], SHA[2]])
    deleted_row(backend, SHA[1], good)  # repaired: the next pass settles it, then purges it
    _pass(backend, blobs, late)
    assert backend.get_deleted(SHA[1])["purged"] is True and len(_purges(backend)) == 3


def test_a_record_due_whose_document_cannot_be_read_is_never_purged_and_the_others_are(
        backend, blobs, raw, caplog, deleted_row):
    for n in range(3):
        _remove(backend, blobs, n)
        settle(backend, blobs, SHA[n])
    text = '{"sha256": "cut off'
    deleted_row(backend, SHA[1], text)  # its marks still say settled and due: only its text is lost
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        _pass(backend, blobs, _at(purge_after(T1), 86400))
    assert caplog.messages == [
        "the pass for deleted bytes left 1 records not purged (JSONDecodeError)"]
    assert text not in caplog.text and SHA[1] not in caplog.text
    assert deleted_row(backend, SHA[1]) == (True, False, text)
    assert raw(blobs, f"deleted/{SHA[1]}") == DATA[1]
    assert sorted(e["subject"] for e in _purges(backend)) == sorted([SHA[0], SHA[2]])


@pytest.mark.parametrize("state", ["changed", "early", "purged", "not settled"])
def test_a_record_the_lock_reads_otherwise_than_the_list_is_left_and_logged_by_its_kind(
        backend, blobs, monkeypatch, caplog, state):
    _remove(backend, blobs)
    if state != "not settled":
        settle(backend, blobs, SHA[0])
    if state == "purged":
        backend.put_deleted({**backend.get_deleted(SHA[0]), "purged": True})
    record = backend.get_deleted(SHA[0])
    listed = {**record, "delete": 0} if state == "changed" else record
    kind = "changed since it was listed" if state == "changed" else "not due by its own document"
    monkeypatch.setattr(backend, "deleted_unsettled", lambda: [])
    monkeypatch.setattr(backend, "deleted_due", lambda now: [json.dumps(listed)])
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        _pass(backend, blobs, T1 if state == "early" else purge_after(T1))
    assert caplog.messages == [f"the pass for deleted bytes left 1 records {kind}"]
    assert backend.get_deleted(SHA[0]) == record and _purges(backend) == []


def test_a_removal_between_the_purges_commit_and_its_delete_keeps_its_copy(
        backend, blobs, raw, monkeypatch):
    _remove(backend, blobs)
    settle(backend, blobs, SHA[0])
    real = deleted._drop

    def removed_again(*args):
        _remove(backend, blobs, ts=T2)  # the bytes written and removed again: copied afresh
        real(*args)

    monkeypatch.setattr(deleted, "_drop", removed_again)
    _pass(backend, blobs, purge_after(T1))
    assert backend.get_deleted(SHA[0])["purged"] is False and len(_purges(backend)) == 1
    assert raw(blobs, f"deleted/{SHA[0]}") == DATA[0]


def test_a_record_whose_purge_fails_is_left_and_the_pass_goes_on(
        backend, blobs, monkeypatch, caplog):
    for n in range(3):
        _remove(backend, blobs, n)
        settle(backend, blobs, SHA[n])
    real = backend.put_deleted
    monkeypatch.setattr(backend, "put_deleted",
                        lambda r: _fail() if r["sha256"] == SHA[1] else real(r))
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        _pass(backend, blobs, purge_after(T1))
    assert caplog.messages == ["the pass for deleted bytes left 1 records not purged (OSError)"]
    assert [backend.get_deleted(s)["purged"] for s in SHA] == [True, False, True]
    assert len(_purges(backend)) == 2 and blobs._deleted_has(SHA[1])
    assert Ledger(backend).verify()["ok"] is True


def test_a_list_that_cannot_be_read_ends_the_run_and_the_records_left_are_still_logged(
        backend, blobs, monkeypatch, caplog):
    _remove(backend, blobs)
    monkeypatch.setattr(backend, "items_naming", _fail)
    monkeypatch.setattr(backend, "deleted_due", _fail)
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"), \
            pytest.raises(OSError):
        _pass(backend, blobs, T1)
    assert caplog.messages == ["the pass for deleted bytes left 1 records not settled (OSError)"]


def test_a_delete_after_the_purge_that_fails_leaves_the_copy_under_a_purged_record(
        backend, blobs, raw, monkeypatch, caplog):
    _remove(backend, blobs)
    settle(backend, blobs, SHA[0])
    monkeypatch.setattr(blobs, "purge", _fail)
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        _pass(backend, blobs, purge_after(T1))
    assert caplog.messages == [
        "the pass for deleted bytes left 1 records purged, its copy not deleted (OSError)"]
    assert backend.get_deleted(SHA[0])["purged"] is True and raw(blobs, f"deleted/{SHA[0]}")


@pytest.mark.parametrize("due", [1, 2], ids=["the last record due", "a record before the last"])
def test_a_delete_after_the_purge_that_waits_the_lock_out_ends_the_run_after_its_record(
        due, backend, blobs, raw, monkeypatch, caplog):
    for n in range(due):
        _remove(backend, blobs, n)
        settle(backend, blobs, SHA[n])

    def busy(_sha):
        raise StorageBusy("the lock was not taken in time")

    monkeypatch.setattr(blobs, "purge", busy)
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"):
        _pass(backend, blobs, purge_after(T1))
    assert caplog.messages == [
        "the pass for deleted bytes stopped: the lock was not taken in time",
        "the pass for deleted bytes left 1 records purged, its copy not deleted (StorageBusy)"]
    purged = [s for s in SHA[:due] if backend.get_deleted(s)["purged"]]
    assert len(purged) == len(_purges(backend)) == 1 and raw(blobs, f"deleted/{purged[0]}")


def test_the_pass_yields_after_each_records_blocks_and_closed_there_leaves_the_rest(
        backend, blobs):
    for n in range(3):
        _remove(backend, blobs, n)
    due = purge_after(T1)
    steps = deleted.steps(backend, blobs, Ledger(backend), now=lambda: due)
    for n in range(1, 4):  # each record settled in a block of its own, then a yield
        next(steps)
        assert backend._depth == 0
        assert sum(backend.get_deleted(s)["settled"] for s in SHA) == n
    next(steps)  # the first purge and the delete after its COMMIT, no block open
    assert backend._depth == 0 and len(_purges(backend)) == 1
    steps.close()  # as a door's end closes it, between records
    assert sum(backend.get_deleted(s)["purged"] for s in SHA) == 1
    _pass(backend, blobs, due)  # the next pass takes the rest
    assert all(backend.get_deleted(s)["purged"] for s in SHA) and len(_purges(backend)) == 3


def test_the_pass_reads_nothing_where_the_place_is_not_there(backend, blobs, monkeypatch):
    _remove(backend, blobs)
    monkeypatch.setattr(backend, "deleted_ready", lambda role=None: False)
    monkeypatch.setattr(backend, "deleted_unsettled", _fail)
    _pass(backend, blobs, purge_after(T1))  # raises nothing, reads no list
    assert backend.get_deleted(SHA[0])["settled"] is False


@pytest.mark.parametrize("settled", [False, True], ids=["settling", "purging"])
def test_the_lock_not_taken_in_time_ends_the_run_logged_once(
        brief_lock, make_backend, blobs, caplog, settled):
    backend, holder = make_backend(), make_backend()
    for n in range(2):
        _remove(backend, blobs, n)
        if settled:
            settle(backend, blobs, SHA[n])
    with caplog.at_level(logging.WARNING, logger="egzos.store.deleted"), holder.atomic():
        holder.put_config("held", 1)
        _pass(backend, blobs, purge_after(T1))
    assert caplog.messages == [
        "the pass for deleted bytes stopped: the lock was not taken in time"]
    assert [backend.get_deleted(s)["settled"] for s in SHA[:2]] == [settled, settled]
    assert _purges(backend) == []


def test_the_purge_holds_the_lock_from_each_re_read_through_its_delete_and_not_across_the_list(
        brief_lock, make_backend, blobs, monkeypatch):
    backend, other = make_backend(), make_backend()
    _remove(backend, blobs)
    settle(backend, blobs, SHA[0])
    seen = []

    def probed(name, real):
        """`real`, after another connection tries a write: refused while the pass holds the lock."""
        def call(*args):
            try:
                with other.atomic():
                    other.put_config("probe", 1)
                seen.append((name, "free"))
            except StorageBusy:
                seen.append((name, "held"))
            return real(*args)
        return call

    for name in ("deleted_due", "get_deleted"):
        monkeypatch.setattr(backend, name, probed(name, getattr(backend, name)))
    monkeypatch.setattr(blobs, "purge", probed("purge", blobs.purge))
    _pass(backend, blobs, purge_after(T1))
    assert seen == [("deleted_due", "free"), ("get_deleted", "held"), ("get_deleted", "held"),
                    ("purge", "held")]
    assert not blobs._deleted_has(SHA[0])


def _recorded(backend, blobs, n, ts=T1):
    """A place's removal of file `n` at `ts`: its record written not copied, nothing copied."""
    blobs.put(DATA[n])
    ledger, item, records = Ledger(backend), SimpleNamespace(id=f"i-{n}", scope="n-a"), []
    with backend.atomic():
        entry = ledger.append("item.tombstone", subject=item.id, scope=item.scope,
                              actor="user:alice", principal="interactive", kind="artifact",
                              status="unverified")
        assert move(backend, blobs, ledger, item=item, sha=SHA[n],
                    tombstone={**entry, "ts": ts}, copy=False, records=records)
        backend.put_deleted_all(records)
    assert backend.get_deleted(SHA[n])["copied"] is False and blobs._deleted_has(SHA[n]) is False


def test_the_pass_copies_a_record_not_copied_and_purges_bytes_never_copied_from_their_address(
        backend, blobs):
    _recorded(backend, blobs, 0)
    _pass(backend, blobs, T1)
    record = backend.get_deleted(SHA[0])
    assert (record["copied"], record["settled"]) == (True, True)
    assert blobs._deleted_has(SHA[0]) and blobs.get(SHA[0]) is None
    _recorded(backend, blobs, 1)
    _pass(backend, blobs, purge_after(T1))
    assert backend.get_deleted(SHA[1])["purged"] is True and blobs.get(SHA[1]) is None
    assert not blobs._deleted_has(SHA[1]) and len(_purges(backend)) == 2
    assert Ledger(backend).verify()["ok"] is True
