# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""`DeletedState`'s records and a copy's first entry (storage.md §3.8) on every backend: one record
per address, read back as written, found by its partial indexes; the entry from the chain's own."""

from __future__ import annotations

import inspect
import json

import pytest

from egzos._types import DeletedState
from egzos.ledger import Ledger

DAY, LATE = "2026-12-28T10:00:00Z", "9999-12-31T23:59:59Z"


def _record(sha="a" * 64, purge_after=DAY, settled=True, purged=False, **more):
    return {"sha256": sha, "purge_after": purge_after, "settled": settled, "purged": purged,
            "item": "i1", "delete": 7, "actor": "user:alice", "principal": "interactive", **more}


def test_the_backend_matches_the_protocol(backend_class):  # its names: tests/_types
    for name in (n for n, _ in inspect.getmembers(DeletedState, inspect.isfunction) if n[0] != "_"):
        assert inspect.signature(getattr(backend_class, name)) == inspect.signature(
            getattr(DeletedState, name)), name


def test_a_record_reads_back_exactly_as_it_was_written_whatever_it_holds(make_backend):
    record = _record(note="a\u0000b 😀 ‮")
    make_backend().put_deleted(record)
    assert make_backend().get_deleted("a" * 64) == record
    assert make_backend().get_deleted("b" * 64) is None


def test_writing_an_address_again_replaces_its_one_record_and_never_adds_a_second(backend):
    backend.put_deleted(_record(purge_after="2026-12-01T00:00:00Z"))
    backend.put_deleted(_record(purge_after="2027-01-05T00:00:00Z", delete=9))
    assert backend.get_deleted("a" * 64)["delete"] == 9
    assert backend.deleted_due("2026-12-31T00:00:00Z") == []  # its time moved in the index
    backend.put_deleted(_record(purge_after="2026-12-01T00:00:00Z", purged=True))
    assert backend.deleted_due("2026-12-31T00:00:00Z") == []  # and its marks
    backend.put_deleted(_record(settled=False, delete=9))
    assert [json.loads(r)["delete"] for r in backend.deleted_unsettled()] == [9]
    assert backend.deleted_due(LATE) == []


def test_a_record_is_due_from_its_purge_after_exactly_once_settled_and_until_purged(backend):
    backend.put_deleted(_record("a" * 64, "2026-12-28T10:00:00Z"))
    backend.put_deleted(_record("b" * 64, "2026-12-28T09:59:59Z"))
    backend.put_deleted(_record("c" * 64, "2026-12-01T00:00:00Z", settled=False))
    backend.put_deleted(_record("d" * 64, "2026-12-01T00:00:00Z", purged=True))
    backend.put_deleted(_record("e" * 64, "2026-12-28T10:00:01Z"))
    backend.put_deleted(_record("0" * 64, "2026-12-01T00:00:00Z", settled=False))
    due = [json.loads(r) for r in backend.deleted_due("2026-12-28T10:00:00Z")]
    assert [r["sha256"] for r in due] == ["b" * 64, "a" * 64]
    assert backend.deleted_due("2026-12-28T09:59:58Z") == []
    assert [json.loads(r)["sha256"] for r in backend.deleted_unsettled()] == ["0" * 64, "c" * 64]


def test_records_due_in_the_same_second_come_back_by_their_address(backend):
    for sha in ("c" * 64, "a" * 64, "b" * 64):  # written in no order of their own
        backend.put_deleted(_record(sha, "2026-12-28T10:00:00Z"))
    backend.put_deleted(_record("f" * 64, "2026-12-28T09:00:00Z"))
    due = [json.loads(r)["sha256"][0] for r in backend.deleted_due("2026-12-28T10:00:00Z")]
    assert due == ["f", "a", "b", "c"]


def test_a_record_rolls_back_with_its_block(backend):
    with pytest.raises(RuntimeError), backend.atomic():
        backend.put_deleted(_record())
        assert backend.get_deleted("a" * 64)["sha256"] == "a" * 64
        raise RuntimeError
    assert backend.get_deleted("a" * 64) is None


@pytest.mark.parametrize("bad", [{"sha256": "a\u0000"}, {"purge_after": "2026\u0000"},
                                 {"settled": 1}, {"purged": "no"}, {"sha256": "../x"},
                                 {"sha256": "A" * 64}, {"purge_after": 1798452000},
                                 {"purge_after": ""}, {"purge_after": "2026-12-28T10:00:00+00:00"},
                                 {"item": None}],
                         ids=["nul-address", "nul-time", "settled-int", "purged-str", "path",
                              "upper-hex", "int-time", "empty-time", "offset-time", "no-item"])
def test_a_record_not_of_its_form_is_refused_and_nothing_is_written(backend, bad):
    record = {k: v for k, v in {**_record(), **bad}.items() if v is not None}
    with pytest.raises(ValueError):
        backend.put_deleted(record)
    assert backend.deleted_unsettled() == [] and backend.deleted_due(LATE) == []
    for read in (backend.get_deleted, backend.deleted_due, backend.copy_entry):
        with pytest.raises(ValueError, match="U\\+0000"):
            read("a\u0000")
    for now in ("", "9999", 5, "2026-12-28 10:00:00Z"):
        with pytest.raises(ValueError):
            backend.deleted_due(now)


def test_the_entry_a_copy_starts_with_is_found_and_no_later_one_nor_another_items(backend):
    ledger = Ledger(backend)
    ledger.append("context.fetch", actor="user:a", principal="interactive", subject="src")
    made = ledger.append("item.copy", actor="agent:x", principal="client", subject="cp",
                         **{"from": "src"})
    ledger.append("context.fetch", actor="user:a", principal="interactive", subject="cp")
    ledger.append("item.copy", actor="user:a", principal="interactive", subject="late")
    entry = backend.copy_entry("cp")
    assert (entry["seq"], entry["hash"], entry["details"]) == (made["seq"], made["hash"],
                                                               {"from": "src"})
    assert backend.copy_entry("src") is None  # its first entry is no copy's
    assert backend.copy_entry("never") is None
    ledger.append("context.fetch", actor="user:a", principal="interactive", subject="early")
    ledger.append("item.copy", actor="user:a", principal="interactive", subject="early")
    assert backend.copy_entry("early") is None  # a copy's own entry always comes first

    ledger.append("item.copy", actor="agent:x", principal="client", subject="s" * 300)
    assert backend.copy_entry("?") is None  # the index reads that subject as `?`
