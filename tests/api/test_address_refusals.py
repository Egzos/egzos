# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 2a at the door: a `PUT /v1/uploads/{id}` with no `Authorization` header and an
address's parameters is an address. Checks 1 to 4 run in order before a byte of the body is read,
each refusing with §3's one refusal, with the trace and the bucket item 2a's "Traces" and §2 item 7
give it; check 4 spends the address, and one past it is spent and refused, as the transfer is not
served yet. On sqlite, and on postgres when `EGZOS_TEST_POSTGRES` names a database."""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import os
import secrets
from dataclasses import fields
from urllib.parse import quote, urlencode, urlsplit

import pytest
from fastapi.testclient import TestClient

from egzos import binding
from egzos.api.app import Door, create_app
from egzos.api.throttle import GLOBAL, PER_TOKEN, RATE, WINDOW_SECONDS, Throttle
from egzos.binding import DATABASE_URL
from egzos.container import OWNER, Container
from egzos.identity import GrantToken
from egzos.store.blobs import ADDRESS_QUERY, put_url
from egzos.trust import TrustEngine, _utc

POSTGRES = os.environ.get("EGZOS_TEST_POSTGRES")
NOT_FOUND = b'{"error":"not_found"}'
T0 = 1_900_000_200.0  # the start of a throttle window, so a test's arrivals share one
SHA = hashlib.sha256(b"hello").hexdigest()  # what `_put` sends, so only a route refuses it
GHOST = "01ARZ3NDEKTSV4RRFFQ69G5FAV"  # an upload id no record holds


class Clock:
    def __init__(self):
        self.now = T0

    def __call__(self):
        return self.now


@pytest.fixture(params=["sqlite", "postgres"])
def c(request, tmp_path, monkeypatch):
    owner = name = None
    if request.param == "postgres":
        if not POSTGRES:
            pytest.skip("no postgres database is named (EGZOS_TEST_POSTGRES)")
        from psycopg import connect
        from psycopg.conninfo import make_conninfo
        from psycopg.sql import SQL, Identifier, Literal

        from egzos.backends.postgres import apply_schema

        name, password = f"egzos_t_{secrets.token_hex(6)}", secrets.token_urlsafe(18)
        owner = connect(POSTGRES, autocommit=True)
        owner.execute(SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
            Identifier(name), Literal(password)))
        apply_schema(owner, name, name)
        monkeypatch.setenv(DATABASE_URL, make_conninfo(POSTGRES, user=name, password=password))
        monkeypatch.setattr(binding, "SCHEMA", name)
    else:
        monkeypatch.delenv(DATABASE_URL, raising=False)
    box = Container(tmp_path / "home")
    box.owner = box.init()
    box.bot = box.auth.mint(principal="client", owner="bot", client="probe", role="contributor",
                            scopes=["*"], actor=OWNER, by_principal="interactive")
    box.clock = Clock()
    box.uploads.clock = box.trust.clock = box.clock
    box.throttle = Throttle(box.backend, box.ledger, b"k" * 32, clock=box.clock,
                            atomic=box.backend.atomic)
    box.door = TestClient(create_app(box, door=Door(box, box.throttle)))
    yield box
    box.close()
    if owner is not None:
        from psycopg.sql import SQL, Identifier

        owner.execute(SQL("DROP SCHEMA IF EXISTS {0} CASCADE; DROP ROLE IF EXISTS {0}").format(
            Identifier(name)))
        owner.close()


def _address(c, size=5) -> dict:
    record = c.uploads.open(c.bot, scope=c.nodes.user_root(), name="a.bin", mime="a/b",
                            size=size, sha256=SHA)
    return c.trust.address(record, c.bot)


def _signed(c, **fields) -> dict:
    """An address signed under the container's key for whatever `fields` say."""
    address = {"upload": GHOST, "opener": c.bot.id, "size": "5", "sha256": SHA,
               "expires_at": _utc(c.clock() + 900), "sig": ""} | fields
    address["sig"] = TrustEngine._sign_address(address, c.trust.grant_key())
    return address


def _path(address: dict) -> str:
    return urlsplit(put_url("http://x", address))._replace(scheme="", netloc="").geturl()


def _put(c, address: dict, **kw):
    return c.door.put(_path(address), content=b"hello", **kw)


def _log(c) -> list[dict]:
    return list(c.backend.audit_iter())


def _count(c, bucket: str) -> int:
    return c.backend.throttle_count("rest", bucket, str(c.throttle._window()))


def _forged(c) -> int:
    return _count(c, GLOBAL + "!forged")


def _bucket(c) -> int:
    return _count(c, c.throttle._token(c.bot.id))


def _refused(r) -> bool:
    return (r.status_code, r.content, r.headers["cache-control"]) == (404, NOT_FOUND, "no-store")


def _traced(c, before: int, check: int, upload: str) -> None:
    (entry,) = _log(c)[before:]
    details = entry["details"]
    assert (entry["event"], entry["actor"], entry["principal"]) == (
        "context.fetch", "bot", "client")
    assert details == {"client": "probe", "ref": upload, "token": c.bot.id, "check": check,
                       "items": [], "layers": [], "withheld": 0}


# -- checks 3 and 4, and past them ---------------------------------------------------------------
def test_an_address_that_passes_check_four_is_spent_and_refused_appending_nothing(c):
    address, before = _address(c), len(_log(c))
    assert _refused(_put(c, address))
    assert len(_log(c)) == before and _bucket(c) == 0 and _forged(c) == 0
    record = c.backend.get_upload(address["upload"])
    assert not record["staged"] and "receiving" not in record  # nothing marked or staged
    assert not c.trust.spend_address(address)  # check 4 spent it


def test_a_replayed_address_is_refused_at_check_four_each_time_counting_in_its_openers_bucket(c):
    address = _address(c)
    _put(c, address)
    for n in range(1, 4):
        before = len(_log(c))
        assert _refused(_put(c, address))
        _traced(c, before, 4, address["upload"])
        assert _bucket(c) == n and _forged(c) == 0


def test_an_expired_address_is_refused_at_check_three_and_not_spent(c):
    address = _address(c)
    c.clock.now += 900  # at its expires_at, it has passed
    before = len(_log(c))
    assert _refused(_put(c, address))
    _traced(c, before, 3, address["upload"])
    assert _bucket(c) == 1 and c.trust.spend_address(address)


def test_a_refusals_entry_is_stamped_for_the_person_an_agent_opener_serves(c, monkeypatch):
    agent = GrantToken(**{f.name: getattr(c.bot, f.name) for f in fields(c.bot)},
                       acting_for="user:alice")
    monkeypatch.setattr(c.trust, "named", lambda token_id: agent)
    address = _address(c)
    _put(c, address)
    _put(c, address)
    assert _log(c)[-1]["details"]["for"] == "user:alice"


def test_a_true_signature_for_an_upload_that_does_not_exist_reads_no_record(c, monkeypatch):
    def looked(*args, **kw):
        raise AssertionError("no lookup before the checks that come after 4")
    for name in ("get_upload", "list_uploads", "get_token"):
        monkeypatch.setattr(c.backend, name, looked, raising=False)
    forged = _signed(c) | {"sig": "0" * 64}
    for address in (_signed(c), forged):
        assert _refused(_put(c, address))


# -- checks 1 and 2: no caller is named ---------------------------------------------------------
def _cases(c) -> dict[str, dict]:
    good = _address(c)
    other = _address(c)
    return {
        "a forged sig": good | {"sig": ("1" if good["sig"][0] == "0" else "0") + good["sig"][1:]},
        "a truncated sig": good | {"sig": good["sig"][:63]},
        "another upload's id": good | {"upload": other["upload"]},
        "another size": good | {"size": "6"},
        "another sha256": good | {"sha256": "ef" * 32},
        "another opener": good | {"opener": c.owner.id},
        "a later expires_at": good | {"expires_at": _utc(c.clock() + 1800)},
    }


def test_an_address_that_does_not_verify_is_refused_counted_as_forged_and_appends_nothing(c):
    for n, (case, address) in enumerate(_cases(c).items(), start=1):
        before = len(_log(c))
        assert _refused(_put(c, address)), case
        assert len(_log(c)) == before and _forged(c) == n and _bucket(c) == 0, case
    source = c.throttle._source("testclient")  # counted as a 401 is, admitted not refused
    assert [_count(c, b) for b in (GLOBAL, source, GLOBAL + "!refused", source + "!refused")] == [
        n, n, 0, 0]


def _query(address: dict, change: str) -> str:
    pairs = [(k, address[k]) for k in ADDRESS_QUERY]
    kind, _, value = change.partition("=")
    if kind == "drop":
        pairs = [p for p in pairs if p[0] != value]
    elif kind == "twice":
        pairs += [(value, address[value])]
    elif kind == "empty":
        pairs = [(k, "" if k == value else v) for k, v in pairs]
    elif kind == "extra":
        pairs += [(value, "1")]
    else:
        pairs = [(k, value if k == kind else v) for k, v in pairs]
    return urlencode(pairs, safe=":")


MALFORMED = ["drop=sig", "drop=opener", "twice=size", "twice=sig", "empty=sha256", "empty=opener",
             "extra=token", "extra=Authorization", "size=05", "size=+5", "size= 5", "size=5.0",
             "size=-5", "size=５", "sha256=" + "CD" * 32, "sig=" + "A" * 64,
             "expires_at=2030-03-17T17:36:40Z", "opener=a b"]


@pytest.mark.parametrize("change", MALFORMED)
def test_a_malformed_address_is_check_ones_refusal_counted_as_forged(c, change):
    address = _address(c)
    before = len(_log(c))
    r = c.door.put(f"/v1/uploads/{address['upload']}?{_query(address, change)}", content=b"x")
    assert _refused(r) and len(_log(c)) == before and (_forged(c), _bucket(c)) == (1, 0)
    assert c.trust.spend_address(address)  # nothing was spent


def test_a_signed_address_with_a_malformed_field_is_check_ones_refusal(c):
    bad = [("upload", "x"), ("upload", GHOST.lower()), ("upload", GHOST + "0"), ("opener", "a b"),
           ("sha256", "CD" * 32), ("expires_at", "2030-03-17T17:36:40Z")]
    for n, (field, value) in enumerate(bad, start=1):
        address, before = _signed(c, **{field: value}), len(_log(c))
        assert _refused(_put(c, address)) and len(_log(c)) == before, field
        assert (_forged(c), _bucket(c)) == (n, 0) and c.trust.spend_address(address), field


# -- the order of the checks ----------------------------------------------------------------------
def test_a_request_wrong_in_two_ways_gets_the_earlier_checks_answer(c):
    spent = _address(c)
    _put(c, spent)
    c.clock.now += 900  # spent and expired: check 3's trace, not 4's
    before = len(_log(c))
    assert _refused(_put(c, spent))
    _traced(c, before, 3, spent["upload"])
    forged = spent | {"sig": "0" * 64}  # forged and expired: check 2's, no trace
    before = len(_log(c))
    assert _refused(_put(c, forged)) and len(_log(c)) == before and _forged(c) == 1


def test_while_the_openers_bucket_holds_its_addresses_are_refused_unspent_and_untraced(c):
    replayed, fresh = _address(c), _address(c)
    _put(c, replayed)
    for _ in range(PER_TOKEN):
        _put(c, replayed)
    assert c.throttle.token_holds(c.bot.id)  # its downloads (§6) are refused at the same read
    token = c.throttle._token(c.bot.id)
    assert (_count(c, token), _count(c, token + "!refused")) == (PER_TOKEN, 0)
    before, expired = len(_log(c)), _signed(c, expires_at=_utc(c.clock() - 1))
    for address in (replayed, fresh, expired, _cases(c)["a forged sig"]):
        assert _refused(_put(c, address))
    assert len(_log(c)) == before and _forged(c) == 1  # the forged one is check 2's, before it
    assert (_count(c, token), _count(c, token + "!refused")) == (PER_TOKEN + 3, 3)
    c.clock.now += WINDOW_SECONDS  # the window closes and the hold lifts
    assert not c.throttle.token_holds(c.bot.id)
    before = len(_log(c))
    assert _refused(_put(c, fresh)) and len(_log(c)) == before  # past check 4 at last
    assert not c.trust.spend_address(fresh)


def test_while_an_outer_bucket_holds_an_address_is_refused_and_not_evaluated(c):
    address = _address(c)
    for _ in range(RATE.per_source):
        c.door.put("/v1/uploads/x")  # each a 401, counted
    before = len(_log(c))
    assert _refused(_put(c, address)) and len(_log(c)) == before
    assert _count(c, c.throttle._source("testclient") + "!refused") == 1
    assert c.trust.spend_address(address)
    r = c.door.put("/v1/uploads/x", headers={"Authorization": f"Bearer {c.bot.secret}"})
    assert (r.status_code, r.headers["www-authenticate"]) == (401, "Bearer")  # not the refusal


# -- which route --------------------------------------------------------------------------------
def test_the_authorization_header_keeps_a_put_on_the_bearer_route_whatever_its_value(c):
    address = _address(c)
    bearer = {"Authorization": f"Bearer {c.bot.secret}"}
    r = _put(c, address, headers=bearer)
    assert (r.status_code, r.content) == (400, b'{"error":"invalid_request"}')
    assert not c.backend.get_upload(address["upload"])["staged"]  # its sha256 is the body's
    for value in ("", "Bearer nope"):
        r = _put(c, address, headers={"Authorization": value})
        assert (r.status_code, r.json()) == (401, {"error": "unauthorized"})
    assert c.trust.spend_address(address)  # the descriptor was never read


def test_a_put_with_no_header_and_none_of_the_addresss_parameters_is_the_bearer_routes_401(c):
    upload = _address(c)["upload"]
    for query in ("", "?upload=1", "?token=x&item=y"):
        r = c.door.put(f"/v1/uploads/{upload}{query}", content=b"x")
        assert (r.status_code, r.headers["www-authenticate"]) == (401, "Bearer")


def test_another_method_with_an_addresss_parameters_is_the_bearer_routes_401(c):
    path = _path(_address(c))
    for method in ("DELETE", "POST", "GET"):
        r = c.door.request(method, path)
        assert (r.status_code, r.headers.get("www-authenticate")) == (401, "Bearer"), method


# -- nothing is read, nothing is kept ---------------------------------------------------------
def test_no_refusal_awaits_a_byte_of_the_body(c):
    app, replayed, expired = create_app(c, door=Door(c, c.throttle)), _address(c), _address(c)
    _put(c, replayed)
    # One passes check 4, one is replayed, one forged, one malformed, and one expired.
    urls = [urlsplit(_path(a)) for a in (_address(c), replayed, expired | {"size": "6"})]
    urls.append(urlsplit(_path(replayed))._replace(query="sig=x"))

    async def run(url) -> list[dict]:
        sent: list[dict] = []

        async def receive():
            raise AssertionError("the body was read")

        async def send(message):
            sent.append(message)

        scope = {"type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
                 "method": "PUT", "scheme": "http", "path": url.path, "raw_path": b"",
                 "query_string": url.query.encode(), "root_path": "",
                 "client": ("127.0.0.1", 1), "server": ("testserver", 80),
                 "headers": [(b"host", b"testserver"), (b"content-length", b"5")]}
        await app(scope, receive, send)
        return sent

    for url in urls:
        sent = asyncio.run(run(url))
        assert (sent[0]["status"], sent[1]["body"]) == (404, NOT_FOUND)
    c.clock.now += 900
    sent = asyncio.run(run(urlsplit(_path(expired))))
    assert (sent[0]["status"], sent[1]["body"]) == (404, NOT_FOUND)
    assert [e["details"]["check"] for e in _log(c) if e["event"] == "context.fetch"] == [4, 3]


def test_no_entry_log_line_body_or_header_holds_an_addresss_sig_expires_at_or_url(c, caplog):
    caplog.set_level(logging.DEBUG)
    address = _address(c)
    late = _address(c)
    secrets_ = {address["sig"], address["expires_at"], _path(address), urlsplit(_path(
        address)).query, quote(address["expires_at"]), late["sig"], late["expires_at"]}
    answers = [_put(c, address), _put(c, address), _put(c, address | {"sig": "0" * 64})]
    c.clock.now += 900
    answers.append(_put(c, late))
    kept = [json.dumps(e) for e in _log(c)] + [r.text + json.dumps(dict(r.headers))
                                               for r in answers]
    kept += [m.getMessage() for m in caplog.records if not m.name.startswith("httpx")]  # ours
    kept += [json.dumps(c.backend.throttle_buckets("rest", w))
             for w in c.backend.throttle_windows("rest")]
    if hasattr(c.backend.db, "iterdump"):  # sqlite: every row but the spent records, which by
        kept += [line for line in c.backend.db.iterdump()  # contract keep `expires_at`
                 if "spent_grants" not in line]
    assert [s for s in secrets_ for text in kept if s in text] == []
    assert {e["details"]["ref"] for e in _log(c) if e["event"] == "context.fetch"} == {
        address["upload"], late["upload"]}
