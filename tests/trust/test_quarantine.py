# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""`TrustEngine.quarantine` (container.md §5): `curate` over a covered item, and its checks run
again under the lock, against the item as it stands there."""

from __future__ import annotations

import contextlib

import pytest

from egzos.container import OWNER, Container
from egzos.trust import TrustError

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def box(tmp_path):
    c = Container(tmp_path)
    owner = c.init()
    return c, owner, c.store.add(body="note", token=owner, **KW)


def _quarantines(c: Container) -> list[dict]:
    return [e for e in c.ledger.tail(100) if e["event"] == "trust.quarantine"]


def test_an_already_quarantined_item_keeps_its_quarantine(box):
    c, owner, item = box
    assert c.trust.quarantine(item, token=owner, actor=OWNER, reason="first") == [item.id]
    with pytest.raises(TrustError, match="^already quarantined$"):
        c.trust.quarantine(item, token=owner, actor=OWNER, reason="second")
    assert c.store.get(item.id).trust["reason"] == "first"
    assert len(_quarantines(c)) == 1


def test_quarantine_needs_curate(box):
    c, _, item = box
    reader = c.auth.mint(principal="client", owner=OWNER, client="bot", role="reader",
                         scopes=["*"], actor=OWNER, by_principal="interactive")
    with pytest.raises(TrustError, match="needs `curate`"):
        c.trust.quarantine(item, token=reader, actor="bot", reason="x")
    assert c.store.get(item.id).status == "unverified" and not _quarantines(c)


def test_coverage_is_checked_again_after_the_item_is_read_again(box, monkeypatch):
    c, owner, item = box
    fresh = c.trust._fresh

    def lapse_then_read(*args, **kwargs):
        owner.expires_at = "2000-01-01T00:00:00Z"  # live at the first check, past by the second
        return fresh(*args, **kwargs)

    monkeypatch.setattr(c.trust, "_fresh", lapse_then_read)
    with pytest.raises(TrustError, match="^not found$"):
        c.trust.quarantine(item, token=owner, actor=OWNER, reason="x")
    assert c.store.get(item.id).status == "unverified" and not _quarantines(c)


def _derived(c: Container, owner, source, body: str, **where):
    """An item whose provenance says it was derived from `source`."""
    item = c.store.add(body=body, token=owner, **where, **KW)
    item.provenance["derived_from"] = source.id
    c.backend.put(item)
    return item


def test_a_quarantine_reaches_every_generation_derived_from_the_item(box):
    """container.md §5 (#486): not the items derived from it alone, but those derived from them."""
    c, owner, item = box
    child = _derived(c, owner, item, "child")
    grand = _derived(c, owner, child, "grandchild")
    great = _derived(c, owner, grand, "great-grandchild")
    aside = c.store.add(body="derived from nothing", token=owner, **KW)
    family = [item.id, child.id, grand.id, great.id]
    assert c.trust.quarantine(item, token=owner, actor=OWNER, reason="poisoned") == family
    for made in (child, grand, great):
        now = c.store.get(made.id)
        assert (now.status, now.trust["reason"]) == ("quarantined", f"derived from {item.id}")
        assert now.lifecycle["version"] == made.lifecycle["version"] + 1  # written once each
    assert c.store.get(aside.id).status == "unverified"
    [entry] = _quarantines(c)
    assert (entry["subject"], entry["details"]["affected"]) == (item.id, family)


def test_a_chain_of_sources_that_comes_back_on_itself_is_walked_once(box):
    c, owner, item = box
    first = _derived(c, owner, item, "first")
    second = _derived(c, owner, first, "second")
    looped = c.store.get(item.id)
    looped.provenance["derived_from"] = second.id  # the item's own source is its last copy
    c.backend.put(looped)
    assert c.trust.quarantine(looped, token=owner, actor=OWNER, reason="x") == [
        item.id, first.id, second.id]
    assert [e["details"]["affected"] for e in _quarantines(c)] == [[item.id, first.id, second.id]]


def test_an_item_already_quarantined_keeps_its_reason_and_what_is_derived_from_it_is_reached(box):
    c, owner, item = box
    middle = _derived(c, owner, item, "middle")
    assert c.trust.quarantine(middle, token=owner, actor=OWNER, reason="its own") == [middle.id]
    leaf = _derived(c, owner, middle, "made from the middle one later")
    assert c.trust.quarantine(item, token=owner, actor=OWNER, reason="poisoned") == [
        item.id, leaf.id]
    assert c.store.get(middle.id).trust["reason"] == "its own"
    assert c.store.get(leaf.id).trust["reason"] == f"derived from {item.id}"


def test_the_caller_learns_only_what_it_covers_and_the_chain_keeps_every_generation(box):
    c, owner, _ = box
    a = c.nodes.create("project", "a", c.nodes.user_root(), token=owner, **KW)
    b = c.nodes.create("project", "b", c.nodes.user_root(), token=owner, **KW)
    source = c.store.add(body="source", scope=a, token=owner, **KW)
    elsewhere = _derived(c, owner, source, "a copy in a place the caller does not cover", scope=b)
    back = _derived(c, owner, elsewhere, "a copy of that copy, back in the caller's place", scope=a)
    curator = c.auth.mint(principal="client", owner=OWNER, client="bot", role="curator",
                          scopes=[a.id], actor=OWNER, by_principal="interactive")
    told = c.trust.quarantine(source, token=curator, actor="bot", reason="x")
    assert told == [source.id, back.id]  # reached through the copy it is not told of
    assert all(c.store.get(i.id).status == "quarantined" for i in (source, elsewhere, back))
    assert _quarantines(c)[-1]["details"]["affected"] == [source.id, elsewhere.id, back.id]


def test_what_the_caller_is_told_is_read_under_the_lock_of_the_writes(box, monkeypatch):
    c, owner, item = box
    child = _derived(c, owner, item, "child")
    atomic, get = c.backend.atomic, c.backend.get
    held, read_while_held = [0], []

    @contextlib.contextmanager
    def counted():
        with atomic():
            held[0] += 1
            try:
                yield
            finally:
                held[0] -= 1

    def read(item_id):
        if item_id == child.id:
            read_while_held.append(held[0] > 0)
        return get(item_id)

    monkeypatch.setattr(c.backend, "atomic", counted)
    monkeypatch.setattr(c.backend, "get", read)
    assert c.trust.quarantine(item, token=owner, actor=OWNER, reason="x") == [item.id, child.id]
    assert read_while_held == [True]  # the one read of it that decides what the caller is told


def test_a_deleted_item_on_the_way_is_walked_through_and_not_written_again(box):
    c, owner, item = box
    middle = _derived(c, owner, item, "a copy, deleted since")
    leaf = _derived(c, owner, middle, "a copy of that copy")
    assert c.backend.tombstone(middle.id)
    deleted = c.backend.query([middle.scope], include_tombstoned=True)
    [before] = [i for i in deleted if i.id == middle.id]
    assert c.trust.quarantine(item, token=owner, actor=OWNER, reason="poisoned") == [
        item.id, leaf.id]
    assert c.store.get(leaf.id).trust["reason"] == f"derived from {item.id}"
    [after] = [i for i in c.backend.query([middle.scope], include_tombstoned=True)
               if i.id == middle.id]
    assert after.to_dict() == before.to_dict() and after.status == "unverified"


def test_an_item_recorded_as_derived_from_itself_is_quarantined_once(box):
    c, owner, item = box
    own = c.store.get(item.id)
    own.provenance["derived_from"] = item.id
    c.backend.put(own)
    assert c.trust.quarantine(own, token=owner, actor=OWNER, reason="mine") == [item.id]
    now = c.store.get(item.id)
    assert now.trust["reason"] == "mine"
    assert now.lifecycle["version"] == own.lifecycle["version"] + 1
