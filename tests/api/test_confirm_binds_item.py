# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.2 item 3: every confirm on an item is bound to the item's `lifecycle.version`,
`scope` and `trust.status` as the first leg read them. A second leg that reads any of the three
changed concludes `mismatch`, changes nothing, and answers a fresh first leg. The terminal's and
the lifeboat's approve of a proposal is bound the same way, to the items as the page read them."""

from __future__ import annotations

import json
import re

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.confirm import item_binding
from egzos.container import OWNER, Container
from egzos.trust import TrustError

KW = {"actor": OWNER, "principal": "interactive"}
ACTS = ("promote", "tombstone", "move", "copy", "approve")


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    return box


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


def _h(token):
    return {"Authorization": f"Bearer {token.secret}"}


def _events(c, name):
    return [e for e in c.ledger.tail(2000) if e["event"] == name]


def _agent(c):
    return c.auth.mint(principal="client", owner=OWNER, client="agent", role="curator",
                       scopes=["*"], actor=OWNER, by_principal="interactive")


def _bump(c, item_id):
    """The item's version moves and nothing else does: its scope and status stay."""
    item = c.backend.get(item_id)
    item.lifecycle["version"] = item.lifecycle.get("version", 1) + 1
    c.backend.put(item)


class Act:
    """One act on an item at the door: its route, its body, the item it binds, the change
    between the legs that moves the binding, and what shows that it landed."""

    def __init__(self, c, door, name):
        self.c, self.door, self.name = c, door, name
        root = c.nodes.user_root()
        nk = {"token": c.owner, **KW}
        self.mine = c.nodes.create("project", "mine", root, **nk)
        self.ours = c.nodes.create("project", "ours", root, **nk)
        self.other = c.nodes.create("project", "other", root, **nk)
        c.identity.grant_user("bob", name="Bob", role="reader", scopes=[self.ours.id], **KW)
        self.note = c.store.add(body="a note", scope=self.mine, **nk)
        self.body, self.method = {}, "POST"
        if name == "promote":
            self.url = f"/v1/items/{self.note.id}/promote"
        elif name == "tombstone":
            c.trust.promote(self.note, token=c.owner, actor=OWNER)
            self.url, self.method = f"/v1/items/{self.note.id}", "DELETE"
        elif name in ("move", "copy"):
            self.url, self.body = f"/v1/items/{self.note.id}/{name}", {"to": self.ours.id}
        else:
            self.pid = door.post(f"/v1/items/{self.note.id}/move", headers=_h(_agent(c)),
                                 json={"to": self.ours.id}).json()["proposal"]
            self.url = f"/v1/pending/{self.pid}/approve"

    def leg(self, confirm=None):
        body = {**self.body, **({"confirm": confirm} if confirm else {})}
        return self.door.request(self.method, self.url, headers=_h(self.c.owner),
                                 json=body or None)

    def change(self):
        """Between the legs: a move for a promote and a tombstone (`scope`), a promote for a
        move, a copy and an approve (`trust.status` and the version)."""
        if self.name in ("promote", "tombstone"):
            self.c.trust.move(self.c.store.get(self.note.id), self.other, token=self.c.owner,
                              actor=OWNER)
        else:
            self.c.trust.promote(self.c.store.get(self.note.id), token=self.c.owner,
                                 actor=OWNER)

    def landed(self):
        return {"promote": lambda: _events(self.c, "approval.promote"),
                "tombstone": lambda: _events(self.c, "item.tombstone"),
                "move": lambda: _events(self.c, "item.move"),
                "copy": lambda: _events(self.c, "item.copy"),
                "approve": lambda: _events(self.c, "approval.execute")}[self.name]()


def _first(r):
    assert r.status_code == 200 and r.json()["result"] == "confirm", r.content
    return r.json()["challenge"]


def _button(challenge):
    return {"challenge": challenge, "proof": "button"}


@pytest.mark.parametrize("name", ACTS)
def test_an_act_after_the_item_changed_between_the_legs_concludes_mismatch(c, door, name):
    act = Act(c, door, name)
    challenge = _first(act.leg())
    act.change()
    before = len(act.landed())
    again = act.leg(_button(challenge))
    assert _first(again) != challenge  # a fresh first leg, as the item now stands
    refused = _events(c, "step_up")[-1]["details"]
    assert (refused["outcome"], refused["reason"]) == ("refused", "mismatch")
    assert len(act.landed()) == before
    if name == "approve":
        assert c.backend.get_proposal(act.pid)["status"] == "open"
    if name == "tombstone":
        assert c.store.get(act.note.id) is not None
    # The fresh leg is bound to the item as it now stands, and concludes.
    assert act.leg(_button(_first(again))).status_code == 200
    assert len(act.landed()) == before + 1


@pytest.mark.parametrize("name", ACTS)
def test_an_act_on_an_unchanged_item_concludes(c, door, name):
    act = Act(c, door, name)
    r = act.leg(_button(_first(act.leg())))
    assert r.status_code == 200 and r.json()["result"] != "confirm", r.content
    assert _events(c, "step_up")[-1]["details"]["outcome"] == "confirmed"
    assert act.landed()


@pytest.mark.parametrize("name", ("promote", "approve"))
def test_a_version_bump_alone_between_the_legs_concludes_mismatch(c, door, name):
    act = Act(c, door, name)
    challenge = _first(act.leg())
    was = c.store.get(act.note.id)
    _bump(c, act.note.id)
    now = c.store.get(act.note.id)
    assert (now.scope, now.status) == (was.scope, was.status)
    _first(act.leg(_button(challenge)))
    assert _events(c, "step_up")[-1]["details"]["reason"] == "mismatch"
    assert not act.landed()


def test_a_deny_is_bound_to_no_item(c, door):
    """A denial moves nothing: an item changed between its legs does not stop it."""
    act = Act(c, door, "approve")
    deny = f"/v1/pending/{act.pid}/deny"
    challenge = _first(door.post(deny, headers=_h(c.owner)))
    _bump(c, act.note.id)
    r = door.post(deny, headers=_h(c.owner), json={"confirm": _button(challenge)})
    assert r.json() == {"result": "denied"}


def test_the_binding_reads_each_item_in_the_order_given(c):
    nk = {"token": c.owner, **KW}
    a, b = c.store.add(body="a", **nk), c.store.add(body="b", **nk)
    one = item_binding([a.id, b.id], c.backend.get)
    assert one == item_binding([a.id, b.id], c.backend.get)
    assert one != item_binding([b.id, a.id], c.backend.get)
    assert one != item_binding([a.id, b.id], c.backend.get, to="x")
    assert one == item_binding([a.id, b.id], c.backend.get, to=None)  # None binds nothing
    _bump(c, b.id)
    assert one != item_binding([a.id, b.id], c.backend.get)
    assert item_binding(["gone"], c.backend.get) != item_binding(["also gone"], c.backend.get)


# -- the terminal's and the lifeboat's approve (presence) ------------------------------------------
def _parked(c):
    """A note in a private project, and an agent's widening move of it parked as a proposal."""
    root = c.nodes.user_root()
    nk = {"token": c.owner, **KW}
    mine = c.nodes.create("project", "mine", root, **nk)
    ours = c.nodes.create("project", "ours", root, **nk)
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[ours.id], **KW)
    note = c.store.add(body="a note", scope=mine, **nk)
    pid = c.trust.move(note, ours, token=_agent(c), actor=OWNER)["proposal"]["id"]
    return note, mine, pid


def test_execute_refuses_items_changed_since_the_page_read_them(c):
    note, mine, pid = _parked(c)
    p = c.backend.get_proposal(pid)
    bound = item_binding(p["items"], c.backend.get)
    _bump(c, note.id)
    with pytest.raises(TrustError, match="changed since it was armed"):
        c.trust.execute(pid, token=c.owner, actor=OWNER, bound=bound)
    assert c.backend.get_proposal(pid)["status"] == "open"
    assert c.store.get(note.id).scope == mine.id and not _events(c, "approval.execute")
    c.trust.execute(pid, token=c.owner, actor=OWNER,
                    bound=item_binding(p["items"], c.backend.get))
    assert c.backend.get_proposal(pid)["status"] == "executed"


def test_a_presence_approve_after_the_item_changed_is_refused_and_stays_open(
        tmp_path, monkeypatch, capsys):
    """`egzoscore trust approve`: the item changes while the presence page waits; the approve is
    refused, the proposal stays open, nothing moves, and the presence layer records it."""
    from egzos.authz.presence import Presence
    from egzos.cli import main

    monkeypatch.setenv("EGZOS_HOME", str(tmp_path / ".egzos"))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    box = Container(tmp_path / ".egzos")
    box.owner = box.require_token()
    note, mine, pid = _parked(box)
    box.close()

    def require(self, act, *, decide=None, **kw):
        changed = Container(tmp_path / ".egzos")
        _bump(changed, note.id)  # while the page waits
        changed.close()
        decide("approved", False, None)
        return "approved"

    monkeypatch.setattr(Presence, "require", require)
    capsys.readouterr()
    assert main(["--json", "trust", "approve", pid]) == 1
    assert json.loads(capsys.readouterr().out) == {"error": "changed since it was armed"}
    after = Container(tmp_path / ".egzos")
    assert after.backend.get_proposal(pid)["status"] == "open"
    assert after.store.get(note.id).scope == mine.id
    step = [e["details"] for e in after.ledger.tail(20) if e["event"] == "step_up"][-1]
    assert (step["outcome"], step["reason"]) == ("closed", "refused")
    after.close()


def test_a_lifeboat_approve_after_the_item_changed_re_arms_and_stays_open(tmp_path, monkeypatch):
    from egzos.web.app import Lifeboat
    from egzos.web.app import create_app as lifeboat_app

    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "0")
    box = Container(tmp_path / "home")
    box.owner = box.init()
    note, mine, pid = _parked(box)
    origin = "http://testserver"
    boat = Lifeboat(box, key="k" * 32, host="testserver")
    client = TestClient(lifeboat_app(boat, origin), base_url=origin)
    assert client.get(f"/?k={boat.key}", follow_redirects=False).status_code == 303

    def post(data):
        return client.post(f"/pending/{pid}", data={**data, "csrf": boat.form_key},
                           headers={"Origin": origin}, follow_redirects=False)

    armed = post({"step": "arm"})
    token = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    _bump(box, note.id)
    post({"step": "confirm", "arm": token, "mode": "window"})
    assert box.backend.get_proposal(pid)["status"] == "open"  # re-arms; nothing executed
    assert box.store.get(note.id).scope == mine.id
