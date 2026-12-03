# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "The approve of a parked move or copy" (v0.7 §AV (e)), at the door and at the
lifeboat: an approve whose item meets a taken name where it is carried out moves nothing, leaves
the proposal open, and keeps the confirm unspent."""

from __future__ import annotations

import re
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
    box.identity.grant_user("bob", name="Bob", role="reader", scopes=[box.b.id], **KW)
    box.dir = tmp_path
    return box


def _h(token):
    return {"Authorization": f"Bearer {token.secret}"}


def _file(c, scope, name="a.pdf"):
    (c.dir / name).write_bytes(b"one")
    return c.store.add(file=Path(c.dir / name), scope=scope, token=c.owner, **KW)


def _parked(c):
    item = _file(c, c.a)
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    return item, c.trust.move(item, c.b, token=agent, actor="bot")["proposal"]["id"]


def test_an_approve_name_taken_after_conclude_rolls_back_the_challenge(c):
    door = TestClient(create_app(c))
    item, pid = _parked(c)
    url = f"/v1/pending/{pid}/approve"
    first = door.post(url, headers=_h(c.owner)).json()
    there = _file(c, c.b)
    seq = c.ledger.tail(1)[0]["seq"]
    proof = {"confirm": {"challenge": first["challenge"], "proof": "button"}}
    r = door.post(url, headers=_h(c.owner), json=proof)
    assert (r.status_code, r.json()) == (409, {"error": "name_taken", "replace": None})
    after = [e["event"] for e in c.backend.audit_iter() if e["seq"] > seq]
    assert after == ["context.fetch"]  # no `step_up`: the confirm was not spent
    assert c.backend.get_proposal(pid)["status"] == "open"
    assert c.store.get(item.id).scope == c.a.id
    c.backend.tombstone(there.id)
    r = door.post(url, headers=_h(c.owner), json=proof)  # the same proof still concludes
    assert r.json()["result"] == "executed" and c.store.get(item.id).scope == c.b.id


def test_a_lifeboat_approve_onto_a_taken_name_is_refused_and_stays_open(c, monkeypatch):
    from egzos.web.app import Lifeboat
    from egzos.web.app import create_app as lifeboat_app

    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "0")
    item, pid = _parked(c)
    _file(c, c.b)
    origin = "http://testserver"
    boat = Lifeboat(c, key="k" * 32, host="testserver")
    client = TestClient(lifeboat_app(boat, origin), base_url=origin)
    assert client.get(f"/?k={boat.key}", follow_redirects=False).status_code == 303

    def post(data):
        return client.post(f"/pending/{pid}", data={**data, "csrf": boat.form_key},
                           headers={"Origin": origin}, follow_redirects=False)

    armed = post({"step": "arm"})
    token = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    post({"step": "confirm", "arm": token, "mode": "window"})
    assert c.backend.get_proposal(pid)["status"] == "open"
    assert c.store.get(item.id).scope == c.a.id
    step = [e["details"] for e in c.ledger.tail(20) if e["event"] == "step_up"][-1]
    assert (step["outcome"], step["reason"], step["error"]) == (
        "closed", "refused", "ApproveNameTaken")
