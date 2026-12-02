# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.8, "Where a write lands": every write that lands an item or a place in a place checks
again, under the write lock in which it lands, that its writer covers that place as it then stands.
Each test reads the place, then gives it a new parent, then runs the write with the place as it was
read: the check before the lock passes, the one under it refuses with the answer an uncovered place
gets, and nothing is written."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import replace
from typing import Any

import pytest

from egzos.container import OWNER, Container
from egzos.model import Node, Token
from egzos.trust import TrustError

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def box(tmp_path) -> dict[str, Any]:
    c = Container(tmp_path)
    owner = c.init()
    root = c.nodes.user_root()
    a = c.nodes.create("project", "a", root, token=owner, **KW)
    b = c.nodes.create("project", "b", root, token=owner, **KW)
    thread = c.nodes.create("thread", "t", a, token=owner, **KW)
    other = c.nodes.create("thread", "o", a, token=owner, **KW)
    beyond = c.nodes.create("thread", "u", b, token=owner, **KW)
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=[a.id], actor=OWNER, by_principal="interactive")
    person = c.auth.mint(principal="interactive", owner=OWNER, client="cli", role="operator",
                         scopes=[a.id], actor=OWNER, by_principal="interactive")
    return {"c": c, "owner": owner, "a": a, "b": b, "thread": thread, "other": other,
            "beyond": beyond, "agent": agent, "person": person}


def _moved(c: Container, node: Node, to: Node) -> None:
    """The place given a new parent, as the store writes one; `node` stays as it was read."""
    c.backend.put_node(replace(c.backend.get_node(node.id), parent=to.id))


def _written(c: Container) -> tuple:
    nodes = c.backend.list_nodes()
    items = c.backend.query([n.id for n in nodes], include_tombstoned=True)
    return (sorted((n.id, n.parent) for n in nodes), sorted(i.id + i.scope for i in items),
            len(list(c.backend.audit_iter())))


def _refusal(call: Callable[[], Any]) -> tuple[type, str]:
    with pytest.raises(Exception) as e:
        call()
    return type(e.value), str(e.value)


def _refused_as_uncovered(c: Container, act: Callable[[Node], Any], stale: Node,
                          uncovered: Node) -> None:
    before = _written(c)
    assert _refusal(lambda: act(stale)) == _refusal(lambda: act(uncovered))
    assert _written(c) == before


def test_a_save_into_a_place_that_moved_out_of_its_writers_access_lands_nothing(box):
    c, agent, thread = box["c"], box["agent"], box["thread"]
    _moved(c, thread, box["b"])

    def save(scope: Node) -> Any:
        return c.store.add(body="x", scope=scope, token=agent, actor="bot", principal="client")

    _refused_as_uncovered(c, save, thread, box["beyond"])


def test_a_file_saved_whole_into_a_place_that_moved_lands_nothing(box):
    c, agent, thread = box["c"], box["agent"], box["thread"]
    _moved(c, thread, box["b"])

    def save(scope: Node) -> Any:
        return c.uploads.add_file(agent, scope=scope, name="f.txt", mime="text/plain",
                                  data=b"bytes", key=None, tags=[])

    _refused_as_uncovered(c, save, thread, box["beyond"])


def test_an_uploads_finish_into_a_place_that_moved_lands_nothing(box):
    c, agent, thread = box["c"], box["agent"], box["thread"]
    data = b"bytes"
    record = c.uploads.open(agent, scope=thread, name="f.txt", mime="text/plain",
                            size=len(data), sha256=hashlib.sha256(data).hexdigest())
    assert c.uploads.put(agent, record["id"], data) == "staged"
    _moved(c, thread, box["b"])
    before = _written(c)
    refused = _refusal(lambda: c.uploads.item(agent, record["id"], scope=None, key=None, tags=[]))
    assert refused == _refusal(lambda: c.store.add(body="x", scope=box["beyond"], token=agent,
                                                   actor="bot", principal="client"))
    assert _written(c) == before and c.backend.get_upload(record["id"])["item"] is None


def test_a_capture_whose_writers_access_ended_before_the_lock_lands_nothing(box, monkeypatch):
    c = box["c"]
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot2", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    atomic = c.backend.atomic

    def lapse_then_lock():
        agent.expires_at = "2000-01-01T00:00:00Z"  # live at the first check, past by the second
        return atomic()

    def stored_lapse_then_lock():
        monkeypatch.setattr(c.backend, "atomic", atomic)
        stored = c.backend.get_token(agent.id)  # the stored grant lapses, the request's does not
        stored.expires_at = "2000-01-01T00:00:00Z"
        c.backend.put_token(stored)
        return atomic()

    def capture(token: Token) -> Any:
        return c.store.add(body="x", token=token, actor="bot", principal="client")

    uncovered = _refusal(lambda: capture(box["agent"]))  # an agent that does not cover the inbox
    before = _written(c)
    monkeypatch.setattr(c.backend, "atomic", stored_lapse_then_lock)
    assert _refusal(lambda: capture(agent)) == uncovered
    assert _written(c) == before
    monkeypatch.setattr(c.backend, "atomic", lapse_then_lock)
    assert _refusal(lambda: capture(agent)) == uncovered
    assert _written(c) == before


@pytest.mark.parametrize("act", ["move", "copy"])
def test_an_item_moved_or_copied_into_a_place_that_moved_lands_nothing(box, act):
    c, agent, thread = box["c"], box["agent"], box["thread"]
    item = c.store.add(body="x", scope=box["other"], token=agent, actor="bot", principal="client")
    _moved(c, thread, box["b"])

    def write(to: Node) -> Any:
        return getattr(c.trust, act)(item, to, token=agent, actor="bot")

    _refused_as_uncovered(c, write, thread, box["beyond"])


def test_a_confirmed_move_into_a_place_that_moved_lands_nothing(box):
    c, person, thread = box["c"], box["person"], box["thread"]
    item = c.store.add(body="x", scope=box["other"], token=person, **KW)
    _moved(c, thread, box["b"])

    def confirmed(to: Node) -> Any:
        with c.backend.atomic():  # the door holds the lock the confirm is spent in
            c.trust.gate(item, to, token=person)
            return c.trust.confirmed(item, to, token=person, actor=OWNER, act="move", delta=[],
                                     step_up=None)

    _refused_as_uncovered(c, confirmed, thread, box["beyond"])
    assert c.store.get(item.id).scope == box["other"].id


def test_a_place_made_under_a_parent_that_moved_is_not_made(box):
    c, agent, thread = box["c"], box["agent"], box["thread"]
    _moved(c, thread, box["b"])

    def make(parent: Node) -> Any:
        return c.nodes.create("thread", "n", parent, token=agent, actor="bot", principal="client")

    _refused_as_uncovered(c, make, thread, box["beyond"])


def test_writes_whose_writer_still_covers_the_place_land(box):
    c, thread = box["c"], box["thread"]
    named: Token = c.auth.mint(principal="client", owner=OWNER, client="bot2", role="operator",
                               scopes=[thread.id], actor=OWNER, by_principal="interactive")
    _moved(c, thread, box["b"])  # access that names the thread itself keeps it
    saved = c.store.add(body="x", scope=thread, token=named, actor="bot2", principal="client")
    made = c.nodes.create("thread", "n", thread, token=named, actor="bot2", principal="client")
    captured = c.store.add(body="y", token=box["owner"], **KW)  # a capture into the inbox
    assert c.store.get(saved.id).scope == thread.id
    assert c.backend.get_node(made.id).parent == thread.id
    assert c.store.get(captured.id) is not None


def test_an_approval_whose_destination_moved_before_the_lock_moves_nothing(box, monkeypatch):
    c, person, thread = box["c"], box["person"], box["thread"]
    c.auth.mint(principal="client", owner=OWNER, client="watcher", role="reader",
                scopes=[thread.id], actor=OWNER, by_principal="interactive")
    item = c.store.add(body="x", scope=box["other"], token=person, **KW)
    pid = c.trust.move(item, thread, token=person, actor=OWNER)["proposal"]["id"]
    still_open = c.trust._still_open

    def moved_then_read(*args, **kwargs):
        _moved(c, thread, box["b"])
        return still_open(*args, **kwargs)

    monkeypatch.setattr(c.trust, "_still_open", moved_then_read)
    with pytest.raises(TrustError, match="^no open proposal with that id$"):
        c.trust.execute(pid, token=person, actor=OWNER)
    assert c.store.get(item.id).scope == box["other"].id
    assert c.backend.get_proposal(pid)["status"] == "open"


@pytest.mark.parametrize("act", ["save", "make", "move"])
def test_a_write_whose_writers_grant_was_revoked_before_the_lock_lands_nothing(box, monkeypatch,
                                                                             act):
    c, agent, thread = box["c"], box["agent"], box["thread"]
    item = c.store.add(body="x", scope=box["other"], token=agent, actor="bot", principal="client")
    atomic = c.backend.atomic

    def revoked_then_lock():
        monkeypatch.setattr(c.backend, "atomic", atomic)
        c.auth.revoke(agent.id, actor=OWNER, principal="interactive")  # stored after the check
        return atomic()

    def write(to: Node) -> Any:
        if act == "save":
            return c.store.add(body="y", scope=to, token=agent, actor="bot", principal="client")
        if act == "make":
            return c.nodes.create("thread", "n", to, token=agent, actor="bot", principal="client")
        return c.trust.move(item, to, token=agent, actor="bot")

    uncovered = _refusal(lambda: write(box["beyond"]))
    monkeypatch.setattr(c.backend, "atomic", revoked_then_lock)
    refused = _refusal(lambda: write(thread))
    assert refused == uncovered
    assert c.store.get(item.id).scope == box["other"].id
    assert not [n for n in c.backend.list_nodes() if n.name == "n"]
    assert not c.backend.query([thread.id])
