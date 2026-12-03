# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""What v0.7 §AW's first run and its count decide for one address (storage.md §4): who saved a
removed file and who removed it (`made_by`, `kept_why`), whether its bytes are staged
(`staged_chain`, as `Uploads._staged_at` walks), and the decision itself, `first_run_decision`,
pure. On sqlite."""

from __future__ import annotations

import pytest

from egzos.backends.base import tombstoned
from egzos.container import Container
from egzos.model import ContextItem, now_iso
from egzos.store.deleted import (
    first_run_decision,
    kept_why,
    made_by,
    purge_after,
    staged_chain,
)

SHA, SHB = "a" * 64, "b" * 64
T0 = "2026-11-01T00:00:00Z"


@pytest.fixture
def c(tmp_path, monkeypatch):
    monkeypatch.delenv("EGZOS_DATABASE_URL", raising=False)
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    container = Container(tmp_path / "home")
    yield container
    container.close()


def _item(item_id, sha=SHA, *, size=3, scope="s", status="unverified", **prov):
    return ContextItem(id=item_id, kind="artifact", scope=scope, trust={"status": status},
                       content={"sha256": sha, "size": size, "mime": "text/plain"},
                       provenance=prov, lifecycle={"created_at": T0, "version": 1})


def _save(c, item_id, sha=SHA, *, by="user:a", agent=None, **kw):
    item = _item(item_id, sha, **kw)
    c.backend.put(item)
    if agent:  # an agent's save, for the person it acts for
        c.ledger.append("item.add", actor=f"agent:{agent}", principal="client",
                        subject=item_id, **{"for": by})
    else:
        c.ledger.append("item.add", actor=by, principal="interactive", subject=item_id)
    return item


def _upload(c, item_id, sha=SHA, *, promoted=True):
    c.backend.put_upload({
        "id": f"u{item_id}", "principal": "agent:helper:a", "actor": "agent:helper",
        "scope": "s", "name": "f.txt", "mime": "text/plain", "size": 3, "sha256": sha,
        "opened_at": T0, "expires_at": T0, "staged": True, "item": item_id,
        "promoted": promoted, "discarded": False, "client": True})


def _remove(c, item, by="user:a"):
    c.backend.put(tombstoned(item, now_iso()))
    c.ledger.append("item.tombstone", actor=by, principal="interactive", subject=item.id)


def test_staged_chain_agrees_with_staged_at_on_live_items(c):
    _save(c, "a1", agent="helper")
    _upload(c, "a1", promoted=False)  # staged
    _save(c, "a2", derived_from="a1")  # a copy of a staged file: staged
    _save(c, "a3", status="verified", derived_from="a1")  # promoted on the way
    _save(c, "a4", agent="helper", approved_by="user:a")
    _upload(c, "a4", promoted=False)  # approved once: its bytes promoted
    every = {i.id: i for i in c.backend.items_naming(SHA)}
    records = {u["item"]: u for u in c.backend.list_uploads()}
    assert {i for i, item in every.items() if staged_chain(item, every, records)} \
        == c.uploads._staged_at(SHA) == {"a1", "a2"}
    looped = {"x": _item("x", derived_from="y"), "y": _item("y", derived_from="x")}
    assert staged_chain(looped["x"], looped, {}) is None


def test_made_by_and_kept_why_read_the_making_entry_and_the_remover():
    add = {"event": "item.add", "subject": "f", "actor": "self", "principal": "interactive"}
    agent = {"event": "item.copy", "subject": "f", "actor": "agent:h", "principal": "client",
             "details": {"for": "user:a"}}
    assert (made_by(add, "f"), made_by(agent, "f"), made_by(add, "g")) == ("self", "user:a", None)
    assert made_by({**add, "event": "node.create"}, "f") is None
    f = _item("f", approved_by="user:a")
    gone = {"actor": "user:a"}
    assert kept_why(f, {"f": f}, agent, gone) is None
    assert kept_why(f, {"f": f}, agent, gone, keep_approved=True) == "approved"
    assert kept_why(f, {"f": f}, add, gone) == "someone_else"
    assert kept_why(f, {"f": f}, add, gone, erase_others=True) is None
    assert kept_why(f, {"f": f}, None, gone) == kept_why(f, {"f": f}, add, None) == "unread"


def _gone(item_id, sha=SHA):
    return tombstoned(_item(item_id, sha), "2026-11-02T00:00:00Z")


SINCE = "2026-12-03T00:00:00Z"
TOMB = {"f": {"actor": "user:a", "ts": "2026-11-02T00:00:00Z"}}


def _decide(naming, *, staged=(), agent=(), kept=None, record=None, mark=None, tombs=TOMB):
    return first_run_decision({i.id: i for i in naming}, set(staged), set(agent), kept or {},
                              record, mark, SINCE, tombs)


def _record(**kw):
    return {"sha256": SHA, "purge_after": purge_after(SINCE), "settled": False, "purged": False,
            "item": "f", "delete": 5, "actor": "user:a", "principal": "interactive", **kw}


def test_first_run_decision_held_agent_only_and_kept():
    assert _decide([_gone("f"), _item("live")]) == "held"
    assert _decide([_gone("f")], agent={"f"}) == _decide([_gone("f")], staged={"f"}) \
        == "agent_only"
    assert _decide([_gone("f")], agent={"f"}, record=_record(purged=True)) == "agent_only"
    assert _decide([_gone("f")], kept={"f": "someone_else"}) == "kept:someone_else"


def test_a_removed_item_that_is_not_a_file_goes_on_holding_its_address():
    """storage.md §4: only a file is covered, so a removed item of another kind that names the
    address holds it, whatever else names it and whatever its status, as `held` answers later."""
    note = tombstoned(ContextItem(
        id="n", kind="memory", scope="s", trust={"status": "unverified"},
        content={"sha256": SHA, "size": 3, "mime": "text/plain"}, provenance={},
        lifecycle={"created_at": T0, "version": 1}), "2026-11-02T00:00:00Z")
    assert _decide([_gone("f"), note]) == "held"
    assert _decide([note]) == "held"
    assert _decide([_gone("f"), note], staged={"n"}) == "held"
    assert _decide([_gone("f"), note], agent={"n"}) == "record"


def test_first_run_decision_waiting_unsettle_and_record():
    assert _decide([_gone("f")]) == "record"
    assert _decide([_gone("f")], record=_record(purged=True)) == "record"
    early = _record(purge_after="2026-12-10T00:00:00Z", settled=True)
    assert _decide([_gone("f")], record=early) == "record"  # due before since + 30 days
    assert _decide([_gone("f")], record=early, mark=4) == "waiting"  # written after the mark
    assert _decide([_gone("f")], record=early, mark=5) == "record"  # the mark's own head is old
    assert _decide([_gone("f")], record=_record()) == "waiting"
    assert _decide([_gone("f")], record=_record(settled=True)) == "unsettle"
    assert _decide([_gone("f")], record=_record(settled=True, copied=False)) == "waiting"
    assert _decide([_gone("f")], tombs={}) == "kept:unread"
