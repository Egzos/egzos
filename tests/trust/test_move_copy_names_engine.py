# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "A move and a copy of a file are held to it" (v0.7 §AV (a) to (e), (j)): a move
or a copy that lands at once, and one that parks, of a file onto a name a file its caller is shown
already has there, moves, copies and parks nothing; a person may name that file to replace in the
same step; an agent is offered no replace; a copied note gets a save's number and a moved note
keeps its title."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from egzos.container import OWNER, Container
from egzos.identity import principal_id
from egzos.model import Token
from egzos.store.items import FileNameTaken
from egzos.trust import TrustError

KW = {"actor": OWNER, "principal": "interactive"}
KEPT = Token(id=principal_id("a1", "alice"), principal="client", owner="agent:a1", client="a1",
             capabilities=["fetch", "remember", "organize"], scopes=["*"])


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path / "home")
    box.owner = box.init()
    root = box.nodes.user_root()
    box.a, box.b = (box.nodes.create("project", n, root, token=box.owner, **KW) for n in "ab")
    box.dir = tmp_path
    return box


def _file(c, scope, name="a.pdf", data=b"one"):
    path = c.dir / name
    path.write_bytes(data)
    return c.store.add(file=Path(path), scope=scope, token=c.owner, **KW)


def _agents(c, scope):
    """A file an agent's own upload wrote, kept: an agent's file (storage.md §4)."""
    c.backend.put_token(KEPT)
    return c.uploads.add_file(KEPT, scope=scope, name="a.pdf", mime="application/pdf",
                              data=b"one", key=None, tags=[])


def _token(c, principal="client", role="operator", scopes=("*",), capabilities=None):
    token = c.auth.mint(principal=principal, owner=OWNER, client="bot", role=role,
                        scopes=list(scopes), actor=OWNER, by_principal="interactive")
    if capabilities is not None:
        token.capabilities = capabilities
        c.backend.put_token(token)
    return token


def _events(c, name):
    return [e for e in c.backend.audit_iter() if e["event"] == name]


def _taken(call):
    with pytest.raises(FileNameTaken) as e:
        call()
    return e.value.replace


def test_a_silent_move_onto_a_taken_name_moves_nothing(c):
    item, there = _file(c, c.a), _file(c, c.b)
    assert _taken(lambda: c.trust.move(item, c.b, token=c.owner, actor=OWNER)) == there.id
    assert c.store.get(item.id).scope == c.a.id and not _events(c, "item.move")


@pytest.mark.parametrize("act", ["move", "copy"])
def test_a_silent_act_with_replace_lands_and_removes_the_other_in_one_step(c, act):
    item, there = _file(c, c.a), _file(c, c.b, data=b"two")
    r = getattr(c.trust, act)(item, c.b, token=c.owner, actor=OWNER, replace=there.id)
    landed = c.store.get(item.id) if act == "move" else r["item"]
    assert landed.scope == c.b.id and c.store.get(there.id) is None
    assert _events(c, f"item.{act}")[-1]["details"]["replaces"] == there.id
    assert _events(c, "item.tombstone")[-1]["details"]["replaced_by"] == landed.id


@pytest.mark.parametrize("act", ["move", "copy"])
def test_a_replace_of_a_file_with_the_same_bytes_keeps_them(c, act):
    item, there = _file(c, c.a), _agents(c, c.b)
    r = getattr(c.trust, act)(item, c.b, token=c.owner, actor=OWNER, replace=there.id)
    landed = c.store.get(item.id) if act == "move" else r["item"]
    sha = landed.content["sha256"]
    assert c.store.get(there.id) is None and c.blobs.get(sha) == b"one"
    assert c.backend.get_deleted(sha) is None and not _events(c, "blob.delete")


def test_a_promoted_file_is_not_offered_and_its_replace_does_not_count(c):
    item, there = _file(c, c.a), _file(c, c.b)
    c.trust.promote(there, token=c.owner, actor=OWNER)
    assert _taken(lambda: c.trust.move(item, c.b, token=c.owner, actor=OWNER,
                                       replace=there.id)) is None
    assert c.store.get(there.id) is not None and c.store.get(item.id).scope == c.a.id


def test_a_move_into_its_own_place_is_not_checked(c):
    one = _file(c, c.a)
    two = c.backend.get(one.id)
    two.id = "i-before-the-rule"  # two files that shared a name before the rule
    c.backend.put(two)
    assert c.trust.move(one, c.a, token=c.owner, actor=OWNER)["moved"] is True


def test_a_copy_onto_its_own_source_offers_no_replace(c):
    item = _file(c, c.a)
    for over in (None, item.id):
        assert _taken(lambda o=over: c.trust.copy(item, c.a, token=c.owner, actor=OWNER,
                                                  replace=o)) is None
    assert c.store.get(item.id) is not None and not _events(c, "item.copy")


@pytest.mark.parametrize("act", ["move", "copy"])
def test_an_artifact_without_a_filename_and_a_note_without_a_title_are_checked_against_nothing(
        c, act):
    for kind in ("artifact", "memory"):
        field = "filename" if kind == "artifact" else "auto_title"
        held, item = (_file(c, s) if kind == "artifact" else c.store.add(
            body="x", kind=kind, scope=s, token=c.owner, **KW) for s in (c.b, c.a))
        for one in (held, item):
            one = c.backend.get(one.id)
            one.content.pop(field, None)
            c.backend.put(one)
        getattr(c.trust, act)(c.store.get(item.id), c.b, token=c.owner, actor=OWNER)


def test_a_file_the_caller_is_not_shown_is_not_counted(c):
    hidden, item = _file(c, c.b), _file(c, c.a)
    c.trust.quarantine(hidden, token=c.owner, actor=OWNER, reason="test")
    assert c.trust.move(item, c.b, token=c.owner, actor=OWNER)["moved"] is True
    blind = _token(c, "interactive", capabilities=["organize"])  # no `fetch`: shown nothing
    other = _file(c, c.a)
    assert c.trust.move(other, c.b, token=blind, actor=OWNER)["moved"] is True


def test_a_mover_without_remember_is_held_to_the_rule(c):
    item, there = _file(c, c.a), _file(c, c.b)
    mover = _token(c, "interactive", capabilities=["fetch", "organize"])
    assert _taken(lambda: c.trust.move(item, c.b, token=mover, actor=OWNER)) == there.id


def test_an_agents_move_meets_the_rule_and_is_never_offered_a_replace(c):
    item, there = _file(c, c.a), _agents(c, c.b)  # its own upload, unverified
    assert _taken(lambda: c.trust.move(item, c.b, token=KEPT, actor="bot",
                                       replace=there.id)) is None
    assert c.store.get(there.id) is not None and not _events(c, "item.tombstone")


@pytest.mark.parametrize("principal", ["client", "interactive"])
def test_a_widening_move_parks_nothing_onto_a_taken_name(c, principal):
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[c.b.id], **KW)
    item, there = _file(c, c.a), _file(c, c.b)
    mover = _token(c, principal)
    assert _taken(lambda: c.trust.move(item, c.b, token=mover, actor="bot")) is None
    assert not c.backend.list_proposals() and not _events(c, "gate.propose")
    c.backend.tombstone(there.id)
    assert c.trust.move(item, c.b, token=mover, actor="bot")["gate"] == "pending"  # a free name


@pytest.mark.parametrize("path", ["silent", "park"])
def test_a_place_moved_out_of_coverage_answers_the_refusal_not_the_409(c, monkeypatch, path):
    t = c.nodes.create("thread", "t", c.a, token=c.owner, **KW)
    if path == "park":
        c.identity.grant_user("bob", name="Bob", role="reader", scopes=[t.id], **KW)
    item = _file(c, c.a)
    _file(c, t)
    agent = _token(c, scopes=[c.a.id])
    atomic = c.backend.atomic

    def moved_then_lock():  # the place leaves the agent's grant between the gate and the lock
        monkeypatch.setattr(c.backend, "atomic", atomic)
        c.backend.put_node(replace(c.backend.get_node(t.id), parent=c.b.id))
        return atomic()

    monkeypatch.setattr(c.backend, "atomic", moved_then_lock)
    with pytest.raises(TrustError, match="^not found$"):
        c.trust.move(item, t, token=agent, actor="bot")
    assert not c.backend.list_proposals() and c.store.get(item.id).scope == c.a.id


def test_a_moved_note_keeps_its_title_and_a_copied_note_gets_a_number(c):
    c.store.add(body="Plan\n\nthere", scope=c.b, token=c.owner, **KW)
    note = c.store.add(body="Plan\n\nhere", scope=c.a, token=c.owner, **KW)
    title = note.content["auto_title"]
    copy = c.trust.copy(note, c.b, token=c.owner, actor=OWNER)["item"]
    assert copy.content["auto_title"] == f"{title} (2)"
    assert _events(c, "item.copy")[-1]["details"]["auto_title"] == f"{title} (2)"
    c.trust.move(note, c.b, token=c.owner, actor=OWNER)
    assert c.store.get(note.id).content["auto_title"] == title
    assert "auto_title" not in _events(c, "item.move")[-1]["details"]


def test_names_written_beside_in_one_act_count_as_taken(c):
    note, item = (c.store.add(body="Plan", scope=c.a, token=c.owner, **KW), _file(c, c.a))
    taken: set[str] = set()
    assert c.trust.named_into(note.id, c.b.id, c.owner, copy=True, taken=taken)[1] == {}
    assert c.trust.named_into(note.id, c.b.id, c.owner, copy=True,
                              taken=taken)[1]["auto_title"].endswith(" (2)")
    c.trust.named_into(item.id, c.b.id, c.owner, taken=taken)
    with pytest.raises(FileNameTaken):
        c.trust.named_into(item.id, c.b.id, c.owner, taken=taken)
    plan = _file(c, c.a, name="Plan")  # a file's name and a note's title are kept apart
    assert c.trust.named_into(plan.id, c.b.id, c.owner, taken=taken) == (None, {})
