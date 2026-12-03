# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "The approve of a parked move or copy" (v0.7 §AV (e)), at the door and at the
lifeboat: an approve whose item meets a taken name moves nothing, leaves the proposal open, and
keeps the confirm unspent. At the door the name is checked on the first leg and before the
confirm is concluded, and a person's approve names the file to replace, which the confirm shows
and is bound to (§4.2 item 3)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.container import OWNER, Container
from egzos.identity import principal_id
from egzos.model import Token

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


def _parked(c, kind="move"):
    item = _file(c, c.a)
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    return item, getattr(c.trust, kind)(item, c.b, token=agent, actor="bot")["proposal"]["id"]


def _agent(c):
    """An agent's token, stored before the proposal is parked: who sees the target is bound."""
    agent = Token(id=principal_id("a1", "alice"), principal="client", owner="agent:a1",
                  client="a1", capabilities=["fetch", "remember", "organize"], scopes=["*"])
    c.backend.put_token(agent)
    return agent


def _kept(c, agent, scope, name="a.pdf"):
    """A file `agent`'s own upload wrote, kept, with the bytes `_file` writes."""
    return c.uploads.add_file(agent, scope=scope, name=name, mime="application/pdf",
                              data=b"one", key=None, tags=[])


def _since(c, seq):
    return [e for e in c.backend.audit_iter() if e["seq"] > seq]


def _events(c, name):
    return [e for e in c.backend.audit_iter() if e["event"] == name]


def _confirm(r):
    assert r.status_code == 200 and r.json()["result"] == "confirm", r.content
    return {"challenge": r.json()["challenge"], "proof": "button"}


def test_an_approve_name_taken_after_conclude_rolls_back_the_challenge(c, monkeypatch):
    door = TestClient(create_app(c))
    item, pid = _parked(c)
    # The check before the confirm is concluded is passed by, so that the one where it is
    # carried out answers: the confirm it spent rolls back with it.
    monkeypatch.setattr(c.trust, "approve_names", lambda *a, **kw: None)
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


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


def test_an_approve_onto_a_taken_name_opens_no_challenge_and_leaves_it_open(c, door):
    item, pid = _parked(c)
    there = _file(c, c.b)
    seq = c.ledger.tail(1)[0]["seq"]
    r = door.post(f"/v1/pending/{pid}/approve", headers=_h(c.owner))
    assert (r.status_code, r.json()) == (409, {"error": "name_taken", "replace": there.id})
    probe = _since(c, seq)
    assert [e["event"] for e in probe] == ["context.fetch"]
    assert "confirm_for" not in probe[0]["details"]  # a probe, not a first leg
    assert c.backend.get_proposal(pid)["status"] == "open"
    assert c.store.get(item.id).scope == c.a.id


def test_a_name_taken_between_the_legs_spends_nothing(c, door):
    item, pid = _parked(c)
    url = f"/v1/pending/{pid}/approve"
    proof = _confirm(door.post(url, headers=_h(c.owner)))
    there = _file(c, c.b)
    seq = c.ledger.tail(1)[0]["seq"]
    r = door.post(url, headers=_h(c.owner), json={"confirm": proof})
    assert (r.status_code, r.json()) == (409, {"error": "name_taken", "replace": there.id})
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch"]  # no `step_up`
    assert c.backend.get_proposal(pid)["status"] == "open"


@pytest.mark.parametrize("kind", ["move", "copy"])
def test_an_approve_with_replace_names_it_on_the_first_leg_and_lands(c, door, kind):
    item, pid = _parked(c, kind)
    there = _file(c, c.b)
    url, body = f"/v1/pending/{pid}/approve", {"replace": there.id}
    first = door.post(url, headers=_h(c.owner), json=body)
    shown = {"item": there.id, "name": "a.pdf"}
    assert first.json()["replaces_file"] == shown
    assert _events(c, "context.fetch")[-1]["details"]["replaces_file"] == shown
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": _confirm(first)})
    assert r.status_code == 200 and r.json()["result"] == "executed", r.content
    landed = r.json()["item"]["id"]
    assert landed == item.id if kind == "move" else landed != item.id
    assert _events(c, f"item.{kind}")[-1]["details"]["replaces"] == there.id
    assert _events(c, "item.tombstone")[-1]["details"]["replaced_by"] == landed
    assert c.store.get(there.id) is None and c.store.get(landed).scope == c.b.id


def test_an_approve_is_bound_to_its_replace(c, door):
    item, pid = _parked(c)
    there = _file(c, c.b)
    url, body = f"/v1/pending/{pid}/approve", {"replace": there.id}
    proof = _confirm(door.post(url, headers=_h(c.owner), json=body))
    seq = c.ledger.tail(1)[0]["seq"]
    # Dropped on a name still taken: the name is checked first, and nothing is spent.
    r = door.post(url, headers=_h(c.owner), json={"confirm": proof})
    assert (r.status_code, r.json()) == (409, {"error": "name_taken", "replace": there.id})
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch"]
    # The file it named gone between the legs: the confirm no longer fits.
    c.backend.tombstone(there.id)
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": proof})
    assert r.json()["result"] == "confirm" and "replaces_file" not in r.json()
    step = _events(c, "step_up")[-1]["details"]
    assert (step["outcome"], step["reason"]) == ("refused", "mismatch")
    assert c.store.get(item.id).scope == c.a.id


def test_an_approved_copy_with_replace_same_bytes_are_kept(c, door):
    agent = _agent(c)
    _item, pid = _parked(c, "copy")
    there = _kept(c, agent, c.b)
    url, body = f"/v1/pending/{pid}/approve", {"replace": there.id}
    first = door.post(url, headers=_h(c.owner), json=body)
    r = door.post(url, headers=_h(c.owner), json={**body, "confirm": _confirm(first)})
    sha = r.json()["item"]["content"]["sha256"]
    assert c.store.get(there.id) is None and c.blobs.get(sha) == b"one"
    assert c.backend.get_deleted(sha) is None and not _events(c, "blob.delete")


def test_a_replace_on_a_proposal_of_two_items_does_not_count(c, door):
    one, pid = _parked(c)
    two = c.backend.get(one.id)
    two.id, two.content = "i-second", {**two.content, "filename": "b.pdf"}
    c.backend.put(two)
    p = c.backend.get_proposal(pid)
    p["items"] = [one.id, two.id]
    p["manifest"] = c.trust.manifest_hash(p["items"], c.b.id, c.trust.audience(c.b))
    c.backend.put_proposal(p)
    there = _file(c, c.b)
    r = door.post(f"/v1/pending/{pid}/approve", headers=_h(c.owner), json={"replace": there.id})
    assert (r.status_code, r.json()) == (409, {"error": "name_taken", "replace": None})
    assert c.store.get(there.id) is not None


def test_a_stale_proposal_with_a_taken_name_concludes_stale_at_the_door(c, door):
    _item, pid = _parked(c)
    _file(c, c.b)
    c.identity.grant_user("carol", name="Carol", role="reader", scopes=[c.b.id], **KW)
    url = f"/v1/pending/{pid}/approve"
    r = door.post(url, headers=_h(c.owner), json={"confirm": _confirm(
        door.post(url, headers=_h(c.owner)))})
    assert r.json() == {"result": "stale"} and c.backend.get_proposal(pid)["status"] == "stale"


@pytest.mark.parametrize("leg", ["first", "second"])
def test_a_place_no_longer_covered_under_the_lock_answers_the_refusal(c, door, monkeypatch, leg):
    item, pid = _parked(c)
    url = f"/v1/pending/{pid}/approve"
    body = {"confirm": _confirm(door.post(url, headers=_h(c.owner)))} if leg == "second" else {}
    _file(c, c.b)
    seq = c.ledger.tail(1)[0]["seq"]
    monkeypatch.setattr(c.trust, "covers_now", lambda token, node: node.id != c.b.id)
    r = door.post(url, headers=_h(c.owner), json=body)
    assert r.status_code == 404 and not _events(c, "step_up")
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch"]
    assert c.backend.get_proposal(pid)["status"] == "open" and c.store.get(item.id).scope == c.a.id


def test_a_deny_takes_no_replace(c, door):
    _item, pid = _parked(c)
    r = door.post(f"/v1/pending/{pid}/deny", headers=_h(c.owner), json={"replace": "x"})
    assert r.status_code == 400 and c.backend.get_proposal(pid)["status"] == "open"
