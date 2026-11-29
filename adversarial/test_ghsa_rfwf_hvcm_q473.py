# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""GHSA-rfwf-hvcm-q473: a body a route may go without is read under the door's one bound.

At the REST door such a body is read as every other JSON body: at most `BODY_MAX_BYTES` of it. One
declared longer is answered `invalid_request` (rest.md §3) before a byte of it is read; one that
only turns out longer, or that is longer than it declared, is answered once the bound is passed,
and the rest is never asked for. None at all is still no body, and one within the bound is still
read whole. On a route that checks the caller's standing first, a caller who may not act there
makes the door read nothing."""

from __future__ import annotations

import asyncio
import json
import time

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec

from egzos.api.app import BODY_MAX_BYTES, create_app
from egzos.container import OWNER, Container
from egzos.identity import Jwks

pytestmark = pytest.mark.adversarial

ID = "01AAAAAAAAAAAAAAAAAAAAAAAA"
ISSUER = "https://project.supabase.co/auth/v1"
PIECE = b" " * 65536  # JSON whitespace, so a long body fails on its length alone
LONG = 8 * BODY_MAX_BYTES
INVALID = (400, {"error": "invalid_request"})
NOT_FOUND = (404, {"error": "not_found"})
CALLERS = ("owner", "agent", "admin")
#: Every route whose body is optional, and the callers whose request reaches its read: the
#: container's owner `Token`, a `client` principal's, and a person signed in at the provider
#: with `admin` over everything.
ROUTES = [
    ("POST", f"/v1/pending/{ID}/approve", {"owner", "agent", "admin"}),
    ("POST", f"/v1/pending/{ID}/deny", {"owner", "agent", "admin"}),
    ("POST", f"/v1/items/{ID}/promote", {"owner", "agent", "admin"}),
    ("POST", "/v1/credentials", {"owner", "agent", "admin"}),
    ("DELETE", f"/v1/credentials/{ID}", {"owner", "agent", "admin"}),
    ("DELETE", f"/v1/items/{ID}", {"owner", "admin"}),
    ("DELETE", "/v1/grants/nobody", {"admin"}),
    ("DELETE", "/v1/agents/nobody", {"admin"}),
    ("DELETE", "/v1/terminals/nobody", {"admin"}),
]


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    return box


@pytest.fixture
def bearer(c):
    """Each caller's credential, as the door reads it."""
    kw = {"actor": OWNER, "by_principal": "interactive"}
    agent = c.auth.mint(principal="client", owner=OWNER, client="agent", role="contributor",
                        scopes=["*"], **kw)
    key = ec.generate_private_key(ec.SECP256R1())
    jwk = {**jwt.algorithms.ECAlgorithm.to_jwk(key.public_key(), as_dict=True), "kid": "k1",
           "alg": "ES256"}
    c.set_config("identity.issuer", ISSUER, token=c.owner)
    c.set_config("identity.client_id", "box", token=c.owner)
    jwks = Jwks("x", fetch=lambda url: {"keys": [jwk]})
    c.identity._jwks_for = lambda url: jwks
    c.identity.grant_user("alice", name="Alice", role="admin", scopes=["*"], actor=OWNER,
                          principal="interactive")
    now = int(time.time())
    claims = {"iss": ISSUER, "aud": "authenticated", "exp": now + 600, "iat": now, "sub": "alice",
              "client_id": "box", "amr": [{"method": "otp", "timestamp": now - 30}]}
    signed = jwt.encode(claims, key, algorithm="ES256", headers={"kid": "k1"})
    return {"owner": c.owner.secret, "agent": agent.secret, "admin": signed}


def ask(c, bearer: str, method: str, path: str, pieces: list[bytes], declared: int | None = None):
    """One request to the door's ASGI app, its body handed over a piece at a time: the status
    with the answer, and how many bytes of the body the door asked for."""
    headers = [(b"host", b"testserver"), (b"content-type", b"application/json"),
               (b"authorization", f"Bearer {bearer}".encode())]
    if declared is not None:
        headers.append((b"content-length", str(declared).encode()))
    scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1", "method": method,
             "scheme": "http", "path": path, "raw_path": b"", "query_string": b"",
             "root_path": "", "client": ("127.0.0.1", 1), "server": ("testserver", 80),
             "headers": headers}
    left, taken, sent = list(pieces), [0], []

    async def receive():
        piece = left.pop(0) if left else b""
        taken[0] += len(piece)
        return {"type": "http.request", "body": piece, "more_body": bool(left)}

    async def send(message):
        sent.append(message)

    asyncio.run(create_app(c)(scope, receive, send))
    status = next(m["status"] for m in sent if m["type"] == "http.response.start")
    body = b"".join(m.get("body", b"") for m in sent if m["type"] == "http.response.body")
    return (status, json.loads(body)), taken[0]


@pytest.mark.parametrize(("method", "path", "readers"), ROUTES)
def test_a_body_that_turns_out_longer_than_the_bound_is_not_read_past_it(
        c, bearer, method, path, readers):
    for who in CALLERS:
        answer, taken = ask(c, bearer[who], method, path, [PIECE] * (LONG // len(PIECE)))
        if who in readers:
            assert answer == INVALID, who
            assert taken <= BODY_MAX_BYTES + len(PIECE), who  # the piece that passed the bound
            # ... and the same where the body declares a length within the bound and runs past it
            answer, taken = ask(c, bearer[who], method, path, [PIECE] * (LONG // len(PIECE)),
                                declared=BODY_MAX_BYTES)
            assert answer == INVALID and taken <= BODY_MAX_BYTES + len(PIECE), who
        else:  # this route checks the caller's standing first, and reads nothing for them
            assert (answer, taken) == (NOT_FOUND, 0), who


@pytest.mark.parametrize(("method", "path", "readers"), ROUTES)
def test_a_body_declared_longer_than_the_bound_is_answered_before_a_byte_is_read(
        c, bearer, method, path, readers):
    for who in CALLERS:
        answer, taken = ask(c, bearer[who], method, path, [PIECE] * (LONG // len(PIECE)),
                            declared=LONG)
        assert (answer, taken) == (INVALID if who in readers else NOT_FOUND, 0), who


@pytest.mark.parametrize(("method", "path", "readers"), ROUTES)
def test_no_body_and_a_body_within_the_bound_are_not_refused_for_their_length(
        c, bearer, method, path, readers):
    """No body is no body, and an object of exactly the bound is read whole and reaches the
    route's own checks, which here find nothing by that id. What each route does with a body it
    accepts is its own tests' to say."""
    within = [b" " * (BODY_MAX_BYTES - 2), b"{}"]
    for who in sorted(readers):
        assert ask(c, bearer[who], method, path, []) == (NOT_FOUND, 0), who
        assert ask(c, bearer[who], method, path, [], declared=0) == (NOT_FOUND, 0), who
        assert ask(c, bearer[who], method, path, list(within)) == (NOT_FOUND, BODY_MAX_BYTES), who
        assert ask(c, bearer[who], method, path, list(within),
                   declared=BODY_MAX_BYTES) == (NOT_FOUND, BODY_MAX_BYTES), who
