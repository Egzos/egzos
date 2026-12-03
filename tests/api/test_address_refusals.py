# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 2a at the door: a `PUT /v1/uploads/{id}` with no `Authorization` header and an
address's parameters is an address. Checks 1 to 6 run in order before a byte of the body is read,
each refusing with §3's one refusal, with the trace and the bucket item 2a's "Traces" and §2 item 7
give it; check 4 spends the address. Then item 2's admission, and the bytes under the address's
cut-off. On sqlite, and on postgres when `EGZOS_TEST_POSTGRES` names a database."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import json
import logging
import os
import secrets
import time
from dataclasses import fields, replace
from urllib.parse import quote, urlencode, urlsplit

import pytest
from fastapi.testclient import TestClient

from egzos import binding
from egzos._types import StorageBusy
from egzos.api.app import CLOSE_EVERY_SECONDS, Door, create_app
from egzos.api.throttle import GLOBAL, PER_TOKEN, RATE, WINDOW_SECONDS, Throttle
from egzos.binding import DATABASE_URL
from egzos.container import OWNER, Container
from egzos.identity import GrantToken, principal_id
from egzos.store.blobs import ADDRESS_QUERY, put_url
from egzos.store.uploads import Receiving
from egzos.trust import TrustEngine, _utc, grant_expiry

POSTGRES = os.environ.get("EGZOS_TEST_POSTGRES")
NOT_FOUND = b'{"error":"not_found"}'
INVALID = b'{"error":"invalid_request"}'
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


def _later(c, seconds: float) -> None:
    """The clock moved `seconds` on, the door's leases renewed on the way as its closer does."""
    end = c.clock.now + seconds
    while c.clock.now < end:
        c.clock.now = min(c.clock.now + CLOSE_EVERY_SECONDS, end)
        c.uploads.renew()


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
def test_a_delivered_address_stages_its_bytes_for_the_opener_and_answers_as_a_bearer_put_does(c):
    address, before = _address(c), len(_log(c))
    r = _put(c, address)
    assert (r.status_code, r.json()) == (200, {"upload": address["upload"], "sha256": SHA})
    (entry,) = _log(c)[before:]
    assert (entry["event"], entry["actor"], entry["subject"], entry["details"]["outcome"]) == (
        "upload.put", "bot", address["upload"], "staged")
    record = c.backend.get_upload(address["upload"])
    assert record["staged"] and "receiving" not in record and c.blobs._own_names() == []
    assert _bucket(c) == 0 and _forged(c) == 0 and not c.trust.spend_address(address)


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
    _put(c, address)  # delivered: its `upload.put`
    _put(c, address)  # replayed: check 4's `context.fetch`
    assert [e["details"].get("for") for e in _log(c)[-2:]] == ["user:alice"] * 2


def test_an_address_that_does_not_verify_reads_no_record(c, monkeypatch):
    def looked(*args, **kw):
        raise AssertionError("no lookup before check 2")
    for name in ("get_upload", "list_uploads", "get_token"):
        monkeypatch.setattr(c.backend, name, looked, raising=False)
    assert _refused(_put(c, _signed(c) | {"sig": "0" * 64}))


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
    assert _put(c, fresh).status_code == 200  # evaluated at last, and delivered
    assert [e["event"] for e in _log(c)[before:]] == ["upload.put"]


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
    # One names no upload, one is replayed, one forged, one malformed, and one expired.
    urls = [urlsplit(_path(a)) for a in (_signed(c), replayed, expired | {"size": "6"})]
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
    assert [e["details"]["check"] for e in _log(c) if e["event"] == "context.fetch"] == [5, 4, 3]


def test_no_entry_log_line_body_or_header_holds_an_addresss_sig_expires_at_or_url(c, caplog):
    caplog.set_level(logging.DEBUG)
    address = _address(c)
    late, wrong = _address(c), _address(c)
    secrets_ = {address["sig"], address["expires_at"], _path(address), urlsplit(_path(
        address)).query, quote(address["expires_at"]), late["sig"], late["expires_at"],
        wrong["sig"], wrong["expires_at"]}
    answers = [_put(c, address), _put(c, address), _put(c, address | {"sig": "0" * 64}),
               c.door.put(_path(wrong), content=b"hellx")]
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


# -- checks 5 and 6 -------------------------------------------------------------------------------
FIVE = ["no such upload", "a discarded upload", "another opener's upload", "an expired upload",
        "another size", "another sha256", "its bytes arrived", "a bearer transfer running",
        "another address's transfer marked"]
SIX = {"a revoked opener": None, "an opener without remember": {"capabilities": ["fetch"]},
       "an opener not covering its scope": {"scopes": [GHOST]},
       "an opener granted again since its issue": {"created_at": _utc(T0 + 1)}}


def _case(c, case: str, monkeypatch) -> dict:
    """A true address that `case` makes wrong at check 5 or 6."""
    record = c.uploads.open(c.owner if case == "another opener's upload" else c.bot,
                            scope=c.nodes.user_root(), name="a.bin", mime="a/b",
                            size=6 if case == "another size" else 5,
                            sha256="ab" * 32 if case == "another sha256" else SHA)
    uid = record["id"]
    if case == "a discarded upload":
        c.uploads.discard(c.bot, uid, admin=False)
    elif case == "an expired upload":
        c.clock.now += 3600
    elif case == "its bytes arrived":
        assert _put(c, _signed(c, upload=uid, expires_at=_utc(T0 + 899))).status_code == 200
    elif case == "a bearer transfer running":
        assert c.uploads.admit(c.bot, uid).record["id"] == uid
    elif case == "another address's transfer marked":
        assert c.uploads.mark(c.bot, uid, 5, SHA, c.clock() + 60) is not None
    elif case == "a revoked opener":
        c.auth.revoke(c.bot.id, actor=OWNER, principal="interactive")
    elif case in SIX:
        monkeypatch.setattr(c.trust, "named", lambda token_id: replace(c.bot, **SIX[case]))
    return _signed(c, upload=GHOST if case == "no such upload" else uid)


@pytest.mark.parametrize("case", FIVE + list(SIX))
def test_an_address_wrong_at_check_five_or_six_gets_check_ones_refusal_its_trace_and_bucket(
        c, case, monkeypatch):
    malformed = c.door.put(f"/v1/uploads/{GHOST}?sig=x", content=b"hello")
    address = _case(c, case, monkeypatch)
    before, marks = len(_log(c)), [r.get("receiving") for r in c.backend.list_uploads()]
    r = _put(c, address)
    assert (r.status_code, r.content, r.headers.items()) == (
        malformed.status_code, malformed.content, malformed.headers.items())
    _traced(c, before, 5 if case in FIVE else 6, address["upload"])
    assert _bucket(c) == 1 and not c.trust.spend_address(address)
    assert [r.get("receiving") for r in c.backend.list_uploads()] == marks  # its own is cleared


@pytest.mark.parametrize("granted", ["at its issue's instant", "in its issue's second",
                                     "a second later"])
def test_an_opener_granted_in_its_addresss_own_second_is_the_one_it_named(c, granted, monkeypatch):
    c.clock.now += 0 if granted.startswith("at") else 0.5  # issued on, or part-way through, T0
    address = _address(c)
    stamp = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(T0 + (granted == "a second later")))
    monkeypatch.setattr(c.trust, "named", lambda token_id: replace(c.bot, created_at=stamp))
    before, r = len(_log(c)), _put(c, address)
    if granted == "a second later":
        assert _refused(r)
        _traced(c, before, 6, address["upload"])
    else:
        assert r.status_code == 200


def test_a_discarded_upload_and_a_failing_opener_get_check_fives_trace(c, monkeypatch):
    address = _address(c)
    c.uploads.discard(c.bot, address["upload"], admin=False)
    monkeypatch.setattr(c.trust, "named", lambda token_id: replace(c.bot, scopes=[GHOST]))
    before = len(_log(c))
    assert _refused(_put(c, address))
    _traced(c, before, 5, address["upload"])


def test_check_six_runs_before_the_admission(c, monkeypatch):
    other, address = _address(c), _address(c)
    c.uploads.admit(c.bot, other["upload"])  # the opener's one read is taken
    monkeypatch.setattr(c.trust, "named", lambda token_id: replace(c.bot, scopes=[GHOST]))
    before = len(_log(c))
    assert _refused(_put(c, address))
    _traced(c, before, 6, address["upload"])


def test_an_address_wrong_at_checks_five_and_six_gets_check_fives_trace(c):
    c.auth.revoke(c.bot.id, actor=OWNER, principal="interactive")
    before = len(_log(c))
    assert _refused(_put(c, _signed(c)))
    _traced(c, before, 5, GHOST)


# -- the admission, the bytes and the cut-off ----------------------------------------------------
class Body:
    """An ASGI `receive`: `messages` in turn, then nothing ever; `calls` counts what was read."""

    def __init__(self, *messages):
        self.messages, self.calls = list(messages), 0

    async def __call__(self):
        self.calls += 1
        if not self.messages:
            await asyncio.Event().wait()
        return self.messages.pop(0)


PART = {"type": "http.request", "body": b"hel", "more_body": True}


async def _sent(c, address: dict, receive, *, bearer: bool = False) -> tuple[int, bytes]:
    """The door's answer to an address's PUT whose body `receive` gives, or with `bearer` to its
    opener's bearer PUT to the same upload: (status, body)."""
    url, sent = urlsplit(f"/v1/uploads/{address['upload']}" if bearer else _path(address)), []
    headers = [(b"content-length", b"5")]
    if bearer:
        headers.append((b"authorization", f"Bearer {c.bot.secret}".encode()))
    scope = {"type": "http", "method": "PUT", "path": url.path,
             "query_string": url.query.encode(), "headers": headers}

    async def send(message):
        sent.append(message)
    await c.door.app(scope, receive, send)
    return sent[0]["status"], b"".join(m.get("body", b"") for m in sent[1:])


def _reason(c) -> str:
    (put,) = [e for e in _log(c)[-1:] if e["event"] == "upload.put"]
    return put["details"].get("reason", put["details"]["outcome"])


def _unmarked(c) -> bool:
    return not any(r.get("receiving") for r in c.backend.list_uploads())


def test_an_address_transfer_takes_its_openers_one_read_on_either_route(c):
    address, other = _address(c), _address(c)
    taken = c.uploads.admit(c.bot, other["upload"])  # a bearer transfer of the opener's runs
    before = len(_log(c))
    r = _put(c, address)
    assert (r.status_code, r.content) == (429, b'{"error":"too_many_transfers"}')
    assert _reason(c) == "too_many_transfers" and len(_log(c)) == before + 1 and _bucket(c) == 0
    assert "receiving" not in c.backend.get_upload(address["upload"])
    assert not c.trust.spend_address(address)  # spent at its admission's refusal
    c.uploads.unmark(other["upload"], taken.name)
    body, fresh = Body(PART), _address(c)

    async def run():
        task = asyncio.ensure_future(_sent(c, fresh, body))
        while body.calls < 2:
            await asyncio.sleep(0.01)
        r = c.door.put(f"/v1/uploads/{other['upload']}", content=b"hello",
                       headers={"Authorization": f"Bearer {c.bot.secret}"})
        task.cancel()  # its client goes away
        await asyncio.gather(task, return_exceptions=True)
        return r
    r = asyncio.run(run())
    assert (r.status_code, r.content) == (429, b'{"error":"too_many_transfers"}') and _unmarked(c)


@pytest.mark.parametrize(("body", "reason"), [(b"hell", "length"), (b"hellx", "hash"),
                                              (b"hello!", "length")])
def test_an_address_whose_bytes_are_wrong_is_400_with_upload_put_and_leaves_them_unarrived(
        c, body, reason):
    held, address = _address(c), _address(c)
    assert _put(c, held).status_code == 200  # its bytes are at the address this one declares
    r = c.door.put(_path(address), content=body)
    assert (r.status_code, r.content, _reason(c), _bucket(c)) == (400, INVALID, reason, 0)
    assert not c.backend.get_upload(address["upload"])["staged"] and _unmarked(c)
    assert c.blobs._own_names() == [] and c.blobs._staged_names() == [SHA]


def test_a_check_six_that_raises_is_a_500_that_clears_its_mark_and_leaves_the_address_spent(
        c, monkeypatch):
    address, before = _address(c), len(_log(c))
    monkeypatch.setattr(c.trust, "remembers", None)  # calling it raises
    r = _put(c, address)
    assert (r.status_code, r.content) == (500, b'{"error":"internal"}') and _unmarked(c)
    assert len(_log(c)) == before and not c.trust.spend_address(address)


def test_an_address_body_that_ends_short_of_its_declared_length_is_400_length(c):
    body = Body({"type": "http.request", "body": b"hel"})
    assert asyncio.run(_sent(c, _address(c), body)) == (400, INVALID)
    assert _reason(c) == "length" and _unmarked(c)


def test_an_upload_discarded_before_its_admission_is_check_fives_refusal(c, monkeypatch):
    address, held = _address(c), c.trust.remembers

    def then_discarded(token, record, issued):
        c.uploads.discard(c.bot, record["id"], admin=False)
        return held(token, record, issued)
    monkeypatch.setattr(c.trust, "remembers", then_discarded)
    before = len(_log(c))
    assert _refused(_put(c, address))
    fetch = [e for e in _log(c)[before:] if e["event"] == "context.fetch"]
    assert [e["details"]["check"] for e in fetch] == [5] and _bucket(c) == 1 and _unmarked(c)


def test_an_address_whose_client_goes_away_is_400_length_and_its_mark_cleared(c):
    body = Body(PART, {"type": "http.disconnect"})
    assert asyncio.run(_sent(c, _address(c), body)) == (400, INVALID)
    assert _reason(c) == "length" and _unmarked(c) and body.calls == 2


def test_an_address_transfer_is_cut_off_900_seconds_past_its_expiry_not_1800_past_its_admission(
        c, monkeypatch):
    monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    address, body = _address(c), Body(PART)
    cut_off = grant_expiry(address["expires_at"]) + 900
    c.clock.now += 600  # admitted 600 seconds after its issue

    async def run():
        task = asyncio.ensure_future(_sent(c, address, body))
        while body.calls < 2:
            await asyncio.sleep(0.01)
        _later(c, cut_off - 0.5 - c.clock.now)
        await asyncio.sleep(0.1)
        assert not task.done()
        c.clock.now = cut_off
        return await asyncio.wait_for(task, 5)  # a hang is a failure
    assert asyncio.run(run()) == (400, INVALID)
    assert _reason(c) == "stalled" and _unmarked(c) and c.blobs._own_names() == []


@pytest.mark.parametrize("end", ["delivered", "cut off"])
def test_an_upload_whose_hour_passes_during_its_address_transfer_still_answers_it(c, end,
                                                                                  monkeypatch):
    monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    record = c.uploads.open(c.bot, scope=c.nodes.user_root(), name="a", mime="a/b", size=5,
                            sha256=SHA)
    c.clock.now += 2700  # an address is given with 900 seconds of its hour left
    address, calls = c.trust.address(record, c.bot), []

    async def receive():
        calls.append(1)
        if len(calls) == 2:
            _later(c, 1000)  # its hour passes
            if end == "cut off":
                _later(c, 800)
                await asyncio.Event().wait()
        return [PART, {"type": "http.request", "body": b"lo"}][len(calls) - 1]
    status, _ = asyncio.run(asyncio.wait_for(_sent(c, address, receive), 5))
    assert (status, _reason(c)) == {"delivered": (200, "staged"), "cut off": (400, "stalled")}[end]
    assert c.uploads.orphan(c.backend.get_upload(record["id"])) == (end == "delivered")


# -- busy -----------------------------------------------------------------------------------------
BUSY = {"check 4's spend": None, "the entry after a refusal at check 3": "count_token",
        "the entry after a refusal at check 4": "count_token", "check 5": "spend_address",
        "the entry after a refusal at check 6": "count_token", "its admission": "remembers",
        "its last step": "done"}


@pytest.mark.parametrize("place", BUSY)
def test_an_address_that_waits_past_the_bounded_wait_answers_busy_and_appends_nothing(
        c, place, monkeypatch):
    if hasattr(c.backend.db, "iterdump"):
        c.backend.db.execute("PRAGMA busy_timeout = 50")
    else:
        c.backend._begin = c.backend._begin.replace("'10s'", "'50ms'")
    address, other, held = _address(c), Container(c.home), contextlib.ExitStack()
    if place.endswith("check 4"):
        _put(c, address)
    if place.endswith("check 3"):
        c.clock.now += 900
    if place.endswith("check 6"):
        monkeypatch.setattr(c.trust, "named", lambda token_id: replace(c.bot, scopes=[GHOST]))
    owner = {"count_token": c.throttle, "done": Receiving}.get(BUSY[place], c.trust)
    if BUSY[place] is None:
        held.enter_context(other.backend.atomic())
    else:
        done = getattr(owner, BUSY[place])

        def then_held(*args, **kw):
            out = done(*args, **kw)
            held.enter_context(other.backend.atomic())  # the lock is another's from here on
            return out
        monkeypatch.setattr(owner, BUSY[place], then_held)
    before = len(_log(c))
    with held:
        r = _put(c, address)
    monkeypatch.undo()
    assert (r.status_code, r.content, r.headers["retry-after"]) == (503, b'{"error":"busy"}', "1")
    assert len(_log(c)) == before and c.blobs._own_names() == []
    c.uploads.unmark()  # a clear that was busy too is made at the next step, or lapses
    assert _unmarked(c) and c.backend.get_upload(address["upload"])["staged"] == (
        place.endswith("check 4"))  # delivered before, then replayed
    assert c.trust.spend_address(address) == (place in ("check 4's spend",
                                                        "the entry after a refusal at check 3"))
    other.close()


def test_a_busy_check_five_appends_nothing_counts_nothing_and_leaves_the_address_spent(
        c, monkeypatch):
    address = _address(c)

    def busy(*args, **kw):
        raise StorageBusy
    monkeypatch.setattr(c.uploads, "mark", busy)
    before, r = len(_log(c)), _put(c, address)
    assert (r.status_code, r.content) == (503, b'{"error":"busy"}')
    assert len(_log(c)) == before and _bucket(c) == 0 and not c.trust.spend_address(address)


def test_an_address_admission_whose_mark_is_another_transfers_is_none_and_leaves_it(c):
    address = _address(c)
    marked = c.uploads.mark(c.bot, address["upload"], 5, SHA, c.clock() + 60)
    c.clock.now += 60  # its mark lapses, and a bearer transfer marks the upload
    bearer = c.uploads.admit(c.bot, address["upload"])
    assert c.uploads.admit(c.bot, address["upload"], marked) is None
    assert c.backend.get_upload(address["upload"])["receiving"]["by"] == bearer.name


def test_an_address_admission_whose_own_mark_lapsed_is_none_and_clears_it(c):
    address = _address(c)
    marked = c.uploads.mark(c.bot, address["upload"], 5, SHA, c.clock() + 60)
    c.clock.now += 60
    assert c.uploads.admit(c.bot, address["upload"], marked) is None
    assert "receiving" not in c.backend.get_upload(address["upload"])


def test_a_last_step_whose_own_mark_lapsed_is_stalled(c):
    address = _address(c)
    marked = c.uploads.mark(c.bot, address["upload"], 5, SHA, c.clock() + 60)
    taken = c.uploads.admit(c.bot, address["upload"], marked)
    staged = c.uploads.stage(b"hello", taken.record, taken.name)
    c.clock.now += 60
    assert c.uploads.commit_bytes(c.bot, address["upload"], staged, taken.name, True) == "stalled"
    assert _reason(c) == "stalled" and _unmarked(c) and c.blobs._own_names() == []


def test_a_last_step_that_finds_the_mark_another_transfers_is_check_fives_refusal(c):
    address = _address(c)
    marked = c.uploads.mark(c.bot, address["upload"], 5, SHA, c.clock() + 60)
    taken = c.uploads.admit(c.bot, address["upload"], marked)
    staged = c.uploads.stage(b"hello", taken.record, taken.name)
    c.clock.now += 60  # its mark lapses, and a bearer transfer marks the upload
    assert c.uploads.admit(c.bot, address["upload"]).name != taken.name
    assert c.uploads.commit_bytes(c.bot, address["upload"], staged, taken.name, True) is None
    assert c.blobs._own_names() == [] and not c.backend.get_upload(address["upload"])["staged"]


def test_the_open_time_sweep_takes_an_address_transfers_copy_a_minute_past_its_cut_off(c):
    upload = _address(c)["upload"]
    taken = c.uploads.admit(c.bot, upload, c.uploads.mark(c.bot, upload, 5, SHA, c.clock() + 60))
    assert c.uploads.stage(b"hello", taken.record, taken.name).name == taken.name
    c.clock.now += 119.5
    assert c.uploads.sweep() == 0 and c.blobs._own_names() == [taken.name]
    c.clock.now += 0.5
    assert c.uploads.sweep() == 1 and c.blobs._own_names() == []


def test_an_agents_address_is_refused_at_its_admission_while_its_person_holds_sixteen(
        c, older_agent_file):
    address = _address(c)
    for n in range(16):
        older_agent_file(c.uploads, c.bot, c.nodes.user_root(), b"%d" % n, name="f", mime="a/b")
    r = _put(c, address)
    assert (r.status_code, r.content, _reason(c), _bucket(c)) == (
        429, b'{"error":"too_many_uploads"}', "too_many_uploads", 0)
    assert _unmarked(c) and not c.backend.get_upload(address["upload"])["staged"]


def test_a_terminals_address_is_refused_while_its_person_reads_two_and_names_the_terminal(
        c, monkeypatch):
    at = {t.id: t for t in (GrantToken(
        id=principal_id(t, "alice", "terminal"), principal="interactive", owner="user:alice",
        client=t, capabilities=["remember"], scopes=["*"], sub="alice", client_id=t, terminal=t)
        for t in ("t1", "t2", "t3"))}
    monkeypatch.setattr(c.trust, "named", at.get)
    # Her grant and her terminals, which each open reads again under its lock.
    c.identity.grant_user("alice", name="alice", role="contributor", scopes=["*"], actor=OWNER,
                          principal="interactive")
    for t in at.values():
        c.backend.put_agent_registration({
            "client_id": t.client_id, "sub": "alice", "kind": "terminal", "name": t.client_id,
            "created_at": "2026-12-02T00:00:00Z", "revoked": False})
    opened = {t.id: c.uploads.open(t, scope=c.nodes.user_root(), name="a", mime="a/b", size=5,
                                   sha256=SHA) for t in at.values()}
    for t in list(at.values())[:2]:  # her two reads, each through a terminal of hers
        assert c.uploads.admit(t, opened[t.id]["id"]).record["id"] == opened[t.id]["id"]
    third = list(at.values())[2]
    r = _put(c, c.trust.address(opened[third.id], third))
    assert (r.status_code, r.content) == (429, b'{"error":"too_many_transfers"}')
    assert _log(c)[-1]["details"]["terminal"] == "t3" and _reason(c) == "too_many_transfers"
    assert "receiving" not in c.backend.get_upload(opened[third.id]["id"])


# -- an upload whose hour passed, and a discard, at the last step ---------------------------------
@pytest.mark.parametrize("case", ["in its hour", "past its hour", "past it, one more opened"])
def test_bytes_an_address_delivers_after_its_uploads_hour_count_its_persons_sixteen_again(
        c, case):
    root, owner = c.nodes.user_root(), c.owner
    for n in range(15):  # a person's fifteen staged uploads
        data = b"held %d" % n
        record = c.uploads.open(owner, scope=root, name="f", mime="a/b", size=len(data),
                                sha256=hashlib.sha256(data).hexdigest())
        assert c.uploads.put(owner, record["id"], data) == "staged"
    record = c.uploads.open(owner, scope=root, name="a", mime="a/b", size=5, sha256=SHA)
    c.clock.now += 2690
    address, calls, opened = c.trust.address(record, owner), [], case.endswith("opened")

    async def receive():
        calls.append(1)
        if len(calls) == 2 and case != "in its hour":
            _later(c, T0 + 3610 - c.clock.now)  # its hour has passed with no bytes: no slot
            if opened:  # so the person may open one more
                c.uploads.open(owner, scope=root, name="g", mime="a/b", size=1, sha256="0" * 64)
        return [PART, {"type": "http.request", "body": b"lo"}][len(calls) - 1]
    before = len(_log(c))
    answer = asyncio.run(_sent(c, address, receive))
    assert sum(c.uploads.holds(r) for r in c.backend.list_uploads()) == 16
    assert [e["event"] for e in _log(c)[before:]] == ["upload.put"]
    assert _count(c, c.throttle._token(owner.id)) == 0 and _unmarked(c)
    assert c.blobs._own_names() == [] and c.backend.get_upload(record["id"])["staged"] != opened
    assert not c.trust.spend_address(address)
    if opened:
        assert answer == (429, b'{"error":"too_many_uploads"}')
        assert _reason(c) == "too_many_uploads" and SHA not in c.blobs._staged_names()
    else:
        assert answer[0] == 200 and _reason(c) == "staged"


@pytest.mark.parametrize("when", ["its client sends nothing", "its parts still arrive",
                                  "it stages"])
@pytest.mark.parametrize("route", ["address", "bearer"])
def test_a_discard_ends_a_running_transfers_read_which_stages_nothing(c, route, when,
                                                                      monkeypatch):
    if when == "its client sends nothing":
        monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    address, other, calls, during = _address(c), _address(c), [], []
    bearer = {"Authorization": f"Bearer {c.bot.secret}"}

    def discard():
        during.append(c.door.delete(f"/v1/uploads/{address['upload']}", headers=bearer))
        during.append(c.door.put(f"/v1/uploads/{other['upload']}", content=b"hi", headers=bearer))
        assert not _unmarked(c)  # the read is held until the transfer ends

    async def receive():
        calls.append(1)
        if len(calls) == 2 and when == "its parts still arrive":
            discard()
        elif len(calls) == 2:
            await asyncio.Event().wait()
        return [PART, {"type": "http.request", "body": b"l", "more_body": True}][len(calls) - 1]

    def staged(self):
        discard()
        return done(self)
    body, done = receive, Receiving.done
    if when == "it stages":
        monkeypatch.setattr(Receiving, "done", staged)
        body = Body(PART, {"type": "http.request", "body": b"lo"})

    async def run():
        task = asyncio.ensure_future(_sent(c, address, body, bearer=route == "bearer"))
        if when == "its client sends nothing":
            while len(calls) < 2:
                await asyncio.sleep(0.01)
            discard()
        return await asyncio.wait_for(task, 5)
    before = len(_log(c))
    assert asyncio.run(run()) == (404, NOT_FOUND)
    assert [r.status_code for r in during] == [200, 429]
    assert during[1].content == b'{"error":"too_many_transfers"}'
    assert len(calls) <= 2  # no part is read past the discard
    log = [e for e in _log(c)[before:] if e["details"].get("reason") != "too_many_transfers"]
    assert [e["event"] for e in log] == ["upload.discard", "context.fetch"]
    if route == "address":
        assert log[-1]["details"]["check"] == 5 and _bucket(c) == 1
    assert _unmarked(c) and not c.uploads.dropped and c.blobs._own_names() == []
    assert c.blobs._staged_names() == [] and not c.backend.get_upload(address["upload"])["staged"]
    r = c.door.put(f"/v1/uploads/{other['upload']}", content=b"hello", headers=bearer)
    assert r.status_code == 200  # the opener's read is free once the transfer has ended


def test_an_opener_that_opens_reads_and_discards_in_turn_reads_one_body_at_a_time(c, monkeypatch):
    monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    bearer = {"Authorization": f"Bearer {c.bot.secret}"}

    async def run():
        tasks = []
        for _ in range(4):
            upload, body = _address(c)["upload"], Body(PART)
            tasks.append(asyncio.ensure_future(_sent(c, {"upload": upload}, body, bearer=True)))
            while body.calls < 2:  # admitted, and reading
                await asyncio.sleep(0.01)
            assert sum(not t.done() for t in tasks) == 1
            assert c.door.delete(f"/v1/uploads/{upload}", headers=bearer).status_code == 200
            await asyncio.wait_for(asyncio.shield(tasks[-1]), 5)
        return [t.result() for t in tasks]
    assert asyncio.run(run()) == [(404, NOT_FOUND)] * 4 and _unmarked(c)


def test_a_discard_leaves_another_uploads_running_mark(c):
    upload, other = _address(c)["upload"], _address(c)["upload"]
    taken = c.uploads.admit(c.bot, other)
    assert c.uploads.discard(c.bot, upload, admin=False)
    assert c.backend.get_upload(other)["receiving"]["by"] == taken.name
    assert not c.uploads.dropped


@pytest.mark.parametrize("end", ["a discard", "its cut-off"])
@pytest.mark.parametrize("route", ["address", "bearer"])
def test_a_transfer_whose_end_waits_past_the_bounded_wait_is_busy_and_the_closer_clears_its_mark(
        c, route, end, monkeypatch):
    monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    if hasattr(c.backend.db, "iterdump"):
        c.backend.db.execute("PRAGMA busy_timeout = 50")
    else:
        c.backend._begin = c.backend._begin.replace("'10s'", "'50ms'")
    address, other, body = _address(c), _address(c), Body(PART)
    locker, held = Container(c.home), contextlib.ExitStack()
    bearer = {"Authorization": f"Bearer {c.bot.secret}"}
    cut = c.uploads.cut

    def then_held(*args, **kw):
        held.enter_context(locker.backend.atomic())  # the lock is another's from here on
        return cut(*args, **kw)
    monkeypatch.setattr(c.uploads, "cut", then_held)

    async def run():
        task = asyncio.ensure_future(_sent(c, address, body, bearer=route == "bearer"))
        while body.calls < 2:
            await asyncio.sleep(0.01)
        if end == "a discard":
            r = c.door.delete(f"/v1/uploads/{address['upload']}", headers=bearer)
            assert r.status_code == 200
        else:
            c.clock.now = c.backend.get_upload(address["upload"])["receiving"]["until"]
        return await asyncio.wait_for(task, 5)
    before = len(_log(c))
    with held:
        answer = asyncio.run(run())
    assert answer == (503, b'{"error":"busy"}')
    assert [e["event"] for e in _log(c)[before:]] == ["upload.discard"] * (end == "a discard")
    assert not _unmarked(c)  # its clear waited too
    c.uploads.unmark()  # the closer's step
    assert _unmarked(c) and not c.uploads.dropped and c.blobs._own_names() == []
    r = c.door.put(f"/v1/uploads/{other['upload']}", content=b"hello", headers=bearer)
    assert r.status_code == 200
    locker.close()


def test_a_discards_stop_forgets_a_name_once_its_mark_lapses_or_its_transfer_ends_here(c):
    upload, late = _address(c)["upload"], _address(c)["upload"]
    taken = c.uploads.admit(c.bot, upload)  # read by another process: nothing here ends it
    assert c.uploads.discard(c.bot, upload, admin=False)
    c.uploads.unmark()
    assert list(c.uploads.dropped) == [taken.name]
    c.clock.now = taken.until
    c.uploads.unmark()  # the closer's step
    assert not c.uploads.dropped
    assert c.backend.get_upload(upload)["receiving"]["by"] == taken.name  # lapsed, not cleared
    lapsing = c.uploads.admit(c.bot, late)
    c.clock.now = lapsing.until
    assert c.uploads.discard(c.bot, late, admin=False) and not c.uploads.dropped
    other = _address(c)["upload"]
    running = c.uploads.admit(c.bot, other)
    assert c.uploads.discard(c.bot, other, admin=False)
    assert list(c.uploads.dropped) == [running.name]
    assert not c.uploads.cut(c.bot, other, running.name) and not c.uploads.dropped


def test_a_discard_with_no_transfer_running_changes_only_discarded(c):
    upload = _address(c)["upload"]
    record = c.backend.get_upload(upload)
    r = c.door.delete(f"/v1/uploads/{upload}", headers={"Authorization": f"Bearer {c.bot.secret}"})
    assert (r.status_code, c.backend.get_upload(upload)) == (200, {**record, "discarded": True})


def test_a_bearer_put_to_anothers_running_upload_is_refused_as_absent(c):
    address = _address(c)
    c.uploads.admit(c.bot, address["upload"])  # its opener's transfer runs
    before = len(_log(c))
    r = c.door.put(f"/v1/uploads/{address['upload']}", content=b"hello",
                   headers={"Authorization": f"Bearer {c.owner.secret}"})
    assert _refused(r) and [e["event"] for e in _log(c)[before:]] == ["context.fetch"]


@pytest.mark.parametrize("end", ["delivered", "cut off"])
def test_a_bearer_put_whose_upload_hour_passes_meanwhile_is_refused_and_probed(c, end,
                                                                               monkeypatch):
    monkeypatch.setattr("egzos.api.app.RECEIVE_WAIT_SECONDS", 0.01)
    upload, calls = _address(c)["upload"], []
    c.clock.now += 3000

    async def receive():
        calls.append(1)
        if len(calls) == 2:
            c.clock.now += 1000  # its hour passes
            if end == "cut off":
                c.clock.now += 1800
                await asyncio.Event().wait()
        return [PART, {"type": "http.request", "body": b"lo"}][len(calls) - 1]
    before = len(_log(c))
    sent = _sent(c, {"upload": upload}, receive, bearer=True)
    assert asyncio.run(asyncio.wait_for(sent, 5)) == (404, NOT_FOUND)
    assert [e["event"] for e in _log(c)[before:]] == ["context.fetch"] and _unmarked(c)
