# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The store's calls over several values at once (storage.md §2, §3, §3.8) on every backend: each
answers and writes what its single call does for each value, one by one, in the same order; and the
ledger's run, whose entries reach the store together when it ends (events.md §2)."""

from __future__ import annotations

import inspect
import json

import pytest

from egzos._types import ContainerState, DeletedState, ItemStore
from egzos.backends.base import ChainConflict, tombstoned
from egzos.ledger import Ledger
from egzos.model import ContextItem, Node

TS = "2026-11-30T00:00:00Z"


def _item(item_id, scope="n", **content):
    return ContextItem(id=item_id, kind="text", scope=scope, content={"text": item_id, **content},
                       lifecycle={"created_at": TS, "version": 1})


def _node(node_id, name, parent="root", **extra):
    return Node(id=node_id, type="thread", name=name, parent=parent, created_at=TS, extra=extra)


def test_each_backend_declares_the_calls_as_the_protocols_do(backend_class):
    for protocol, name in [(ItemStore, "put_items"), (ContainerState, "put_nodes"),
                           (ContainerState, "audit_append_all"), (DeletedState, "copy_entries"),
                           (DeletedState, "put_deleted_all"), (DeletedState, "removed_files"),
                           (DeletedState, "tombstone_entries")]:
        assert (inspect.signature(getattr(backend_class, name))
                == inspect.signature(getattr(protocol, name))), name


def test_put_items_and_put_nodes_write_what_the_single_calls_write_in_their_order(backend):
    one = [_item("x1"), _item("x2", key="k"), tombstoned(_item("x3"), TS),
           _item("x1", note="again"), _item("x4", "m")]
    for item in one:
        backend.put(item)
    backend.put_items([ContextItem.from_dict({**i.to_dict(), "id": "y" + i.id[1:]}) for i in one])
    backend.put_items([])
    for n in "1234":
        single, several = backend.get("x" + n), backend.get("y" + n)
        assert (single is None) == (several is None) == (n == "3")
        if single is not None:
            assert {**several.to_dict(), "id": single.id} == single.to_dict()
    every = backend.query(["n", "m"], include_tombstoned=True)
    ids = [i.id for i in every]
    assert [i[1:] for i in ids if i[0] == "x"] == [i[1:] for i in ids if i[0] == "y"]

    nodes = [_node("a", "A"), _node("b", "B", parent=None), _node("a", "A2"), _node("c", "C"),
             _node("d", "D", removed_at=TS)]
    for node in nodes:
        backend.put_node(node)
    backend.put_nodes([Node.from_dict({**n.to_dict(), "id": n.id + "2",
                                       "parent": n.parent and "root2"}) for n in nodes])
    backend.put_nodes([])
    assert [n.name for n in backend.list_nodes("root")] == ["A2", "C"]
    assert [n.name for n in backend.list_nodes("root2")] == ["A2", "C"]
    assert backend.get_node("d") is None and backend.get_node("d2") is None
    assert backend.get_node("b2").to_dict() == {**backend.get_node("b").to_dict(), "id": "b2"}

    # Over records already there: each replaced, a node written again moving last.
    again = [tombstoned(_item("x2", key="k"), TS), _item("x4", "m", note="new")]
    for item in again:
        backend.put(item)
    backend.put_items([ContextItem.from_dict({**i.to_dict(), "id": "y" + i.id[1:]})
                       for i in again])
    assert backend.get("x2") is None and backend.get("y2") is None
    assert backend.get("y4").to_dict() == {**backend.get("x4").to_dict(), "id": "y4"}
    every = [i.id for i in backend.query(["n", "m"], include_tombstoned=True)]
    assert [i[1:] for i in every if i[0] == "x"] == [i[1:] for i in every if i[0] == "y"]
    backend.put_node(_node("a", "A3"))
    backend.put_nodes([_node("a2", "A3", parent="root2")])
    assert [n.name for n in backend.list_nodes("root")] == ["C", "A3"]
    assert [n.name for n in backend.list_nodes("root2")] == ["C", "A3"]


def test_put_items_refuses_a_nul_before_anything_is_written(backend):
    with pytest.raises(ValueError):
        backend.put_items([_item("ok"), _item("bad", scope="a\u0000b")])
    assert backend.get("ok") is None


def test_copy_entries_answers_what_copy_entry_answers_for_each_subject(backend):
    ledger = Ledger(backend)
    ledger.append("context.fetch", actor="user:a", principal="interactive", subject="src")
    ledger.append("item.copy", actor="agent:x", principal="client", subject="cp")
    ledger.append("context.fetch", actor="user:a", principal="interactive", subject="cp")
    ledger.append("item.add", actor="user:a", principal="interactive", subject="made")
    ledger.append("node.create", actor="user:a", principal="interactive", subject="place")
    ledger.append("item.copy", actor="agent:x", principal="client", subject="s" * 300)
    subjects = ["cp", "src", "made", "place", "never", "?", "s" * 300, "cp"]
    for made in (False, True):
        expected = {s: e for s in subjects if (e := backend.copy_entry(s, made=made)) is not None}
        assert backend.copy_entries(subjects, made=made) == expected
        assert set(expected) == ({"cp", "made", "place"} if made else {"cp"})
    assert backend.copy_entries([]) == {}


def test_audit_append_all_is_the_entries_one_by_one_and_all_or_none(backend):
    ledger = Ledger(backend)
    first = ledger.append("context.fetch", actor="user:a", principal="interactive")
    with backend.atomic(), ledger.run():
        run = [ledger.append("context.fetch", actor="user:a", principal="interactive",
                             subject=str(n)) for n in range(3)]
    assert list(backend.audit_iter()) == [first, *run]
    assert [e["seq"] for e in run] == [first["seq"] + 1 + n for n in range(3)]
    assert ledger.verify()["ok"]

    # A run whose first entry follows an entry that already has a successor: none of it lands.
    stale = [{k: v for k, v in e.items() if k != "seq"} for e in run]
    stale[0] = {**stale[0], "subject": "other"}
    with pytest.raises(ChainConflict):
        backend.audit_append_all(stale)
    with backend.atomic():
        with pytest.raises(ChainConflict):
            backend.audit_append_all(stale)
        assert backend.audit_last() == run[-1]  # the block goes on, nothing of it appended
    # The refusal is the store's for any entry of the run: here the second, after a first that
    # follows the head.
    fresh = {**stale[0], "prev_hash": run[-1]["hash"], "hash": "f" * 64}
    followed = {**stale[1], "prev_hash": first["hash"], "hash": "e" * 64}
    with pytest.raises(ChainConflict):
        backend.audit_append_all([fresh, followed])
    assert list(backend.audit_iter()) == [first, *run] and ledger.verify()["ok"]
    assert backend.audit_append_all([]) == []


def test_a_ledger_run_promises_each_seq_and_leaves_nothing_when_rolled_back(backend):
    ledger = Ledger(backend)
    with pytest.raises(RuntimeError):  # a run is opened inside a block, never outside one
        with ledger.run():
            pass
    with pytest.raises(KeyError):
        with backend.atomic(), ledger.run():
            ledger.append("context.fetch", actor="user:a", principal="interactive")
            with ledger.run():  # joins it
                ledger.append("context.fetch", actor="user:a", principal="interactive")
            raise KeyError
    assert backend.audit_last() is None
    with backend.atomic(), ledger.run():
        made = ledger.append("context.fetch", actor="user:a", principal="interactive")
        assert backend.audit_last() is None  # held until the run ends
    assert made["seq"] == 1 and backend.audit_last() == made
    outside = ledger.append("context.fetch", actor="user:a", principal="interactive")
    assert outside["prev_hash"] == made["hash"] and backend.audit_last() == outside

    # The chain moved under a run (another writer appended inside its block): the flush raises.
    with pytest.raises(ChainConflict):
        with backend.atomic(), ledger.run():
            ledger.append("context.fetch", actor="user:a", principal="interactive")
            Ledger(backend).append("context.fetch", actor="user:b", principal="interactive")
    assert list(backend.audit_iter()) == [made, outside] and ledger.verify()["ok"]


def test_a_run_whose_seqs_come_back_otherwise_than_promised_raises_and_rolls_back(backend,
                                                                               monkeypatch):
    ledger, append_all = Ledger(backend), backend.audit_append_all
    monkeypatch.setattr(backend, "audit_append_all",
                        lambda entries: [{**e, "seq": e["seq"] + 1} for e in append_all(entries)])
    with pytest.raises(ChainConflict):
        with backend.atomic(), ledger.run():
            ledger.append("context.fetch", actor="user:a", principal="interactive")
    assert backend.audit_last() is None


def _record(sha, **marks):
    return {"sha256": sha, "purge_after": TS, "settled": False, "purged": False, "item": "i",
            "delete": 1, "actor": "user:alice", "principal": "interactive", **marks}


def test_put_deleted_all_writes_what_put_deleted_writes_for_each_and_refuses_all_or_none(backend):
    a, b = "a" * 64, "b" * 64
    backend.put_deleted(_record(a, settled=True))
    backend.put_deleted_all([_record(b, copied=False), _record(a), _record(b, settled=True)])
    backend.put_deleted_all([])
    assert backend.get_deleted(a) == _record(a)
    assert backend.get_deleted(b) == _record(b, settled=True)
    assert [json.loads(r)["sha256"] for r in backend.deleted_unsettled()] == [a]
    with pytest.raises(ValueError):
        backend.put_deleted_all([_record("c" * 64), _record("not a digest")])
    assert backend.get_deleted("c" * 64) is None
