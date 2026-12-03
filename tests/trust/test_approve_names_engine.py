# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "The approve of a parked move or copy" (v0.7 §AV (e)), where `container.md` §6
carries it out: each item is held to the name rule against the files its approver is shown in
the proposal's target, just before it lands. A taken name moves and copies nothing and leaves the
proposal open; a proposal that is stale is answered stale, its names not checked."""

from __future__ import annotations

from pathlib import Path

import pytest

from egzos.container import OWNER, Container
from egzos.trust import ApproveNameTaken, TrustError

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path / "home")
    box.owner = box.init()
    root = box.nodes.user_root()
    box.a, box.b = (box.nodes.create("project", n, root, token=box.owner, **KW) for n in "ab")
    box.identity.grant_user("bob", name="Bob", role="reader", scopes=[box.b.id], **KW)
    box.dir = tmp_path
    return box


def _file(c, scope, name="a.pdf"):
    (c.dir / name).write_bytes(b"one")
    return c.store.add(file=Path(c.dir / name), scope=scope, token=c.owner, **KW)


def _parked(c, item, kind="move"):
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    return getattr(c.trust, kind)(item, c.b, token=agent, actor="bot")["proposal"]["id"]


def _events(c, name):
    return [e for e in c.backend.audit_iter() if e["event"] == name]


@pytest.mark.parametrize("kind", ["move", "copy"])
def test_an_approve_onto_a_taken_name_is_refused_and_stays_open(c, kind):
    item = _file(c, c.a)
    pid = _parked(c, item, kind)
    there = _file(c, c.b)  # after it was parked
    with pytest.raises(ApproveNameTaken) as refused:
        c.trust.execute(pid, token=c.owner, actor=OWNER)
    assert refused.value.replace is None  # an approve takes no replace here
    assert str(refused.value) == "a file of that name is already there; nothing was moved or copied"
    assert c.backend.get_proposal(pid)["status"] == "open"
    assert c.store.get(item.id).scope == c.a.id and c.store.get(there.id) is not None
    assert not _events(c, f"item.{kind}") and not _events(c, "approval.execute")


def test_a_stored_two_item_proposal_lands_no_two_of_one_name(c):
    one = _file(c, c.a)
    two = c.backend.get(one.id)
    two.id = "i-before-the-rule"  # two files of one name from before the rule
    c.backend.put(two)
    pid = _parked(c, one)
    p = c.backend.get_proposal(pid)
    p["items"] = [one.id, two.id]
    p["manifest"] = c.trust.manifest_hash(p["items"], c.b.id, c.trust.audience(c.b))
    c.backend.put_proposal(p)
    with pytest.raises(ApproveNameTaken):
        c.trust.execute(pid, token=c.owner, actor=OWNER)
    assert {c.store.get(i).scope for i in (one.id, two.id)} == {c.a.id}
    assert c.backend.get_proposal(pid)["status"] == "open" and not _events(c, "item.move")


@pytest.mark.parametrize("kind", ["move", "copy"])
def test_an_approved_note_is_numbered_on_a_copy_and_keeps_its_title_on_a_move(c, kind):
    c.store.add(body="Plan\n\nthere", scope=c.b, token=c.owner, **KW)
    note = c.store.add(body="Plan\n\nhere", scope=c.a, token=c.owner, **KW)
    title = note.content["auto_title"]
    r = c.trust.execute(_parked(c, note, kind), token=c.owner, actor=OWNER)
    landed = c.store.get(r["copies"][0] if kind == "copy" else note.id)
    assert landed.scope == c.b.id
    assert landed.content["auto_title"] == (f"{title} (2)" if kind == "copy" else title)


def test_a_stale_proposal_with_a_taken_name_concludes_stale(c):
    item = _file(c, c.a)
    pid = _parked(c, item)
    _file(c, c.b)
    c.identity.grant_user("carol", name="Carol", role="reader", scopes=[c.b.id], **KW)
    with pytest.raises(TrustError) as refused:
        c.trust.execute(pid, token=c.owner, actor=OWNER)
    assert not isinstance(refused.value, ApproveNameTaken)
    assert c.backend.get_proposal(pid)["status"] == "stale" and _events(c, "approval.stale")
