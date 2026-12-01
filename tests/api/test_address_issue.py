# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 2a's issue at the door: `POST /v1/uploads` answers with the bytes' address
where one can be given, and `POST /v1/uploads/{id}/address` hands its opener a fresh one, appending
nothing; every other case is §3's one refusal and §4's probe. The address is on the container's
public origin, whatever a request's headers say, and is carried only by its opener's own answers.
On sqlite, and on postgres when `EGZOS_TEST_POSTGRES` names a database, with
`test_address_refusals.py`'s container and door."""

from __future__ import annotations

import dataclasses
import hashlib
import json
import logging
from urllib.parse import parse_qs, quote, urlsplit

import pytest
import test_address_refusals as at_door
import test_copy_entry as signed

from egzos._types import StorageBusy
from egzos.store.uploads import issue
from egzos.trust import _utc

c, door, sign = at_door.c, signed.door, signed.sign
NOT_FOUND, INVALID, GHOST = at_door.NOT_FOUND, at_door.INVALID, at_door.GHOST
DATA = b"hello"
SHA = hashlib.sha256(DATA).hexdigest()
OWN = "http://127.0.0.1:7426"  # the origin the test door binds
HOSTILE = {"Host": "evil.example", "X-Forwarded-Host": "evil.example", "X-Forwarded-Proto": "http",
           "X-Forwarded-For": "203.0.113.9", "Forwarded": "host=evil.example;proto=http"}
ISSUED = {"upload", "put_url", "put_expires_at"}


def _bearer(token, **extra) -> dict[str, str]:
    return {"Authorization": f"Bearer {token.secret}", **extra}


def _open(c, token, *, headers=None, data=DATA):
    return c.door.post("/v1/uploads", headers=headers or _bearer(token), json={
        "scope": c.nodes.user_root().id, "name": "a.bin", "mime": "a/b", "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest()})


def _opened(c, token) -> dict:
    r = _open(c, token)
    assert r.status_code == 200, r.content
    return r.json()


def _fresh(c, token, upload, **kw):
    return c.door.post(f"/v1/uploads/{upload}/address", headers=_bearer(token), **kw)


def _query(url: str) -> dict[str, str]:
    return {k: v for k, (v,) in parse_qs(urlsplit(url).query, strict_parsing=True).items()}


def _log(c) -> list[dict]:
    return list(c.backend.audit_iter())


def _refused(r) -> bool:
    return (r.status_code, r.content, r.headers["cache-control"]) == (404, NOT_FOUND, "no-store")


# -- the open's answer ----------------------------------------------------------------------------
def test_an_open_answers_put_url_on_the_public_origin_and_put_expires_at_900_seconds_on(c):
    before = len(_log(c))
    opened = _opened(c, c.owner)
    assert set(opened) == {"upload", "expires_at", "put_url", "put_expires_at"}
    assert opened["put_expires_at"] == _utc(c.clock() + 900) != opened["expires_at"]
    url = urlsplit(opened["put_url"])
    assert (url.scheme, url.netloc, url.path) == ("http", "127.0.0.1:7426",
                                                  f"/v1/uploads/{opened['upload']}")
    query = _query(opened["put_url"])
    assert list(query) == ["opener", "size", "sha256", "expires_at", "sig"]
    assert query | {"upload": opened["upload"]} == {
        "upload": opened["upload"], "opener": c.owner.id, "size": "5", "sha256": SHA,
        "expires_at": opened["put_expires_at"], "sig": query["sig"]}
    assert c.trust.verify_address({"upload": opened["upload"], **query})
    assert quote(opened["put_expires_at"], safe=":") in url.query
    assert len(_log(c)) == before  # an open appends nothing, its address included


@pytest.mark.parametrize("named", [None, "https://box.example"])
def test_the_public_origin_names_put_url_whatever_host_or_forwarded_headers_say(c, named):
    if named:
        c.set_config("identity.origin", named, token=c.owner)
    opened = _open(c, c.owner, headers=_bearer(c.owner, **HOSTILE)).json()
    c.clock.now += 1
    fresh = c.door.post(f"/v1/uploads/{opened['upload']}/address",
                        headers=_bearer(c.owner, **HOSTILE)).json()
    for url in (opened["put_url"], fresh["put_url"]):
        assert url.startswith(f"{named or OWN}/v1/uploads/{opened['upload']}?")
        assert "evil" not in url and "203.0.113.9" not in url


def test_an_open_with_a_key_that_signs_nothing_opens_the_upload_with_no_address(c):
    (c.home / "grant.key").write_bytes(b"short")
    opened = _opened(c, c.bot)
    assert set(opened) == {"upload", "expires_at"}
    assert c.backend.get_upload(opened["upload"])["principal"] == c.bot.id
    assert _refused(_fresh(c, c.bot, opened["upload"]))


def test_an_open_whose_address_waits_on_a_busy_store_is_still_open_with_no_address(
        c, monkeypatch):
    def waited(*args, **kw):
        raise StorageBusy
    monkeypatch.setattr(c.backend, "forget_grants", waited)
    opened = _opened(c, c.owner)
    assert set(opened) == {"upload", "expires_at"} and c.backend.get_upload(opened["upload"])
    r = _fresh(c, c.owner, opened["upload"])  # the route answers as `StorageBusy` does
    assert (r.status_code, r.json()) == (503, {"error": "busy"})


def test_no_address_is_issued_where_no_origin_can_be_named(c):
    record = c.backend.get_upload(_opened(c, c.bot)["upload"])
    assert issue(c, c.bot, record, None) is None and issue(c, c.bot, record, "") is None
    assert issue(c, c.bot, record, OWN) is not None


def test_put_url_percent_encodes_an_opener_id_that_holds_percent_colon_plus_and_space(c):
    odd = "agent%:a%3Ab:c+d e&f=g"
    record = {**c.backend.get_upload(_opened(c, c.bot)["upload"]), "principal": odd}
    url = issue(c, dataclasses.replace(c.bot, id=odd), record, OWN)["put_url"]
    assert _query(url)["opener"] == odd
    assert c.trust.verify_address({"upload": record["id"], **_query(url)})


def test_an_open_and_a_fresh_address_carry_no_header_beyond_a_plain_open(c):
    plain = set(_open(c, _no_remember(c)).headers) | {"content-length"}
    r = _open(c, c.bot)
    c.clock.now += 1
    fresh = _fresh(c, c.bot, r.json()["upload"])
    for answer in (r, fresh):
        assert answer.json()["put_url"] not in json.dumps(dict(answer.headers))
        assert set(answer.headers) <= plain


# -- the fresh address ----------------------------------------------------------------------------
def test_a_fresh_address_is_handed_to_its_opener_and_appends_nothing(c):
    opened = _opened(c, c.bot)
    c.clock.now += 2700  # exactly 900 seconds left
    before = len(_log(c))
    r = _fresh(c, c.bot, opened["upload"])
    assert r.status_code == 200 and set(r.json()) == ISSUED
    fresh = r.json()
    assert fresh["upload"] == opened["upload"] and fresh["put_url"] != opened["put_url"]
    assert fresh["put_expires_at"] == _utc(c.clock() + 900)
    assert fresh["put_url"].startswith(f"{OWN}/v1/uploads/{opened['upload']}?")
    assert len(_log(c)) == before


def _no_remember(c):
    return c.auth.mint(principal="client", owner="bot", client="probe", role="reader",
                       scopes=["*"], actor="owner", by_principal="interactive")


REFUSED = {
    "no such upload": lambda c, u: (c.bot, GHOST),
    "another opener's upload": lambda c, u: (c.owner, u),
    "another token of the same owner": lambda c, u: (c.auth.mint(
        principal="client", owner="bot", client="probe", role="contributor", scopes=["*"],
        actor=at_door.OWNER, by_principal="interactive"), u),
    "a token without remember": lambda c, u: (_no_remember(c), u),
    "a discarded upload": lambda c, u: (c.uploads.discard(c.bot, u, admin=False) and c.bot, u),
    "an expired upload": lambda c, u: (setattr(c.clock, "now", c.clock.now + 3600) or c.bot, u),
    "under 900 seconds left": lambda c, u: (setattr(c.clock, "now", c.clock.now + 2701) or c.bot,
                                            u),
    "its bytes arrived": lambda c, u: (c.door.put(
        f"/v1/uploads/{u}", headers=_bearer(c.bot), content=DATA).status_code == 200 and c.bot, u),
    "its item written": lambda c, u: (c.door.put(
        f"/v1/uploads/{u}", headers=_bearer(c.bot), content=DATA) and c.door.post(
        "/v1/items", headers=_bearer(c.bot), json={"kind": "artifact", "upload": u}).status_code
        == 200 and c.bot, u),
    "remember lost on its scope": lambda c, u: (
        setattr(c.trust, "covers", lambda token, node: False) or c.bot, u),
    "a key that signs nothing": lambda c, u: (
        (c.home / "grant.key").write_bytes(b"short") and c.bot, u),
}


@pytest.mark.parametrize("case", REFUSED)
def test_every_case_with_no_fresh_address_is_the_one_refusal_and_the_one_probe(c, case):
    upload = _opened(c, c.bot)["upload"]
    token, named = REFUSED[case](c, upload)
    assert token
    before = len(_log(c))
    r = _fresh(c, token, named)
    assert _refused(r) and set(r.headers) == set(_fresh(c, c.bot, GHOST).headers)
    entry = _log(c)[before]
    assert (entry["event"], entry["principal"]) == ("context.fetch", token.principal)
    assert {k: entry["details"][k] for k in ("ref", "items", "layers", "withheld")} == {
        "ref": named, "items": [], "layers": [], "withheld": 0}
    assert "put_url" not in r.text and "sig" not in r.text


def test_the_address_route_takes_no_body_and_no_query(c):
    upload = _opened(c, c.bot)["upload"]
    for kw in ({"content": b"{}"}, {"json": {}}, {"content": b" "}):
        r = _fresh(c, c.bot, upload, **kw)
        assert (r.status_code, r.content) == (400, INVALID)
    r = c.door.post(f"/v1/uploads/{upload}/address?x=1", headers=_bearer(c.bot))
    assert (r.status_code, r.content) == (400, INVALID)
    assert _fresh(c, c.bot, upload, content=b"").status_code == 200
    r = _fresh(c, _no_remember(c), upload, content=b"{}")  # the capability before the body
    assert _refused(r)


def test_an_earlier_address_stays_good_beside_a_fresh_one(c):
    opened = _opened(c, c.bot)
    c.clock.now += 1
    assert _fresh(c, c.bot, opened["upload"]).status_code == 200
    r = c.door.put(opened["put_url"], content=DATA)
    assert (r.status_code, r.json()) == (200, {"upload": opened["upload"], "sha256": SHA})


def test_an_address_minted_before_a_rotation_takes_no_bytes_and_a_fresh_one_does(c):
    """rest.md §6: the owner's rotation voids every outstanding address with every grant. The
    upload stands, and its opener is handed a fresh address under the new key."""
    opened = _opened(c, c.bot)
    c.trust.rotate(token=c.owner)
    assert _refused(c.door.put(opened["put_url"], content=DATA))
    fresh = _fresh(c, c.bot, opened["upload"])
    assert fresh.status_code == 200
    r = c.door.put(fresh.json()["put_url"], content=DATA)
    assert (r.status_code, r.json()) == (200, {"upload": opened["upload"], "sha256": SHA})
    assert [e["event"] for e in _log(c) if e["event"].startswith("blob.")] == ["blob.rotate"]


# -- end to end -----------------------------------------------------------------------------------
def _item(c, token, upload):
    return c.door.post("/v1/items", headers=_bearer(token),
                       json={"kind": "artifact", "upload": upload})


@pytest.mark.parametrize("who", ["person", "agent"])
def test_an_open_then_a_bearerless_put_to_its_put_url_then_an_item_end_to_end(c, who):
    token = c.owner if who == "person" else c.bot
    opened = _opened(c, token)
    r = c.door.put(opened["put_url"], content=DATA)  # no Authorization header
    assert (r.status_code, r.json()) == (200, {"upload": opened["upload"], "sha256": SHA})
    assert _refused(c.door.put(opened["put_url"], content=DATA))  # good exactly once
    r = _item(c, token, opened["upload"])
    assert r.status_code == 200
    item = r.json()["item"]
    assert (item["content"]["sha256"], item["provenance"]["actor"]) == (SHA, token.owner)
    assert c.blobs.get(SHA) is not None  # an agent's is kept at once too


@pytest.mark.parametrize("who", ["person", "agent"])
def test_a_fresh_address_after_one_spent_on_wrong_bytes_delivers_them_end_to_end(c, who):
    token = c.owner if who == "person" else c.bot
    opened = _opened(c, token)
    r = c.door.put(opened["put_url"], content=b"hellx")
    assert (r.status_code, r.content) == (400, INVALID)
    assert _refused(c.door.put(opened["put_url"], content=DATA))  # spent
    c.clock.now += 1
    fresh = _fresh(c, token, opened["upload"]).json()
    assert c.door.put(fresh["put_url"], content=DATA).status_code == 200
    assert _item(c, token, opened["upload"]).status_code == 200
    assert _refused(_fresh(c, token, opened["upload"]))  # its bytes arrived


@pytest.mark.parametrize("client_id", ["box", "helper"])
def test_a_signed_in_person_or_agent_puts_to_its_put_url_and_writes_the_item(c, door, sign,
                                                                              client_id):
    headers = sign(client_id)  # a provider principal: its id is `kind:part:part`
    r = door.post("/v1/uploads", headers=headers, json={
        "scope": c.nodes.user_root().id, "name": "a.bin", "mime": "a/b", "size": 5,
        "sha256": SHA})
    opened = r.json()
    assert r.status_code == 200 and ":" in _query(opened["put_url"])["opener"]
    assert c.backend.get_upload(opened["upload"])["principal"] == _query(opened["put_url"])[
        "opener"]
    assert door.put(opened["put_url"], content=DATA).status_code == 200
    r = door.post("/v1/items", headers=headers, json={"kind": "artifact",
                                                      "upload": opened["upload"]})
    assert r.status_code == 200 and r.json()["item"]["content"]["sha256"] == SHA


# -- where the address goes -----------------------------------------------------------------------
def test_an_address_is_carried_only_by_its_openers_own_answers(c, caplog):
    caplog.set_level(logging.DEBUG)
    mine, other = _opened(c, c.bot), _opened(c, c.bot)
    c.clock.now += 1
    fresh = _fresh(c, c.bot, mine["upload"]).json()
    handed = [mine, other, fresh]
    answers = [_fresh(c, c.owner, mine["upload"]), _fresh(c, c.bot, GHOST),
               c.door.put(other["put_url"], content=b"hellx"),
               c.door.put(other["put_url"], content=DATA),
               c.door.put(f"/v1/uploads/{other['upload']}", headers=_bearer(c.bot), content=DATA)]
    assert c.door.put(fresh["put_url"], content=DATA).status_code == 200
    item = _item(c, c.bot, mine["upload"]).json()["item"]
    c.clock.now += 3600  # `other` is an orphan now, listed to the owner
    for path in ("/v1/pending", f"/v1/items/{item['id']}", "/v1/fetch", "/v1/inbox"):
        answers += [c.door.get(path, headers=_bearer(t)) for t in (c.owner, c.bot)]
    assert any(other["upload"] in r.text for r in answers)  # the orphan row is listed
    values = set()
    for a in handed:
        values |= {a["put_url"], urlsplit(a["put_url"]).query, a["put_expires_at"],
                   quote(a["put_expires_at"]), _query(a["put_url"])["sig"]}
    kept = [json.dumps(e) for e in _log(c)] + [r.text + json.dumps(dict(r.headers))
                                               for r in answers]
    kept += [m.getMessage() for m in caplog.records if not m.name.startswith("httpx")]  # ours
    if hasattr(c.backend.db, "iterdump"):  # sqlite: every row but the spent records, which by
        kept += [line for line in c.backend.db.iterdump()  # contract keep `expires_at`
                 if "spent_grants" not in line]
    assert [v for v in values for text in kept if v in text] == []
