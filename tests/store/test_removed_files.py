# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The first run's two reads (storage.md §3.8, v0.7 §AW) on every backend: `removed_files` hands
the tombstoned artifacts a page at a time by id, byte-wise, each row's id and document as stored,
and `tombstone_entries` each item's newest `item.tombstone` from the chain's index on subject and
seq."""

from __future__ import annotations

import json

import pytest

from egzos._types import NotIndexed
from egzos.backends.base import tombstoned
from egzos.ledger import Ledger
from egzos.model import ContextItem, Node

TS = "2026-11-30T00:00:00Z"
LATER = "2026-12-01T00:00:00Z"


def _file(item_id: str, scope: str = "n") -> ContextItem:
    return ContextItem(id=item_id, kind="artifact", scope=scope,
                       content={"sha256": "a" * 64, "size": 3, "mime": "text/plain"},
                       lifecycle={"created_at": TS, "version": 1})


def _note(item_id: str) -> ContextItem:
    return ContextItem(id=item_id, kind="text", scope="n", content={"text": item_id},
                       lifecycle={"created_at": TS, "version": 1})


def _ids(rows: list[tuple[str, str]]) -> list[str]:
    """Each row's id, checked against the id its document holds."""
    assert all(json.loads(doc)["id"] == item_id for item_id, doc in rows)
    return [item_id for item_id, _ in rows]


def test_removed_files_pages_by_id_and_skips_live_and_notes(backend):
    removed = ["B1", "a1", "a2", "a3", "b0"]  # byte-wise: upper case first
    for item_id in removed:
        backend.put(tombstoned(_file(item_id), LATER))
    backend.put(_file("a0"))  # live
    backend.put(tombstoned(_note("a4"), LATER))  # removed, but a note
    first = backend.removed_files("", 2)
    assert _ids(first) == ["B1", "a1"]
    items = [ContextItem.from_dict(json.loads(doc)) for _, doc in first]
    assert all(i.kind == "artifact" and i.lifecycle["tombstoned"] for i in items)
    assert _ids(backend.removed_files(first[-1][0], 2)) == ["a2", "a3"]
    assert _ids(backend.removed_files("a3", 2)) == ["b0"]
    assert backend.removed_files("b0", 2) == []
    assert _ids(backend.removed_files("", 500)) == removed
    assert backend.removed_files("", 0) == []
    assert items[0] == tombstoned(_file("B1"), LATER)


def test_removed_files_include_files_of_a_removed_place(backend):
    backend.put_node(Node(id="t1", type="thread", name="T", parent="root", created_at=TS))
    backend.put(_file("f1", scope="t1"))
    backend.put_node(Node(id="t1", type="thread", name="T", parent="root", created_at=TS,
                          extra={"removed_at": LATER}))
    backend.put(tombstoned(_file("f1", scope="t1"), LATER))
    assert backend.get_node("t1") is None  # the place reads as gone
    assert _ids(backend.removed_files("", 500)) == ["f1"]


def test_removed_files_refuse_where_the_place_is_not_there(backend, monkeypatch):
    backend.put(tombstoned(_file("f1"), LATER))
    monkeypatch.setattr(backend, "_indexed", False)
    monkeypatch.setattr(backend, "deleted_ready", lambda role=None: False)
    with pytest.raises(NotIndexed):
        backend.removed_files("", 500)
    with pytest.raises(NotIndexed):
        backend.tombstone_entries(["f1"])


def test_tombstone_entries_answer_each_items_newest_tombstone_and_skip_others(backend):
    ledger = Ledger(backend)
    ledger.append("item.add", actor="user:a", principal="interactive", subject="f1")
    old = ledger.append("item.tombstone", actor="user:a", principal="interactive", subject="f1")
    ledger.append("item.add", actor="user:b", principal="interactive", subject="f2")
    newest = ledger.append("item.tombstone", actor="user:b", principal="interactive",
                           subject="f1")
    ledger.append("context.fetch", actor="user:a", principal="interactive", subject="f1")
    ledger.append("item.tombstone", actor="user:a", principal="interactive", subject="s" * 300)
    answer = backend.tombstone_entries(["f1", "f2", "never", "?", "s" * 300, "f1"])
    assert answer == {"f1": newest}
    assert answer["f1"]["seq"] > old["seq"]
    assert backend.tombstone_entries([]) == {}
