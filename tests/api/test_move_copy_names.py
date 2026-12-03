# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "A move and a copy of a file are held to it" (v0.7 §AV), at the door: a move or a
copy of a file onto a name a file its caller is shown already has there answers `409`
`name_taken` with §4's probe, and moves or copies nothing."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.container import OWNER, Container

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path / "home")
    box.owner = box.init()
    root = box.nodes.user_root()
    box.a, box.b = (box.nodes.create("project", n, root, token=box.owner, **KW) for n in "ab")
    box.dir = tmp_path
    return box


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


def _h(token):
    return {"Authorization": f"Bearer {token.secret}"}


def _file(c, scope, name="a.pdf"):
    (c.dir / name).write_bytes(b"one")
    return c.store.add(file=Path(c.dir / name), scope=scope, token=c.owner, **KW)


def _since(c, seq):
    return [e for e in c.backend.audit_iter() if e["seq"] > seq]


def _taken(replace):
    return 409, json.dumps({"error": "name_taken", "replace": replace},
                           separators=(",", ":")).encode()


@pytest.mark.parametrize("act", ["move", "copy"])
@pytest.mark.parametrize("who", ["person", "agent"])
def test_a_silent_act_onto_a_taken_name_answers_409_and_moves_nothing(c, door, act, who):
    item, there = _file(c, c.a), _file(c, c.b)
    token = c.owner if who == "person" else c.auth.mint(
        principal="client", owner=OWNER, client="bot", role="operator", scopes=["*"],
        actor=OWNER, by_principal="interactive")
    seq = c.ledger.tail(1)[0]["seq"]
    r = door.post(f"/v1/items/{item.id}/{act}", headers=_h(token), json={"to": c.b.id})
    assert (r.status_code, r.content) == _taken(there.id if who == "person" else None)
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]
    assert c.store.get(item.id).scope == c.a.id


def test_a_move_that_no_longer_widens_by_the_second_leg_answers_409_and_moves_nothing(c, door):
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[c.b.id], **KW)
    item, there = _file(c, c.a), _file(c, c.b)
    url, body = f"/v1/items/{item.id}/move", {"to": c.b.id}
    first = door.post(url, headers=_h(c.owner), json=body).json()
    c.identity.revoke_user("bob", **KW)  # nobody new would see it now: the silent pass is due
    seq = c.ledger.tail(1)[0]["seq"]
    proof = {"challenge": first["challenge"], "proof": "button"}
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": proof})
    assert (r.status_code, r.content) == _taken(there.id)
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch"]
    assert c.store.get(item.id).scope == c.a.id
