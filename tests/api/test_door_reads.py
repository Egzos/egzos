# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The door reads the container's settings once a request, before its route (rest.md §2): the
origins and the credential's checks take their values from that one read, and a setting changed
since the last request is seen by the next one."""

from __future__ import annotations

import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.container import OWNER, Container
from egzos.identity import Jwks

EGZOS = "https://egzos.io"
ISSUER = "https://project.supabase.co/auth/v1"
KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = {**jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True), "kid": "k1",
           "alg": "ES256"}
    box.set_config("identity.issuer", ISSUER, token=box.owner)
    box.set_config("identity.client_id", "box", token=box.owner)
    box.set_config("identity.browser_origins", EGZOS, token=box.owner)
    jwks = Jwks("x", fetch=lambda url: {"keys": [jwk]})
    box.identity._jwks_for = lambda url: jwks
    box.identity.grant_user("alice", name="Alice", role="admin", scopes=["*"], **KW)
    for client_id, kind in (("tool", "agent"), ("laptop", "terminal")):
        box.backend.put_agent_registration({
            "client_id": client_id, "sub": "alice", "kind": kind, "name": client_id,
            "capabilities": ["fetch"], "scopes": ["*"], "created_at": "2026-10-23T00:00:00Z",
            "revoked": False})
    box.key = key
    return box


def _bearer(c, client_id):
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": "authenticated", "exp": now + 600, "iat": now,
              "sub": "alice", "client_id": client_id}
    value = jwt.encode(claims, c.key, algorithm="ES256", headers={"kid": "k1"})
    return {"Authorization": f"Bearer {value}", "Origin": EGZOS}


def _reads(c, monkeypatch, run):
    """The backend's public methods a run calls, in order."""
    seen: list[str] = []
    with monkeypatch.context() as m:
        for name in dir(type(c.backend)):
            real = getattr(c.backend, name)
            if name.startswith("_") or not callable(real):
                continue

            def counted(*a, _real=real, _name=name, **k):
                seen.append(_name)
                return _real(*a, **k)
            m.setattr(c.backend, name, counted)
        out = run()
    return seen, out


GRANT = ["get_user_grant"]
REGISTERED = ["list_agent_registrations", "get_agent_registration", "get_user_grant",
              "get_agent_registration"]
HELD = ["throttle_count", "throttle_count"]


@pytest.mark.parametrize(("client_id", "origin", "expected"), [
    ("box", True, ["get_config", *HELD, *GRANT]),
    ("tool", True, ["get_config", *HELD, *REGISTERED]),
    ("laptop", True, ["get_config", *HELD, *REGISTERED]),
    ("box", False, [*HELD, "get_config", *GRANT]),
])
def test_a_request_reads_the_settings_once_before_its_route(c, monkeypatch, client_id, origin,
                                                            expected):
    door = TestClient(create_app(c))
    headers = _bearer(c, client_id)
    if not origin:
        del headers["Origin"]
    # A path no route declares: what is read is the door's alone.
    seen, r = _reads(c, monkeypatch, lambda: door.get("/v1/no-such-route", headers=headers))
    assert r.status_code == 404
    assert r.headers.get("access-control-allow-origin") == (EGZOS if origin else None)
    assert seen == expected


def test_a_setting_changed_between_two_requests_is_seen_by_the_second(c):
    door = TestClient(create_app(c))
    assert door.get("/v1/scopes", headers=_bearer(c, "box")).status_code == 200
    c.set_config("identity.client_id", "other", token=c.owner)  # as another process would
    assert door.get("/v1/scopes", headers=_bearer(c, "box")).status_code == 401
    assert door.get("/v1/scopes", headers=_bearer(c, "other")).status_code == 200
    c.set_config("identity.browser_origins", "https://elsewhere.example", token=c.owner)
    r = door.get("/v1/scopes", headers=_bearer(c, "other"))
    assert "access-control-allow-origin" not in r.headers
