# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""Two projects or two threads beside each other never bear the same name (rest.md §4,
`POST /v1/scopes`; v0.7 §AQ): a person's new one whose name a live place of its kind beside it
has is answered `409` `name_taken` if the caller holds `fetch`, else §3's refusal; each appends
§4's probe and nothing is made. Names compare with the ends' white space dropped, without regard
to case, in composed form. Places that already share a name stay."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from egzos._ids import ulid
from egzos.api.app import create_app
from egzos.cli import main
from egzos.container import OWNER, Container
from egzos.model import Node
from egzos.store.nodes import NameTaken, name_key

KW = {"actor": OWNER, "principal": "interactive"}
NAME_TAKEN = b'{"error":"name_taken"}'
NOT_FOUND = b'{"error":"not_found"}'


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    return box


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


def _auth(token):
    return {"Authorization": f"Bearer {token.secret}"}


def _make(door, token, kind, name, parent=None):
    body = {"type": kind, "name": name, **({"parent": parent} if parent else {})}
    return door.post("/v1/scopes", headers=_auth(token), json=body)


def test_a_name_already_beside_it_is_refused_and_nothing_is_made(c, door):
    assert _make(door, c.owner, "project", "Health").status_code == 200
    before = c.backend.list_nodes()
    for given in ("Health", "health", "HEALTH", "  health ", "health\u3000"):
        entries = c.ledger.tail(1)[-1]["seq"]
        r = _make(door, c.owner, "project", given)  # the owner holds `fetch`
        assert (r.status_code, r.content) == (409, NAME_TAKEN)
        assert r.headers["cache-control"] == "no-store"
        assert [e["event"] for e in c.ledger.tail(2) if e["seq"] > entries] == ["context.fetch"]
    assert c.backend.list_nodes() == before


def test_a_composed_and_a_decomposed_spelling_are_one_name(c, door):
    project = _make(door, c.owner, "project", "p").json()["node"]["id"]
    assert _make(door, c.owner, "thread", "Café", project).status_code == 200
    assert _make(door, c.owner, "thread", "café", project).content == NAME_TAKEN
    assert name_key(" Café ") == name_key("CAFÉ") == "café"


def test_the_same_name_under_another_parent_or_of_another_kind_is_made(c, door):
    a = _make(door, c.owner, "project", "a").json()["node"]["id"]
    b = _make(door, c.owner, "project", "b").json()["node"]["id"]
    assert _make(door, c.owner, "thread", "notes", a).status_code == 200
    assert _make(door, c.owner, "thread", "notes", b).status_code == 200
    assert _make(door, c.owner, "thread", "a").status_code == 200  # a thread named as a project
    assert _make(door, c.owner, "project", "notes", a).status_code == 200


def test_a_name_freed_by_a_removal_is_made_again(c, door):
    gone = _make(door, c.owner, "project", "old").json()["node"]["id"]
    assert door.delete(f"/v1/scopes/{gone}", headers=_auth(c.owner)).status_code == 200
    assert _make(door, c.owner, "project", "Old").status_code == 200


def test_places_that_already_share_a_name_stay_listed_and_removable(c, door):
    root = c.nodes.user_root()
    twins = [Node(id=ulid(), type="project", name="twin", parent=root.id)
             for _ in range(2)]
    for n in twins:  # as a container written before the rule holds them
        c.backend.put_node(n)
    listed = door.get("/v1/scopes", headers=_auth(c.owner)).json()["nodes"]
    assert {n["id"] for n in listed} >= {t.id for t in twins}
    assert _make(door, c.owner, "project", "twin").content == NAME_TAKEN
    assert door.delete(f"/v1/scopes/{twins[0].id}", headers=_auth(c.owner)).status_code == 200
    assert c.backend.get_node(twins[1].id) is not None


def test_two_makes_at_once_make_one(c, tmp_path, monkeypatch):
    """Two doors on one home: each reads the names beside it under the write lock; one is made."""
    other = Container(tmp_path)
    root = c.nodes.user_root()
    c.nodes.create("project", "same", root, token=c.owner, **KW)
    reads, list_nodes = [], other.backend.list_nodes

    def under_the_lock(*a, **kw):
        reads.append(other.backend._depth)
        return list_nodes(*a, **kw)

    monkeypatch.setattr(other.backend, "list_nodes", under_the_lock)
    with pytest.raises(NameTaken):
        other.nodes.create("project", "SAME", other.nodes.user_root(), token=c.owner, **KW)
    assert reads and all(depth > 0 for depth in reads)
    assert len([n for n in c.backend.list_nodes(parent=root.id) if n.name.lower() == "same"]) == 1


def test_the_refusals_of_today_come_before_it(c, door):
    mine = _make(door, c.owner, "project", "mine").json()["node"]["id"]
    other = _make(door, c.owner, "project", "other").json()["node"]["id"]
    assert _make(door, c.owner, "thread", "t", other).status_code == 200
    agent = c.auth.mint(principal="client", owner=OWNER, client="probe", role="contributor",
                        scopes=[mine], actor=OWNER, by_principal="interactive")
    r = _make(door, agent, "thread", "t", other)  # uncovered: §3's bytes, whatever is there
    assert (r.status_code, r.content) == (404, NOT_FOUND)
    assert _make(door, agent, "thread", "t", mine).status_code == 200
    assert _make(door, agent, "thread", "T", mine).content == NAME_TAKEN
    plain = c.auth.mint(principal="client", owner=OWNER, client="probe", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    assert _make(door, plain, "org", "o").content == NOT_FOUND  # above the floor, no `admin`


def test_a_caller_without_fetch_is_answered_as_a_refusal(c, door):
    mine = _make(door, c.owner, "project", "mine").json()["node"]["id"]
    blind = c.auth.mint(principal="client", owner=OWNER, client="b", role="contributor",
                        scopes=[mine], actor=OWNER, by_principal="interactive")
    blind.capabilities = ["remember"]  # may write, may not list places
    c.backend.put_token(blind)
    assert _make(door, blind, "thread", "t", mine).status_code == 200
    answers = []
    for parent in (mine, "nosuch"):  # a taken name, then a parent it does not cover
        before, entries = c.backend.list_nodes(), c.ledger.tail(1)[-1]["seq"]
        r = _make(door, blind, "thread", "T", parent)
        answers.append((r.status_code, r.content, sorted(r.headers.items())))
        assert c.backend.list_nodes() == before
        assert [e["event"] for e in c.ledger.tail(2) if e["seq"] > entries] == ["context.fetch"]
    assert answers[0] == answers[1] and answers[0][:2] == (404, NOT_FOUND)


def test_mk_prints_a_plain_line_on_the_refusal(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("EGZOS_HOME", str(tmp_path / ".egzos"))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    assert main(["mk", "project", "Health"]) == 0
    capsys.readouterr()
    assert main(["mk", "project", "health"]) == 1
    assert capsys.readouterr().out.strip() == (
        "a project named 'health' is already there; nothing was made")
    assert main(["--json", "mk", "project", " Health"]) == 1
    assert json.loads(capsys.readouterr().out) == {"error": "name_taken"}
