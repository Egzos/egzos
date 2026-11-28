# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""Who made a copy (storage.md §3.8, §4), read from the copy's own `item.copy` entry: an agent,
only where an agent's grant made it at the door. A person's copy, one a person approved or
confirmed, and a client container `Token`'s, minted with whatever owner, are not an agent's. Each
copy is made through the door; the postgres case runs when `EGZOS_TEST_POSTGRES` names a database,
on a schema and a role of its own, as `tests/test_home_binding.py`'s do."""

from __future__ import annotations

import contextlib
import os
import secrets
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from egzos import binding
from egzos.api.app import create_app
from egzos.container import OWNER, Container
from egzos.identity import Jwks
from egzos.store.deleted import agent_copy

POSTGRES = os.environ.get("EGZOS_TEST_POSTGRES")
EGZOS = "https://egzos.io"
ISSUER = "https://project.supabase.co/auth/v1"
KW = {"actor": OWNER, "principal": "interactive"}


@contextlib.contextmanager
def _database(monkeypatch):
    """A schema of its own, applied as the owner, named to the container with a role of its own."""
    from psycopg import connect
    from psycopg.conninfo import make_conninfo
    from psycopg.sql import SQL, Identifier, Literal

    from egzos.backends.postgres import apply_schema

    name, password = f"egzos_t_{secrets.token_hex(6)}", secrets.token_urlsafe(18)
    with connect(POSTGRES, autocommit=True) as owner:
        try:
            owner.execute(SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(Identifier(name),
                                                                        Literal(password)))
            apply_schema(owner, name, name)
            monkeypatch.setenv(binding.DATABASE_URL, make_conninfo(POSTGRES, user=name,
                                                                   password=password))
            monkeypatch.setattr(binding, "SCHEMA", name)
            yield
        finally:
            owner.execute(SQL("DROP SCHEMA IF EXISTS {0} CASCADE; DROP ROLE IF EXISTS {0}")
                          .format(Identifier(name)))


@pytest.fixture(params=["sqlite", "postgres"])
def c(request, tmp_path, monkeypatch):
    if request.param == "postgres" and not POSTGRES:
        pytest.skip("no postgres database is named (EGZOS_TEST_POSTGRES)")
    monkeypatch.delenv(binding.DATABASE_URL, raising=False)
    with _database(monkeypatch) if request.param == "postgres" else contextlib.nullcontext():
        box = Container(tmp_path)
        box.owner = box.init()
        yield box
        box.close()


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


@pytest.fixture
def sign(c, door):
    """Provider sign-ins: alice, an admin here, and the agent she registers at the door."""
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = {**jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True), "kid": "k1",
           "alg": "ES256"}
    c.set_config("identity.issuer", ISSUER, token=c.owner)
    c.set_config("identity.client_id", "box", token=c.owner)
    jwks = Jwks("x", fetch=lambda url: {"keys": [jwk]})
    c.identity._jwks_for = lambda url: jwks
    c.identity.grant_user("alice", name="Alice", role="admin", scopes=["*"], **KW)

    def headers(client_id="box"):
        now = int(time.time())
        claims = {"iss": ISSUER, "aud": "authenticated", "exp": now + 600, "iat": now,
                  "sub": "alice", "client_id": client_id,
                  "amr": [{"method": "otp", "timestamp": now - 30}]}
        value = jwt.encode(claims, key, algorithm="ES256", headers={"kid": "k1"})
        return {"Authorization": f"Bearer {value}", "Origin": EGZOS}

    agent = {"authorization_id": "auth-1", "client_id": "helper", "name": "Helper",
             "role": "operator", "scopes": ["*"]}
    _confirmed(door, "/v1/agents", headers(), agent)
    return headers


def _confirmed(door, path, headers, body=None):
    """Both legs, the second with the button, as a person's page sends them."""
    first = door.post(path, headers=headers, json=body).json()
    assert first["result"] == "confirm", first
    proof = {"challenge": first["challenge"], "proof": "button"}
    return door.post(path, headers=headers, json={**(body or {}), "confirm": proof}).json()


@pytest.fixture
def places(c, door, sign):
    """Two places, and bob, who sees only the second, so a copy into it widens; and a note."""
    a, b = (c.nodes.create("project", n, c.nodes.user_root(), token=c.owner, **KW) for n in "ab")
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[b.id], **KW)
    note = door.post("/v1/items", headers=sign(), json={"body": "a note", "scope": a.id})
    return a, b, note.json()["item"]["id"]


def _copy(door, headers, item_id, to):
    return door.post(f"/v1/items/{item_id}/copy", headers=headers, json={"to": to}).json()


def test_a_copy_an_agents_grant_made_at_the_door_is_an_agents(c, door, sign, places):
    a, _, note = places
    made = _copy(door, sign("helper"), note, a.id)["item"]["id"]
    entry = c.backend.copy_entry(made)
    assert (entry["event"], entry["actor"], entry["principal"], entry["details"]["for"]) == (
        "item.copy", "agent:helper", "client", "user:alice")
    assert agent_copy(entry) is True


def test_a_copy_a_person_made_is_not_an_agents(c, door, sign, places):
    a, _, note = places
    made = _copy(door, sign(), note, a.id)["item"]["id"]
    assert c.backend.copy_entry(made)["actor"] == "user:alice"
    assert agent_copy(c.backend.copy_entry(made)) is False


def test_a_container_token_minted_as_an_agent_with_a_client_principal_is_not_an_agent(
        c, door, places):
    a, _, note = places
    token = c.auth.mint(principal="client", owner="agent:helper", client="helper",
                        role="operator", scopes=["*"], actor=OWNER, by_principal="interactive")
    made = _copy(door, {"Authorization": f"Bearer {token.secret}"}, note, a.id)["item"]["id"]
    entry = c.backend.copy_entry(made)
    assert (entry["actor"], entry["principal"]) == ("agent:helper", "client")
    assert "for" not in entry["details"]
    assert agent_copy(entry) is False


def test_a_copy_an_agent_proposed_and_a_person_approved_is_the_persons(c, door, sign, places):
    _, b, note = places
    parked = _copy(door, sign("helper"), note, b.id)
    assert parked["result"] == "pending"
    made = _confirmed(door, f"/v1/pending/{parked['proposal']}/approve", sign())["item"]["id"]
    entry = c.backend.copy_entry(made)
    assert (entry["actor"], entry["principal"]) == ("user:alice", "interactive")
    assert agent_copy(entry) is False


def test_a_copy_a_person_confirmed_at_once_is_not_an_agents(c, door, sign, places):
    _, b, note = places
    made = _confirmed(door, f"/v1/items/{note}/copy", sign(), {"to": b.id})["item"]["id"]
    assert c.backend.copy_entry(made)["principal"] == "interactive"
    assert agent_copy(c.backend.copy_entry(made)) is False


def test_an_item_that_is_no_copy_has_no_copy_entry_and_reads_as_no_agents(c, places):
    _, _, note = places
    assert c.backend.copy_entry(note) is None
    assert agent_copy(None) is False


AGENTS = {"event": "item.copy", "actor": "agent:helper", "principal": "client",
          "details": {"from": "x", "for": "user:alice"}}


@pytest.mark.parametrize("change", [{"event": "item.move"}, {"principal": "interactive"},
                                    {"actor": "user:alice"}, {"actor": None},
                                    {"details": {"from": "x"}}, {"details": {"for": ""}},
                                    {"details": None}, {"actor": "agentx:helper"},
                                    {"actor": ["agent:helper"]}, {"details": ["for"]},
                                    {"details": {"for": 5}}],
                         ids=["event", "principal", "actor", "no-actor", "no-for", "empty-for",
                              "no-details", "actor-prefix", "actor-not-text", "details-not-a-map",
                              "for-not-text"])
def test_an_entry_missing_any_one_of_the_three_marks_of_an_agents_copy_is_not_one(change):
    assert agent_copy(AGENTS) is True
    assert agent_copy({**AGENTS, **change}) is False
