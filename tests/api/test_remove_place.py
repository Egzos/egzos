# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A person removes an empty project or thread (rest.md §4.8, v0.7 §AO): at once where it is
empty, `409 not_empty` with one body for every other covered place; a removed place is read by
nothing, and nothing lands in it."""

from __future__ import annotations

import hashlib
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.container import OWNER, Container
from egzos.identity import Jwks
from egzos.model import now_iso
from egzos.store.items import StoreError
from egzos.store.nodes import StructureError
from egzos.trust import TrustError

KW = {"actor": OWNER, "principal": "interactive"}
NOT_FOUND = b'{"error":"not_found"}'
NOT_EMPTY = b'{"error":"not_empty"}'
DATA = b"a file\n"
SHA = hashlib.sha256(DATA).hexdigest()
ISSUER = "https://project.supabase.co/auth/v1"


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    return box


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


@pytest.fixture
def notes(c):
    return c.nodes.create("project", "notes", c.nodes.user_root(), token=c.owner, **KW)


@pytest.fixture
def sign(c):
    """Provider sign-ins (identity.md §3): alice and bob, operators here; alice's agent a1 and
    her terminal t1, each over every place."""
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = {**jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True), "kid": "k1",
           "alg": "ES256"}
    c.set_config("identity.issuer", ISSUER, token=c.owner)
    c.set_config("identity.client_id", "box", token=c.owner)
    jwks = Jwks("x", fetch=lambda url: {"keys": [jwk]})
    c.identity._jwks_for = lambda url: jwks
    c.identity.grant_user("alice", name="alice", role="operator", scopes=["*"], **KW)
    for client_id, kind in (("a1", "agent"), ("t1", "terminal")):
        c.backend.put_agent_registration({
            "client_id": client_id, "sub": "alice", "name": client_id, "kind": kind,
            "scopes": ["*"], "capabilities": ["fetch", "remember", "organize"],
            "created_at": "2026-10-23T00:00:00Z", "revoked": False})

    def headers(sub, client_id="box"):
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": "authenticated", "exp": now + 600, "iat": now,
                  "sub": sub, "client_id": client_id}
        value = jwt.encode(claims, key, algorithm="ES256", headers={"kid": "k1"})
        return {"Authorization": f"Bearer {value}"}

    return headers


def _auth(token):
    return token if isinstance(token, dict) else {"Authorization": f"Bearer {token.secret}"}


def _rm(door, token, node_id, body=None):
    return door.request("DELETE", f"/v1/scopes/{node_id}", headers=_auth(token), json=body)


def _events(c, name):
    return [e for e in c.ledger.tail(2000) if e["event"] == name]


def _upload(door, token, scope, *, staged=False):
    body = {"scope": scope, "name": "f.txt", "mime": "text/plain", "size": len(DATA),
            "sha256": SHA}
    uid = door.post("/v1/uploads", headers=_auth(token), json=body).json()["upload"]
    if staged:
        assert door.put(f"/v1/uploads/{uid}", headers=_auth(token), content=DATA).status_code == 200
    return uid


def _removed_artifact(c, door, scope, purge_after):
    uid = _upload(door, c.owner, scope, staged=True)
    item = door.post("/v1/items", headers=_auth(c.owner),
                     json={"kind": "artifact", "upload": uid}).json()["item"]
    assert c.backend.tombstone(item["id"])
    c.backend.put_deleted({"sha256": SHA, "purge_after": purge_after, "settled": True,
                           "purged": False, "item": item["id"], "delete": 1, "actor": OWNER,
                           "principal": "interactive"})


def _mark_removed(c, node):
    """The place marked removed as the route marks it, the caller keeping its stale copy."""
    c.backend.put_node(type(node).from_dict({**node.to_dict(), "removed_at": now_iso()}))


# -- an empty place goes at once -------------------------------------------------------------------
def test_an_empty_place_is_removed_and_no_read_finds_it(c, door, notes):
    r = _rm(door, c.owner, notes.id)
    assert (r.status_code, r.json()) == (200, {"result": "removed"})
    [entry] = _events(c, "node.remove")
    assert (entry["subject"], entry["scope"], entry["details"]["type"],
            entry["details"]["name"]) == (notes.id, c.nodes.user_root().id, "project", "notes")
    assert c.backend.get_node(notes.id) is None
    assert notes.id not in {n.id for n in c.backend.list_nodes()}
    assert notes.id not in {n["id"] for n in door.get("/v1/scopes",
                                                      headers=_auth(c.owner)).json()["nodes"]}
    assert _rm(door, c.owner, notes.id).content == NOT_FOUND
    assert _events(c, "node.create")  # the ledger keeps what was made


@pytest.mark.parametrize("root", ["inbox", "user", "global"])
def test_inits_places_are_never_removed(c, door, root):
    find = {"inbox": c.nodes.inbox, "user": c.nodes.user_root, "global": c.nodes.global_root}
    node = find[root]()
    r = _rm(door, c.owner, node.id)
    assert (r.status_code, r.content) == (409, NOT_EMPTY)
    assert c.backend.get_node(node.id) is not None


@pytest.mark.parametrize("cause", ["item", "place", "held", "orphan", "proposal", "deleted",
                                   "no_place_for_deleted_bytes"])
def test_a_place_that_is_not_empty_answers_one_409(c, door, notes, monkeypatch, cause):
    if cause == "item":
        door.post("/v1/items", headers=_auth(c.owner), json={"body": "x", "scope": notes.id})
    elif cause == "place":
        c.nodes.create("thread", "t", notes, token=c.owner, **KW)
    elif cause == "held":
        _upload(door, c.owner, notes.id)
    elif cause == "orphan":
        record = c.backend.get_upload(_upload(door, c.owner, notes.id, staged=True))
        c.backend.put_upload({**record, "expires_at": "2000-01-01T00:00:00Z"})
    elif cause == "proposal":
        c.backend.put_proposal({"id": "p1", "status": "open", "kind": "move", "items": [],
                                "from": c.nodes.inbox().id, "to": notes.id})
    else:
        _removed_artifact(c, door, notes.id, "2999-01-01T00:00:00Z")
        if cause == "no_place_for_deleted_bytes":
            _removed_artifact(c, door, notes.id, "2000-01-01T00:00:00Z")
            monkeypatch.setattr(c.backend, "deleted_ready", lambda *a: False)
    r = _rm(door, c.owner, notes.id)
    assert (r.status_code, r.content) == (409, NOT_EMPTY)
    assert c.backend.get_node(notes.id) is not None and not _events(c, "node.remove")


def test_a_removed_artifact_past_its_30_days_does_not_stop_it(c, door, notes):
    _removed_artifact(c, door, notes.id, "2000-01-01T00:00:00Z")
    assert _rm(door, c.owner, notes.id).json() == {"result": "removed"}


# -- who may remove it -----------------------------------------------------------------------------
def test_an_agent_and_a_container_token_are_refused_before_any_body(c, door, notes, sign):
    machine = c.auth.mint(principal="client", owner=OWNER, client="agent", role="operator",
                          scopes=["*"], actor=OWNER, by_principal="interactive")
    for token in (sign("alice", "a1"), machine):
        r = door.request("DELETE", f"/v1/scopes/{notes.id}", headers=_auth(token),
                         content=b"not json")
        assert (r.status_code, r.content) == (404, NOT_FOUND)
    assert c.backend.get_node(notes.id) is not None


def test_a_terminal_removes_an_empty_place_at_once(c, door, notes, sign):
    assert _rm(door, sign("alice", "t1"), notes.id).json() == {"result": "removed"}
    [entry] = _events(c, "node.remove")
    assert (entry["actor"], entry["details"].get("terminal")) == ("user:alice", "t1")


@pytest.mark.parametrize("access", ["grant", "registration", "token"])
def test_a_place_anothers_access_names_is_not_removed_here(c, door, notes, sign, access):
    if access == "grant":
        c.identity.grant_user("bob", name="bob", role="reader", scopes=[notes.id], **KW)
    elif access == "registration":
        c.backend.put_agent_registration({
            "client_id": "b1", "sub": "bob", "name": "b1", "scopes": [notes.id],
            "capabilities": ["fetch"], "created_at": "2026-10-23T00:00:00Z", "revoked": False})
    else:
        c.auth.mint(principal="client", owner=OWNER, client="agent", role="reader",
                    scopes=[notes.id], actor=OWNER, by_principal="interactive")
    r = _rm(door, sign("alice"), notes.id)
    assert (r.status_code, r.content) == (409, NOT_EMPTY)


def test_a_place_named_only_by_the_callers_own_registration_goes_at_once(c, door, notes, sign):
    c.backend.put_agent_registration({
        "client_id": "a2", "sub": "alice", "name": "a2", "scopes": [notes.id],
        "capabilities": ["fetch", "remember"], "created_at": "2026-10-23T00:00:00Z",
        "revoked": False})
    assert _rm(door, sign("alice"), notes.id).json() == {"result": "removed"}
    a2 = sign("alice", "a2")  # what names the removed place covers nothing there
    assert door.get(f"/v1/scopes?under={notes.id}", headers=a2).content == NOT_FOUND
    r = door.post("/v1/items", headers=a2, json={"body": "x", "scope": notes.id})
    assert (r.status_code, r.content) == (404, NOT_FOUND)


# -- nothing lands in a removed place --------------------------------------------------------------
def test_no_write_lands_in_a_removed_place(c, door, notes):
    item = c.store.add(body="x", scope=c.nodes.inbox(), token=c.owner, **KW)
    uid = _upload(door, c.owner, notes.id, staged=True)
    stale = c.backend.get_node(notes.id)
    _mark_removed(c, stale)
    for act in (c.trust.move, c.trust.copy):
        with pytest.raises(TrustError):
            act(item, stale, token=c.owner, actor=OWNER)
    with pytest.raises(TrustError), c.backend.atomic():
        c.trust.confirmed(item, stale, token=c.owner, actor=OWNER, act="move", delta=[],
                          step_up=None)
    with pytest.raises(StoreError):
        c.store.add(body="y", scope=stale, token=c.owner, **KW)
    with pytest.raises(StructureError):
        c.nodes.create("thread", "t", stale, token=c.owner, **KW)
    assert c.uploads.item(c.owner, uid, scope=None, key=None, tags=[]) is None
    assert c.store.get(item.id).scope == c.nodes.inbox().id
    assert not c.backend.query([notes.id], include_tombstoned=True)
    assert not c.backend.list_nodes(parent=notes.id)
    r = door.post("/v1/items", headers=_auth(c.owner), json={"body": "z", "scope": notes.id})
    assert (r.status_code, r.content) == (404, NOT_FOUND)


def test_an_approved_proposal_lands_nothing_in_a_removed_place(c, notes):
    item = c.store.add(body="x", scope=c.nodes.inbox(), token=c.owner, **KW)
    c.backend.put_proposal({"id": "p1", "status": "open", "kind": "move", "items": [item.id],
                            "from": item.scope, "to": notes.id, "manifest": ""})
    _mark_removed(c, notes)
    with pytest.raises(TrustError):
        c.trust.execute("p1", token=c.owner, actor=OWNER)
    assert c.store.get(item.id).scope == item.scope


def test_the_log_keeps_a_removed_places_lines_for_one_who_covers_its_parent(c, door, sign):
    root = c.nodes.user_root().id
    made = door.post("/v1/scopes", headers=sign("alice", "a1"),
                     json={"type": "thread", "name": "t"}).json()["node"]
    assert _rm(door, sign("alice"), made["id"]).json() == {"result": "removed"}
    lines = door.get("/v1/agents/a1/log", headers=sign("alice")).json()["entries"]
    assert ("node.create", made["id"], root) in {(e["event"], e["subject"], e["scope"])
                                                 for e in lines}
    c.identity.grant_user("alice", name="alice", role="operator", scopes=[c.nodes.inbox().id],
                          **KW)  # over the inbox only: the parent is not hers to read now
    assert door.get("/v1/agents/a1/log", headers=sign("alice")).json()["entries"] == []


def test_a_copys_staged_bytes_stay_staged_once_its_sources_place_is_removed(
        c, door, notes, sign, older_agent_file):
    source = older_agent_file(c.uploads, c.identity.verify(
        sign("alice", "a1")["Authorization"].removeprefix("Bearer ")), notes, DATA)
    copy = c.trust.copy(source, c.nodes.inbox(), token=c.owner, actor=OWNER)["item"]
    assert c.backend.tombstone(source.id)
    assert _rm(door, c.owner, notes.id).json() == {"result": "removed"}
    assert c.uploads._staged_at(SHA) == {copy.id}
