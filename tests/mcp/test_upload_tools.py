# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.7's upload tools, open, address, finish and discard: each calls the store functions
its route calls, appends what its route appends and nothing more, takes only the caller's own
upload, and answers every refusal that names an upload as one, with the route's probe. The bytes
travel by the caller's own `PUT` to `put_url`, with no bearer, and `put_url` appears in no answer
but the one that asked for it. The file tools' descriptions name the limits in force each time the
tool list is served. Over stdio and at `/mcp`, on sqlite, and on postgres when `EGZOS_TEST_POSTGRES`
names a database, with `test_address_refusals.py`'s container."""

from __future__ import annotations

import asyncio
import base64
import dataclasses
import hashlib
import json
import logging
import sys
from pathlib import Path
from unittest.mock import Mock
from urllib.parse import urlsplit

import httpx2
import pytest
from mcp import Client
from mcp.client.streamable_http import streamable_http_client

sys.path.insert(0, str(Path(__file__).parents[1] / "api"))
import test_address_refusals as at_door  # noqa: E402
from test_keep import before_the_step  # noqa: E402

from egzos._types import StorageBusy  # noqa: E402
from egzos.container import OWNER  # noqa: E402
from egzos.identity import GrantToken  # noqa: E402
from egzos.mcp.server import NOT_LIVE, build, build_server  # noqa: E402
from egzos.store.uploads import AGENT_BYTELESS_MAX, FILE_CALL_MAX_BYTES, MAX_HELD  # noqa: E402

c = at_door.c
OWN = "http://127.0.0.1:7426"  # the origin the test door binds
DATA = b"hello"
SHA = hashlib.sha256(DATA).hexdigest()
GONE = {"ok": False, "reason": "upload not found"}
ISSUED = {"ok", "upload", "expires_at", "put_url", "put_expires_at"}
SHAPE = {"name": "a.bin", "mime": "a/b", "size": len(DATA), "sha256": SHA}


def _session(c, token, calls, *, http=False, raw=False):
    """The tool list and each call's answer, through a real MCP client: over stdio as the door
    started with `token`, or at the door's `/mcp` with `token` as the bearer; with `raw`, each
    answer as the text the door wrote."""
    async def go(client):
        listed = {t.name: t.description for t in (await client.list_tools()).tools}
        out = [await client.call_tool(name, args) for name, args in calls]
        return listed, [r.content[0].text if r.is_error or raw else json.loads(r.content[0].text)
                        for r in out]

    async def run():
        if not http:  # a provider's token is built per call, so it is never a stdio door's own
            server = (build(c, lambda: token, origin=lambda: OWN) if isinstance(token, GrantToken)
                      else build_server(c, token))
            async with Client(server) as client:
                return await go(client)
        app = c.door.app
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            headers=_bearer(token),
        ) as h, Client(streamable_http_client(f"{OWN}/mcp", http_client=h)) as client:
            return await go(client)

    return asyncio.run(run())


def _call(c, token, tool, http=False, **arguments):
    return _session(c, token, [(tool, arguments)], http=http)[1][0]


def _open(c, token, http=False, scope=None, **shape):  # `DATA`, in the caller's root by default
    return _call(c, token, "egzos_upload_open", http, **{**SHAPE, **shape},
                 scope=c.nodes.user_root().id if scope is None else scope)


def _put(c, url, data=DATA):
    parts = urlsplit(url)
    return c.door.put(f"{parts.path}?{parts.query}", content=data)


def _log(c):
    return list(c.backend.audit_iter())


def _bearer(token):  # a provider principal's bearer is its id here (the `alice` fixture)
    return {"Authorization": f"Bearer {token.secret or token.id}"}


@pytest.fixture
def alice(c, monkeypatch):
    """A provider person, alice, and her agents `one` and `two`, `writer` without `fetch` and
    `reader` without `remember`, each read afresh from her grant and its registration whenever
    the door verifies its bearer, as a provider token is verified."""
    c.identity.grant_user("alice", name="alice", role="admin", scopes=["*"], actor=OWNER,
                          principal="interactive")
    agents = {"one": ["fetch", "remember"], "two": ["fetch", "remember"], "writer": ["remember"],
              "reader": ["fetch"]}
    for client_id, capabilities in agents.items():
        c.backend.put_agent_registration({
            "client_id": client_id, "sub": "alice", "name": client_id, "scopes": ["*"],
            "capabilities": capabilities, "created_at": "2026-11-28T00:00:00Z",
            "revoked": False})
    fresh = {t().id: t for t in [lambda: c.identity._person("alice", "box")] + [
        lambda n=n: c.identity._agent(n, "alice") for n in agents]}
    monkeypatch.setattr(c.identity, "verify", lambda v: fresh[v]() if v in fresh else None)
    return [t() for t in fresh.values()]


@pytest.fixture(params=["stdio", "/mcp"])
def http(request, c):
    if request.param == "stdio":  # a stdio door hands out an address once an origin is named
        c.set_config("identity.origin", OWN, token=c.owner)
    return request.param == "/mcp"


# -- open, then the bytes at put_url ---------------------------------------------------------------
def test_an_open_hands_put_url_and_a_put_with_no_bearer_stages_the_bytes(c, http):
    c.set_config("blobs.upload_max_bytes", len(DATA), token=c.owner)  # a file at the limit opens
    before = len(_log(c))
    opened = _open(c, c.bot, http)
    assert set(opened) == ISSUED and opened["ok"] is True
    assert opened["put_url"].startswith(f"{OWN}/v1/uploads/{opened['upload']}?")
    record = c.backend.get_upload(opened["upload"])
    assert (record["principal"], record["expires_at"]) == (c.bot.id, opened["expires_at"])
    assert len(_log(c)) == before  # an open appends nothing, as at the route
    r = _put(c, opened["put_url"])
    assert (r.status_code, r.json()) == (200, {"upload": opened["upload"], "sha256": SHA})
    assert c.backend.get_upload(opened["upload"])["staged"] is True


def test_upload_open_answers_a_place_lost_under_its_lock_as_an_absent_one(c, http, monkeypatch):
    opened = _open(c, c.bot, http)  # the place opens while its caller covers it
    assert opened["ok"] is True
    before = len(c.backend.list_uploads(principal=c.bot.id))
    # The tool's lookup still finds the place; under the lock its caller no longer covers it.
    monkeypatch.setattr(c.store, "covers_now", lambda token, node: False)
    assert _open(c, c.bot, http) == {"ok": False, "reason": "scope not found"}
    e1 = _log(c)[-1]
    # The same token, refused at the tool's lookup for the same place.
    monkeypatch.setattr(c.trust, "covers", lambda token, node: False)
    assert _open(c, c.bot, http) == {"ok": False, "reason": "scope not found"}
    e2 = _log(c)[-1]
    assert e1["event"] == e2["event"] == "context.fetch" and e1["seq"] < e2["seq"]
    chained = {"seq", "ts", "hash", "prev_hash"}  # each entry's own place in the chain
    assert ({k: v for k, v in e1.items() if k not in chained}
            == {k: v for k, v in e2.items() if k not in chained})
    assert len(c.backend.list_uploads(principal=c.bot.id)) == before


def test_an_open_that_finds_the_store_busy_stays_open_for_a_fresh_address(c, http, monkeypatch):
    one = Mock(side_effect=[StorageBusy(), {"put_url": "fresh", "put_expires_at": "then"}])
    monkeypatch.setattr("egzos.mcp.server.issue", one)  # the one issue function, busy at first
    opened = _open(c, c.bot, http)
    assert set(opened) == {"ok", "upload", "expires_at"} and c.backend.get_upload(opened["upload"])
    fresh = _call(c, c.bot, "egzos_upload_address", http, upload=opened["upload"])
    assert fresh["put_url"] == "fresh"
    assert [call.args[2]["id"] for call in one.call_args_list] == [opened["upload"]] * 2


@pytest.mark.parametrize("why", ["stdio with no origin named", "a key that signs nothing"])
def test_where_no_address_can_be_given_an_open_opens_nothing(c, why):
    http = why == "a key that signs nothing"
    if http:
        (c.home / "grant.key").write_bytes(b"short")
    before = len(_log(c))
    for size in (5, FILE_CALL_MAX_BYTES):
        assert _open(c, c.bot, http, size=size) == {"ok": False, "reason": "use_add_file"}
    big = FILE_CALL_MAX_BYTES + 1
    assert _open(c, c.bot, http, size=big) == {
        "ok": False, "reason": "too_big", "limit": "file_call_max_bytes",
        "max_bytes": FILE_CALL_MAX_BYTES}
    assert c.backend.list_uploads() == [] and len(_log(c)) == before
    if not http:  # nor a fresh address over stdio, for an upload the route opened
        upload = c.uploads.open(c.bot, scope=c.nodes.user_root(), **SHAPE)["id"]
        assert _call(c, c.bot, "egzos_upload_address", upload=upload) == GONE
        assert "sig=" not in json.dumps(_log(c))


def test_an_open_over_the_limit_is_too_big_naming_upload_max_bytes(c, http):
    c.set_config("blobs.upload_max_bytes", 4, token=c.owner)
    c.set_config("identity.origin", None, token=c.owner)  # the container's own limit comes first
    before = len(_log(c))  # a size is a shape: no place is looked up for it
    assert _open(c, c.bot, http, scope="Nowhere") == {"ok": False, "reason": "too_big",
                                                      "limit": "upload_max_bytes", "max_bytes": 4}
    for bad in ({"size": -1}, {"name": "a\u202eb"}, {"mime": "a/b; c=d"}, {"sha256": "A" * 64},
                {"scope": ""}, {"scope": "x" * 1025}):
        assert _open(c, c.bot, http, **{"scope": "x", "size": 1, **bad}) == (
            "Error executing tool egzos_upload_open: invalid_request")
    assert c.backend.list_uploads() == [] and len(_log(c)) == before


# -- a fresh address -------------------------------------------------------------------------------
def test_a_404_from_put_url_is_followed_by_a_fresh_address(c, http):
    opened = _open(c, c.bot, http)
    assert _put(c, opened["put_url"], b"wrong").status_code == 400  # it spends the address
    assert _put(c, opened["put_url"]).status_code == 404
    c.clock.now += 1
    before = len(_log(c))
    fresh = _call(c, c.bot, "egzos_upload_address", http, upload=opened["upload"])
    assert set(fresh) == {"ok", "upload", "put_url", "put_expires_at"} and fresh["ok"] is True
    assert fresh["put_url"] != opened["put_url"] and len(_log(c)) == before  # appends nothing
    assert _put(c, fresh["put_url"]).status_code == 200
    # Its bytes arrived: no address is given, and the refusal is the one every case gets.
    assert _call(c, c.bot, "egzos_upload_address", http, upload=opened["upload"]) == GONE
    (probe,) = _log(c)[-1:]
    assert (probe["event"], probe["details"]["items"]) == ("context.fetch", [])


# -- the caller's own upload alone -----------------------------------------------------------------
def test_every_tool_takes_only_the_callers_own_upload_with_one_answer_and_the_routes_probe(c):
    c.set_config("identity.origin", OWN, token=c.owner)
    upload = _open(c, c.bot)["upload"]
    other, reader = (c.auth.mint(principal="client", owner=n, client=n, role=role, scopes=["*"],
                                 actor=OWNER, by_principal="interactive")
                     for n, role in (("other", "contributor"), ("reader", "reader")))
    keep = ("event", "actor", "principal", "subject", "scope")
    probes = []
    for token, tool, ref in [(other, "egzos_upload_address", upload),
                             (other, "egzos_upload_discard", upload),
                             (c.owner, "egzos_upload_address", upload),
                             (reader, "egzos_upload_address", upload),
                             (c.bot, "egzos_upload_address", at_door.GHOST),
                             (c.bot, "egzos_upload_discard", at_door.GHOST),
                             (c.bot, "egzos_upload_discard", "not-an-id")]:
        before = len(_log(c))
        assert _call(c, token, tool, upload=ref) == GONE
        (probe,) = _log(c)[before:]
        probes.append([probe[k] for k in keep] + [{**probe["details"], "ref": "-"}])
        assert probe["details"]["ref"] == ref and probe["details"]["items"] == []
    route = c.door.delete(f"/v1/uploads/{upload}",
                          headers={"Authorization": f"Bearer {other.secret}"})
    assert route.status_code == 404
    (probe,) = _log(c)[-1:]
    assert probes[1] == [probe[k] for k in keep] + [{**probe["details"], "ref": "-"}]
    assert _open(c, c.bot, scope="Nowhere") == {"ok": False, "reason": "scope not found"}
    assert _log(c)[-1]["details"]["ref"] == "Nowhere" and len(c.backend.list_uploads()) == 1
    c.auth.revoke(c.bot.id, actor=OWNER, principal="interactive")  # one answer, nothing appended
    before, own = len(_log(c)), {"upload": upload}
    _, dead = _session(c, c.bot, [("egzos_upload_open", {"scope": "x", **SHAPE}),
                                  ("egzos_upload_address", own), ("egzos_upload_discard", own),
                                  ("egzos_upload_finish", own)])
    assert dead == [json.loads(NOT_LIVE)] * 4 and len(_log(c)) == before
    assert c.backend.get_upload(upload)["discarded"] is False


def test_a_persons_discard_of_an_orphan_its_agent_opened_stays_the_routes(c):
    c.identity.grant_user("alice", name="alice", role="admin", scopes=["*"], actor=OWNER,
                          principal="interactive")
    c.backend.put_agent_registration({
        "client_id": "one", "sub": "alice", "name": "one", "capabilities": ["remember"],
        "scopes": ["*"], "created_at": "2026-11-28T00:00:00Z", "revoked": False})
    agent, person = c.identity._agent("one", "alice"), c.identity._person("alice", "box")
    upload = _open(c, agent)["upload"]
    assert _put(c, _call(c, agent, "egzos_upload_address", upload=upload)["put_url"]).is_success
    c.clock.now += 3601  # its bytes staged and its hour run out: its person's orphan
    assert _call(c, person, "egzos_upload_discard", upload=upload) == GONE
    assert c.backend.get_upload(upload)["discarded"] is False
    assert c.uploads.discard(person, upload, admin=False)  # as `DELETE /v1/uploads/{id}` does


def test_a_discard_frees_the_slot_and_appends_upload_discard(c, http):
    opened = [_open(c, c.bot, http)["upload"] for _ in range(AGENT_BYTELESS_MAX)]
    before = len(_log(c))
    assert _open(c, c.bot, http) == {"ok": False, "reason": "too_many_uploads"}
    assert len(c.backend.list_uploads()) == AGENT_BYTELESS_MAX and len(_log(c)) == before
    assert _call(c, c.bot, "egzos_upload_discard", http, upload=opened[0]) == {"ok": True}
    (entry,) = _log(c)[before:]
    assert (entry["event"], entry["subject"], entry["actor"]) == (
        "upload.discard", opened[0], "bot")
    assert c.backend.get_upload(opened[0])["discarded"] is True
    assert _open(c, c.bot, http, size=0, sha256=hashlib.sha256(b"").hexdigest())["ok"] is True
    assert _call(c, c.bot, "egzos_upload_discard", http, upload=opened[0]) == GONE


# -- put_url only in the answer that asked for it --------------------------------------------------
def test_put_url_is_in_no_other_answer_no_entry_and_no_log_line(c, http, caplog):
    caplog.set_level(logging.DEBUG)
    opened = _open(c, c.bot, http)
    fresh = _call(c, c.bot, "egzos_upload_address", http, upload=opened["upload"])
    sigs = [urlsplit(u["put_url"]).query.rsplit("sig=", 1)[1] for u in (opened, fresh)]
    _, answers = _session(c, c.bot, [
        ("egzos_fetch", {}), ("egzos_inbox", {}), ("egzos_places", {}), ("egzos_limits", {}),
        ("egzos_upload_discard", {"upload": at_door.GHOST}),
        ("egzos_upload_address", {"upload": at_door.GHOST})], http=http)
    _put(c, opened["put_url"], b"wrong")
    _put(c, opened["put_url"])  # spent: refused
    assert _call(c, c.bot, "egzos_upload_discard", http, upload=opened["upload"]) == {"ok": True}
    lines = [r.getMessage() for r in caplog.records if not r.name.startswith("httpx")]
    seen = [json.dumps([answers, _log(c), c.backend.list_uploads()]), *lines,  # its client aside
            c.door.get("/v1/pending", headers={"Authorization": f"Bearer {c.owner.secret}"}).text]
    assert all(s not in text and '"put_url"' not in text for text in seen for s in sigs)


# -- the descriptions ------------------------------------------------------------------------------
def test_the_descriptions_name_the_limits_in_force_when_the_list_is_served(c):
    async def listed(client):
        return {t.name: t.description for t in (await client.list_tools()).tools}

    async def twice():  # one door, built once, listing before and after the limits change
        app = c.door.app
        async with app.router.lifespan_context(app), httpx2.AsyncClient(
            transport=httpx2.ASGITransport(app=app),
            headers={"Authorization": f"Bearer {c.bot.secret}"},
        ) as h, Client(streamable_http_client(f"{OWN}/mcp", http_client=h)) as client:
            first = await listed(client)
            c.set_config("blobs.upload_max_bytes", 70000, token=c.owner)
            c.backend.put_config("blobs.inline_max_bytes", 1234)  # read as it stands
            seq = len(_log(c))
            return first, await listed(client), seq

    first, then, seq = asyncio.run(twice())
    assert "up to 104857600 bytes (`upload_max_bytes`, the smaller" in first["egzos_upload_open"]
    assert f"at most {FILE_CALL_MAX_BYTES} bytes" in first["egzos_add_file"]
    assert "up to 70000 bytes (`upload_max_bytes`, the smaller" in then["egzos_upload_open"]
    assert ("Where this door can give no address it opens nothing: a file up to 70000 bytes "
            "answers `use_add_file`") in then["egzos_upload_open"]
    assert "at most 70000 bytes" in then["egzos_add_file"]
    assert "up to 1234 bytes (`inline_max_bytes`)" in then["egzos_get"]
    assert len(_log(c)) == seq  # listing reads the limits and appends nothing


#: rest.md §4.7, "Each file tool's description says": one fact a line, for the tools that state it.
FACTS = [
    ("egzos_upload_open", "`scope` is the place to save in. A place is named by its path"),
    ("egzos_upload_open", "`size` is the file's length in bytes"),
    ("egzos_upload_open", "`sha256` its SHA-256 as 64 lowercase hex characters"),
    ("egzos_upload_open", "`mime` is a `type/subtype` with no parameters"),
    ("egzos_add_file", "standard base64 with padding, on one line, with no `data:` prefix"),
    ("egzos_add_file", "can reach this container sends every file through the upload tools"),
    ("egzos_upload_open", "as the whole body of one `PUT` to `put_url`"),
    ("egzos_upload_open", "sends the bytes, as they are,"),
    ("egzos_upload_open", "with no `Authorization` header and any `Content-Type`"),
    ("egzos_upload_open", "before `put_expires_at`"),
    ("egzos_upload_open", "saved only by egzos_upload_finish, before `expires_at`"),
    ("egzos_upload_address", "A `404` from `put_url` means one call to egzos_upload_address for a "
     "fresh address, or to egzos_upload_finish where that answers `upload not found`, and a wait"),
    ("egzos_upload_address", "a `400` means the bytes did not match `size` or `sha256`"),
    ("egzos_upload_open", "no tool saves it, so tell your person its size and the limit"),
    ("egzos_upload_open", "`too_many_uploads` means finish or discard your own uploads: an agent "
     f"holds at most {AGENT_BYTELESS_MAX} open before their bytes arrive, and its person "
     f"{MAX_HELD} at once"),
    ("egzos_upload_open", "An answer with no `put_url` means asking egzos_upload_address for one"),
    ("egzos_add_file", "A larger file answers `too_big` with the limit: send it with "
     "egzos_upload_open"),
    ("egzos_upload_address", "Any other upload answers `upload not found`"),
    ("egzos_upload_discard", "Any other upload answers `upload not found`"),
    ("egzos_upload_finish", "After a `PUT` whose answer did not arrive, call this first: it saves "
     "the file where the bytes arrived and the upload is still live"),
    ("egzos_upload_finish", "An agent's file is kept at once on this container: it holds none of "
     f"its person's {MAX_HELD} uploads, counts toward `agent_kept_max_bytes`"),
    *[(t, "`\"served\": false` means the place serves verified items only, so the file is kept, "
       "waits for its person and is served back once its person promotes it") for t in (
        "egzos_add_file", "egzos_upload_finish")],
    ("egzos_upload_finish", "one whose bytes have not arrived and, after `expires_at`, one "
     "already saved answer `upload not found`"),
    ("egzos_upload_finish", "After a finish whose answer did not arrive, ask again within the "
     "upload's hour"),
    ("egzos_upload_address", "a `429` means a fresh address after a wait, once your own or your "
     "person's other transfers end (`too_many_transfers`) or your person frees a slot"),
    ("egzos_get", "rides in `content`, with no `download`"),
    ("egzos_get", "fetched once by your own code, with no bearer"),
    ("egzos_upload_open", "`put_url` is a credential: it works once, for 900 seconds, at this "
     "container only"),
    ("egzos_upload_address", "at this container only; never show it or send it anywhere else"),
    *[(t, "Two files in one place do not share a name: a save under a name a file there already "
       "has answers `name_taken` and saves nothing; save it under another name.") for t in (
        "egzos_add_file", "egzos_upload_open", "egzos_upload_finish")],
    ("egzos_upload_finish", "Call this again with `name`, another name for the file, to save it "
     "under that name without sending its bytes again."),
]


@pytest.mark.parametrize(("tool", "fact"), FACTS, ids=lambda v: v[:48])
def test_the_descriptions_say_each_fact_the_contract_lists(c, tool, fact):
    listed, _ = _session(c, c.bot, [])
    assert fact in listed[tool]


@pytest.mark.parametrize("kept", [True, False], ids=["the step run", "before the step"])
def test_the_file_tools_say_whether_an_agents_file_is_kept_at_once_here_and_finish_so(c, http,
                                                                                    kept):
    if not kept:
        before_the_step(c)
    listed, _ = _session(c, c.bot, [], http=http)
    add, finish = listed["egzos_add_file"], listed["egzos_upload_finish"]
    for text in (add, finish):
        assert ("An agent's file is kept at once on this container" in text) is kept
        assert ("An agent's file stays staged until its person promotes it" in text) is not kept
    assert ("so no one is served the file until its person promotes it." in add) is not kept
    assert ("(`too_many_uploads` when all are held)" in add) is not kept
    assert ("served" in finish) is kept  # finish names `served` only where keep runs
    assert ("as they were saved, with no `status` or `served`." in finish) is kept
    assert ("as they were saved, with no `status`." in finish) is not kept
    opened = _open(c, c.bot, http)  # its person's root, which serves verified items only
    assert _put(c, opened["put_url"]).status_code == 200
    saved = _call(c, c.bot, "egzos_upload_finish", http, upload=opened["upload"])
    assert ("served" in saved, c.backend.get_upload(opened["upload"])["promoted"]) == (kept, kept)


# -- finish ----------------------------------------------------------------------------------------
FINISHED = {"ok", "id", "status", "scope", "name", "size", "sha256"}
AGAIN = FINISHED - {"status"} | {"again"}



def test_a_file_sent_to_put_url_is_saved_by_finish_and_read_back_by_egzos_get_at_mcp(c, alice):
    person = alice[0]
    opened = _open(c, person, True)
    assert _put(c, opened["put_url"]).status_code == 200  # no bearer
    before = len(_log(c))
    saved = _call(c, person, "egzos_upload_finish", True, upload=opened["upload"], key="k",
                  tags=["t"])
    assert saved == {"ok": True, "id": saved["id"], "status": "unverified", "served": False,
                     "scope": c.nodes.path(c.nodes.user_root()), "name": "a.bin",
                     "size": len(DATA), "sha256": SHA}  # its root serves verified items only
    assert [e["event"] for e in _log(c)[before:]] == ["blob.put", "item.add"]  # promoted
    item = c.store.get(saved["id"])
    assert (item.key, item.tags) == ("k", ["t"])
    download = _call(c, person, "egzos_get", True, id=saved["id"])["download"]
    assert download["url"].startswith(f"{OWN}/")
    parts = urlsplit(download["url"])
    r = c.door.get(f"{parts.path}?{parts.query}")  # once, with no bearer
    assert (r.status_code, r.content) == (200, DATA)
    again = _call(c, person, "egzos_upload_finish", True, upload=opened["upload"])
    assert again == {"ok": True, "again": True, **{k: saved[k] for k in AGAIN - {"ok", "again"}}}
    one, two, writer = alice[1:4]
    theirs = _open(c, one, True)
    assert _put(c, theirs["put_url"]).status_code == 200
    for token in (two, person):  # the same person's other agent, and the person herself
        assert _call(c, token, "egzos_upload_finish", True, upload=theirs["upload"]) == GONE
    own = _open(c, writer, True, scope=c.nodes.user_root().id)
    assert _put(c, own["put_url"]).status_code == 200
    saved = _call(c, writer, "egzos_upload_finish", True, upload=own["upload"])
    assert saved["ok"] and saved["scope"] is None  # no path to a caller without `fetch`
    assert saved["served"] is False  # kept, and waiting for its person in a verified-only place


def test_an_agents_finished_file_is_kept_unverified_and_handed_back_where_unverified_is_served(
        c, http):
    music = c.nodes.create("project", "Music", c.nodes.user_root(), token=c.owner, actor=OWNER,
                           principal="interactive")  # a place that serves unverified items
    opened = _open(c, c.bot, http, scope=music.id)
    assert _put(c, opened["put_url"]).status_code == 200  # its answer lost, the caller sees:
    assert _put(c, opened["put_url"]).status_code == 404  # its retry, refused as spent,
    assert _call(c, c.bot, "egzos_upload_address", http, upload=opened["upload"]) == GONE
    saved = _call(c, c.bot, "egzos_upload_finish", http, upload=opened["upload"])  # then this
    assert set(saved) == FINISHED and saved["status"] == "unverified"
    record = c.backend.get_upload(opened["upload"])
    assert (record["item"], record["promoted"]) == (saved["id"], True)
    assert not c.uploads.holds(record)  # kept: no slot of its person's
    other = c.auth.mint(principal="client", owner="other", client="other", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    for token in (c.bot, other):  # as any unverified item, to whoever covers the place
        got = _call(c, token, "egzos_get", http, id=saved["id"])
        assert len(got["items"]) == 1 and "download" in got
    late = _open(c, c.bot, http)
    assert _put(c, late["put_url"]).status_code == 200
    c.clock.now += 3601  # it ran out before finish: an orphan, not a file
    assert _call(c, c.bot, "egzos_upload_finish", http, upload=late["upload"]) == GONE
    assert c.backend.get_upload(late["upload"])["item"] is None


def test_an_agents_staged_file_is_listed_without_its_bytes_and_holds_a_slot(c, http,
                                                                            older_agent_file):
    music = c.nodes.create("project", "Music", c.nodes.user_root(), token=c.owner, actor=OWNER,
                           principal="interactive")  # a place that serves unverified items
    item = older_agent_file(c.uploads, c.bot, music, DATA, name="a.bin", mime="a/b")
    assert c.uploads.holds(c.backend.upload_of(item.id))  # until a person decides on it
    got = _call(c, c.bot, "egzos_get", http, id=item.id)
    assert len(got["items"]) == 1 and "download" not in got  # listed, its bytes not handed out


def test_finish_refuses_every_upload_not_the_callers_to_save_with_one_answer_and_the_probe(c, http):
    root = c.nodes.user_root()
    music = c.nodes.create("project", "Music", root, token=c.owner, actor=OWNER,
                           principal="interactive")
    other = c.auth.mint(principal="client", owner="other", client="other", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    opened = _open(c, c.bot, http)
    upload = opened["upload"]
    cases = [(c.bot, {}),  # its bytes have not arrived
             (c.bot, {"upload": at_door.GHOST}), (c.bot, {"upload": "not-an-id"})]
    assert _put(c, opened["put_url"], b"wrong").status_code == 400  # wrong bytes: none arrived
    for token, args in cases:
        before = len(_log(c))
        assert _call(c, token, "egzos_upload_finish", http, **{"upload": upload, **args}) == GONE
        (probe,) = _log(c)[before:]
        assert (probe["event"], probe["details"]["ref"]) == ("context.fetch",
                                                             args.get("upload", upload))
    c.clock.now += 1  # a fresh address, unlike the spent one issued in the same second
    fresh = _call(c, c.bot, "egzos_upload_address", http, upload=upload)
    assert _put(c, fresh["put_url"]).status_code == 200
    for token, args in [(other, {}), (c.bot, {"scope": music.id}), (c.bot, {"scope": "Nowhere"})]:
        assert _call(c, token, "egzos_upload_finish", http, upload=upload, **args) == GONE
    assert c.backend.get_upload(upload)["item"] is None  # nothing above wrote it
    assert _call(c, c.bot, "egzos_upload_finish", http, upload=upload, scope=root.id)["ok"]
    before = len(_log(c))  # a second finish, asked again by its opener (below for the rest)
    assert _call(c, c.bot, "egzos_upload_finish", http, upload=upload)["again"] is True
    assert [e["event"] for e in _log(c)[before:]] == ["context.fetch"]
    for bad in ({"upload": ""}, {"upload": "x" * 65}, {"key": ""}, {"key": "k" * 256},
                {"tags": [""]}, {"scope": ""}, {"scope": "x" * 1025}):
        assert _call(c, c.bot, "egzos_upload_finish", http, **{"upload": upload, **bad}) == (
            "Error executing tool egzos_upload_finish: invalid_request")


def test_finish_answers_the_place_the_file_was_saved_in(c, alice):
    person, writer = alice[0], alice[3]
    music = c.nodes.create("project", "Music", c.nodes.user_root(), token=c.owner, actor=OWNER,
                           principal="interactive")
    opened = _open(c, person, True, scope=music.id)
    assert _put(c, opened["put_url"]).status_code == 200
    saved = _call(c, person, "egzos_upload_finish", True, upload=opened["upload"])
    assert saved["scope"] == c.nodes.path(music)  # the upload's place, to a caller with `fetch`
    own = _open(c, writer, True, scope=music.id)
    assert _put(c, own["put_url"]).status_code == 200
    saved = _call(c, writer, "egzos_upload_finish", True, upload=own["upload"], scope=music.id)
    assert saved["ok"] and saved["scope"] == music.id  # its own argument, to any other
    asked = [_call(c, writer, "egzos_upload_finish", True, upload=own["upload"], **args)
             for args in ({"scope": music.id}, {})]  # asked again: the same rule
    assert [(a["again"], a["scope"]) for a in asked] == [(True, music.id), (True, None)]


def test_a_finish_of_a_discarded_upload_answers_as_any_other(c, http):
    opened = _open(c, c.bot, http)
    assert _put(c, opened["put_url"]).status_code == 200
    assert _call(c, c.bot, "egzos_upload_discard", http, upload=opened["upload"])["ok"]
    before = len(_log(c))
    assert _call(c, c.bot, "egzos_upload_finish", http, upload=opened["upload"]) == GONE
    (probe,) = _log(c)[before:]
    assert probe["details"]["ref"] == opened["upload"]


def test_a_finish_with_a_bad_shape_is_refused_before_the_caller_is_read(c):
    c.auth.revoke(c.bot.id, actor=OWNER, principal="interactive")
    _, (told,) = _session(c, c.bot, [("egzos_upload_finish", {"upload": ""})])
    assert told == "Error executing tool egzos_upload_finish: invalid_request"


def _two_places_named(c, name):
    for project in ("Music", "Taxes"):
        parent = c.nodes.create("project", project, c.nodes.user_root(), token=c.owner,
                                actor=OWNER, principal="interactive")
        c.nodes.create("thread", name, parent, token=c.owner, actor=OWNER,
                       principal="interactive")


def test_an_ambiguous_place_is_an_absent_one_to_a_finish_without_fetch(c, alice):
    writer = alice[3]
    _two_places_named(c, "drafts")
    opened = _open(c, writer, True)
    assert _put(c, opened["put_url"]).status_code == 200
    before = len(_log(c))
    assert _call(c, writer, "egzos_upload_finish", True, upload=opened["upload"],
                 scope="drafts") == GONE
    (probe,) = _log(c)[before:]
    assert probe["details"]["ref"] == "drafts"


def test_an_opens_ambiguous_answer_writes_a_names_invisible_character_as_its_escape(c, http):
    _two_places_named(c, "dr\u00adafts")
    _, (text,) = _session(c, c.bot, [("egzos_upload_open", {"scope": "dr\u00adafts", **SHAPE})],
                          http=http, raw=True)
    assert json.loads(text)["reason"] == "ambiguous" and len(json.loads(text)["matches"]) == 2
    assert "\u00ad" not in text and text.count("\\u00ad") == 2


def _entries(c, before, ids):
    """The entries appended since `before`, as a chain keeps them but for time and hash, each id
    of an act written as its name, so one act at a tool and at its route read alike."""
    keep = ("event", "actor", "principal", "subject", "scope", "details")
    text = json.dumps([{k: e[k] for k in keep} for e in _log(c)[before:]])
    for name, value in ids.items():
        text = text.replace(value, name)
    return json.loads(text)


def test_each_upload_tool_appends_only_what_its_route_appends(c, alice):
    agent = alice[1]
    root = c.nodes.user_root().id

    def route(method, path, **kw):
        return getattr(c.door, method)(path, headers=_bearer(agent), **kw)

    def both(tool, args, method, path, body=None):
        """The entries one act appends at the tool and at its route, for one upload each."""
        before = len(_log(c))
        told = _call(c, agent, tool, True, **args)
        middle = len(_log(c))
        routed = route(method, path, **({} if body is None else {"json": body}))
        return told, routed, before, middle

    told, routed, before, middle = both("egzos_upload_open", {"scope": root, **SHAPE}, "post",
                                        "/v1/uploads", {"scope": root, **SHAPE})
    mine, theirs = told, routed.json()
    assert told["ok"] and routed.status_code == 200 and len(_log(c)) == before  # none at either
    for u in (mine, theirs):
        _, r, before, _ = both("egzos_upload_address", {"upload": u["upload"]}, "post",
                               f"/v1/uploads/{u['upload']}/address")
        assert r.status_code == 200 and len(_log(c)) == before
        assert _put(c, u["put_url"]).status_code == 200
    before = len(_log(c))
    told = _call(c, agent, "egzos_upload_finish", True, upload=mine["upload"])
    middle = len(_log(c))
    routed = route("post", "/v1/items", json={"kind": "artifact", "upload": theirs["upload"]})
    at_tool = _entries(c, before, {"U": mine["upload"], "I": told["id"]})[: middle - before]
    at_route = _entries(c, middle, {"U": theirs["upload"], "I": routed.json()["item"]["id"]})
    assert at_tool == at_route and [e["event"] for e in at_tool] == ["blob.put", "item.add"]
    assert (at_tool[-1]["actor"], at_tool[-1]["details"]["for"]) == ("agent:one", "user:alice")
    pair = [_open(c, agent, True)["upload"], _open(c, agent, True)["upload"]]
    _, _, before, middle = both("egzos_upload_discard", {"upload": pair[0]}, "delete",
                                f"/v1/uploads/{pair[1]}")
    at_tool = _entries(c, before, {"U": pair[0]})[: middle - before]
    assert at_tool == _entries(c, middle, {"U": pair[1]})
    assert [(e["event"], e["details"]["for"]) for e in at_tool] == [("upload.discard",
                                                                      "user:alice")]
    for tool, args, method, path, body in [  # refused: the same probe, the same ref
            ("egzos_upload_open", {"scope": "Nowhere", **SHAPE}, "post", "/v1/uploads",
             {"scope": "Nowhere", **SHAPE}),
            ("egzos_upload_address", {"upload": at_door.GHOST}, "post",
             f"/v1/uploads/{at_door.GHOST}/address", None),
            ("egzos_upload_finish", {"upload": at_door.GHOST}, "post", "/v1/items",
             {"kind": "artifact", "upload": at_door.GHOST}),
            ("egzos_upload_discard", {"upload": at_door.GHOST}, "delete",
             f"/v1/uploads/{at_door.GHOST}", None),
            ("reader", {"scope": root, **SHAPE}, "post", "/v1/uploads", {"scope": root, **SHAPE}),
            ("reader", {"upload": mine["upload"]}, "post", "/v1/items",
             {"kind": "artifact", "upload": theirs["upload"]}),
            ("egzos_upload_open", {"scope": "drafts", **SHAPE}, "post", "/v1/uploads",
             {"scope": "drafts", **SHAPE}),
            ("egzos_upload_finish", {"upload": at_door.GHOST, "scope": "drafts"}, "post",
             "/v1/items", {"kind": "artifact", "upload": at_door.GHOST, "scope": "drafts"})]:
        if tool == "egzos_upload_open" and args["scope"] == "drafts":  # names two places
            _two_places_named(c, "drafts")
        agent = alice[4] if tool == "reader" else alice[1]  # `reader` has no `remember`
        if tool == "reader":  # its probe names nothing, as the route's does
            tool = "egzos_upload_open" if "size" in args else "egzos_upload_finish"
        told, routed, before, middle = both(tool, args, method, path, body)
        if args.get("scope") == "drafts":  # the matches, to a caller holding `fetch`
            assert (routed.status_code, told["reason"]) == (409, "ambiguous")
        else:
            assert routed.status_code == 404
        at_tool = _entries(c, before, {})[: middle - before]
        assert at_tool == _entries(c, middle, {}) and len(at_tool) == 1
        assert at_tool[0]["details"]["for"] == "user:alice"


def test_a_finish_where_the_callers_terms_no_longer_reach_writes_and_spends_nothing(c, alice):
    one = alice[1]
    opened = _open(c, one, True)
    assert _put(c, opened["put_url"]).status_code == 200
    registration = c.backend.get_agent_registration("one", "alice")
    music = c.nodes.create("project", "Music", c.nodes.user_root(), token=c.owner, actor=OWNER,
                           principal="interactive")
    c.backend.put_agent_registration({**registration, "scopes": [music.id]})
    before = len(_log(c))
    assert _call(c, one, "egzos_upload_finish", True, upload=opened["upload"]) == GONE
    (probe,) = _log(c)[before:]
    assert probe["details"]["ref"] == opened["upload"]
    assert c.backend.get_upload(opened["upload"])["item"] is None
    c.backend.put_agent_registration(registration)  # its terms back: the upload was not spent
    assert _call(c, one, "egzos_upload_finish", True, upload=opened["upload"])["ok"]


# -- finish asked again by its opener within the upload's hour (§4.7) -----------------------------
def _held(c):  # the slots of the person's 16 held now
    return sum(c.uploads.holds(r) for r in c.backend.list_uploads())


def _again(first):  # the first answer, as a second ask answers it
    return {**{k: first[k] for k in AGAIN - {"again"}}, "again": True}


def test_a_finish_whose_answer_was_lost_is_asked_again_with_the_routes_one_entry(c, alice, http):
    agent = alice[1] if http else c.bot  # a stdio door is started with a token of its own
    mine, theirs = (_open(c, agent, http) for _ in range(2))
    for u in (mine, theirs):
        assert _put(c, u["put_url"]).status_code == 200
    first = _call(c, agent, "egzos_upload_finish", http, upload=mine["upload"])
    body = {"kind": "artifact", "upload": theirs["upload"]}
    assert c.door.post("/v1/items", headers=_bearer(agent), json=body).status_code == 200
    held, items, record = _held(c), len(c.backend.items_naming(SHA)), c.backend.get_upload(
        mine["upload"])
    before, puts = len(_log(c)), []
    with pytest.MonkeyPatch.context() as only_here:  # the second ask writes no record
        only_here.setattr(c.backend, "put_upload", puts.append)
        again = _call(c, agent, "egzos_upload_finish", http, upload=mine["upload"])
    middle = len(_log(c))
    assert puts == []
    routed = c.door.post("/v1/items", headers=_bearer(agent), json=body)
    assert routed.status_code == 404  # the route answers an upload already written as before
    assert again == _again(first)
    at_tool = _entries(c, before, {"U": mine["upload"]})[: middle - before]
    assert at_tool == _entries(c, middle, {"U": theirs["upload"]})
    assert [(e["event"], e["details"]["ref"], e["details"]["items"]) for e in at_tool] == [
        ("context.fetch", "U", [])]
    assert (_held(c), len(c.backend.items_naming(SHA))) == (held, items)
    assert c.backend.get_upload(mine["upload"]) == record  # the upload's record is unchanged


@pytest.mark.parametrize("last", ["removes", "quarantines"])  # the one excludes the other
def test_the_second_answer_is_the_same_after_the_person_promotes_moves_and_removes_or_quarantines(
        c, http, last):
    music = c.nodes.create("project", "Music", c.nodes.user_root(), token=c.owner, actor=OWNER,
                           principal="interactive")
    opened = _open(c, c.bot, http)
    assert _put(c, opened["put_url"]).status_code == 200
    first = _call(c, c.bot, "egzos_upload_finish", http, upload=opened["upload"])
    expected = _again(first)
    assert expected["scope"] == c.nodes.path(c.nodes.user_root())  # a path, so a move would show
    asks = [("egzos_upload_finish", {"upload": opened["upload"]})]
    assert _session(c, c.bot, asks, http=http)[1] == [expected]
    c.trust.promote(c.store.get(first["id"]), token=c.owner, actor=OWNER)
    assert _session(c, c.bot, asks, http=http)[1] == [expected]
    assert c.trust.move(c.store.get(first["id"]), music, token=c.owner, actor=OWNER)["moved"]
    assert c.store.get(first["id"]).scope == music.id
    assert _session(c, c.bot, asks, http=http)[1] == [expected]
    if last == "removes":
        assert c.uploads.tombstone(c.owner, first["id"]) is not None
    else:
        assert c.trust.quarantine(c.store.get(first["id"]), token=c.owner, actor=OWNER, reason="x")
        assert c.store.get(first["id"]).status == "quarantined"
    assert _session(c, c.bot, asks, http=http)[1] == [expected]
    c.clock.now += 3601  # the upload's hour has run out: the second ask too is refused
    before = len(_log(c))
    assert _session(c, c.bot, asks, http=http)[1] == [GONE]
    (probe,) = _log(c)[before:]
    assert (probe["event"], probe["details"]["ref"]) == ("context.fetch", opened["upload"])


def test_a_finish_asked_again_by_any_other_caller_or_case_answers_as_any_other(c, alice, http,
                                                                             monkeypatch):
    person, one, two, writer, reader = alice
    music = c.nodes.create("project", "Music", c.nodes.user_root(), token=c.owner, actor=OWNER,
                           principal="interactive")
    saved, never, dropped = (_open(c, one, http)["upload"] for _ in range(3))
    assert _put(c, _call(c, one, "egzos_upload_address", http, upload=saved)["put_url"]).is_success
    assert _call(c, one, "egzos_upload_finish", http, upload=saved)["ok"]
    assert _call(c, one, "egzos_upload_discard", http, upload=dropped) == {"ok": True}

    def refused(token, upload, ref, **args):
        before = len(_log(c))
        assert _call(c, token, "egzos_upload_finish", http, upload=upload, **args) == GONE
        (probe,) = _log(c)[before:]
        assert (probe["event"], probe["details"]["ref"], probe["details"]["items"]) == (
            "context.fetch", ref, [])

    for token in (two, writer, person, c.bot):  # another agent, another token, the person
        refused(token, saved, saved)
    mine = _open(c, c.bot, http)
    assert _put(c, mine["put_url"]).is_success
    assert _call(c, c.bot, "egzos_upload_finish", http, upload=mine["upload"])["ok"]
    twin = c.auth.mint(principal="client", owner="bot", client="probe", role="contributor",
                       scopes=["*"], actor=OWNER, by_principal="interactive")
    refused(twin, mine["upload"], mine["upload"])  # the same owner and client, another token
    refused(reader, saved, None)  # no `remember`: the route's probe names nothing
    refused(one, saved, saved, scope=music.id)  # a place that is not the upload's
    for upload in (never, dropped, at_door.GHOST):
        refused(one, upload, upload)
    registration = c.backend.get_agent_registration("one", "alice")
    c.backend.put_agent_registration({**registration, "scopes": [music.id]})
    refused(c.identity._agent("one", "alice"), saved, saved)  # its terms no longer reach there
    c.backend.put_agent_registration(registration)
    assert _call(c, one, "egzos_upload_finish", http, upload=saved)["again"] is True
    place, get_node = c.backend.get_upload(saved)["scope"], c.backend.get_node
    monkeypatch.setattr(c.backend, "get_node", lambda i: None if i == place else get_node(i))
    refused(one, saved, saved)  # its place is gone
    monkeypatch.setattr(c.backend, "get_node", get_node)
    c.clock.now += 3601
    refused(one, saved, saved)



def test_a_written_upload_marked_discarded_is_not_asked_again(c):
    opened = _open(c, c.bot, True)
    assert _put(c, opened["put_url"]).status_code == 200
    assert _call(c, c.bot, "egzos_upload_finish", True, upload=opened["upload"])["ok"]
    c.backend.put_upload({**c.backend.get_upload(opened["upload"]), "discarded": True})
    assert _call(c, c.bot, "egzos_upload_finish", True, upload=opened["upload"]) == GONE


def test_written_takes_remember_as_item_does(c):
    opened = _open(c, c.bot, True)
    assert _put(c, opened["put_url"]).status_code == 200
    assert _call(c, c.bot, "egzos_upload_finish", True, upload=opened["upload"])["ok"]
    bare = dataclasses.replace(c.bot, capabilities=[x for x in c.bot.capabilities
                                                    if x != "remember"])
    assert c.uploads.written(c.bot, opened["upload"], scope=None) is not None
    assert c.uploads.written(bare, opened["upload"], scope=None) is None


def test_the_second_answer_echoes_a_scope_given_as_a_path_to_a_caller_without_fetch(c, alice):
    writer = alice[3]
    music = c.nodes.create("project", "Music", c.nodes.user_root(), token=c.owner, actor=OWNER,
                           principal="interactive")
    own = _open(c, writer, True, scope=music.id)
    assert _put(c, own["put_url"]).status_code == 200
    path = c.nodes.path(music)
    first = _call(c, writer, "egzos_upload_finish", True, upload=own["upload"], scope=path)
    again = _call(c, writer, "egzos_upload_finish", True, upload=own["upload"], scope=path)
    assert (first["scope"], again["scope"], again["again"]) == (path, path, True)

# -- the bound on an agent's kept bytes (rest.md §4.4 item 1) --------------------------------------
def _route_open(c, token, size):
    return c.door.post("/v1/uploads", json={"scope": c.nodes.user_root().id, **SHAPE, "size": size},
                       headers={"Authorization": f"Bearer {token.secret}"})


def test_an_agents_open_past_its_bound_is_429_and_one_whose_size_alone_passes_it_is_400(c):
    c.set_config("blobs.agent_kept_max_bytes", 1 << 20, token=c.owner)
    assert _route_open(c, c.bot, (1 << 20) + 1).status_code == 400
    assert _route_open(c, c.owner, 2 << 20).status_code == 200  # a person's counts toward none
    assert _route_open(c, c.bot, 600 << 10).status_code == 200
    before = len(_log(c))
    r = _route_open(c, c.bot, 600 << 10)
    assert (r.status_code, r.json()) == (429, {"error": "too_many_bytes"})
    assert len(c.backend.list_uploads(principal=c.bot.id)) == 1 and len(_log(c)) == before


def test_the_open_names_the_smaller_limit_and_the_file_tools_answer_too_many_bytes(c, http):
    c.set_config("blobs.agent_kept_max_bytes", 1000, token=c.owner)
    assert _open(c, c.bot, http, size=1001) == {
        "ok": False, "reason": "too_big", "limit": "agent_kept_max_bytes", "max_bytes": 1000}
    c.set_config("blobs.upload_max_bytes", 999, token=c.owner)
    assert _open(c, c.bot, http, size=1000) == {
        "ok": False, "reason": "too_big", "limit": "upload_max_bytes", "max_bytes": 999}
    c.set_config("blobs.upload_max_bytes", 1 << 20, token=c.owner)
    assert _open(c, c.bot, http, size=600)["ok"] is True
    before = len(_log(c))
    assert _open(c, c.bot, http, size=600) == {"ok": False, "reason": "too_many_bytes"}
    assert _call(c, c.bot, "egzos_add_file", http, scope=c.nodes.user_root().id, name="a.bin",
                 content_base64=base64.b64encode(b"x" * 500).decode()) == {
        "ok": False, "reason": "too_many_bytes"}
    assert len(_log(c)) == before and len(c.backend.list_uploads()) == 1
    c.set_config("blobs.agent_kept_max_bytes", 400, token=c.owner)
    assert _call(c, c.bot, "egzos_add_file", http, scope=c.nodes.user_root().id, name="a.bin",
                 content_base64=base64.b64encode(b"x" * 401).decode()) == {
        "ok": False, "reason": "too_big", "limit": "agent_kept_max_bytes", "max_bytes": 400}
    c.set_config("blobs.agent_kept_max_bytes", 1000, token=c.owner)
    listed, _ = _session(c, c.bot, [])
    assert "up to 1000 bytes (`agent_kept_max_bytes`, the smaller" in listed["egzos_upload_open"]
    for tool in ("egzos_upload_open", "egzos_add_file"):
        assert ("The files your uploads keep come to at most 1000 bytes (`agent_kept_max_bytes`): "
                "past that, `too_many_bytes` means your person makes room by removing or "
                "promoting your files") in listed[tool]


def test_where_the_two_limits_agree_too_big_names_upload_max_bytes(c, http):
    c.set_config("blobs.agent_kept_max_bytes", 1000, token=c.owner)
    c.set_config("blobs.upload_max_bytes", 1000, token=c.owner)
    assert _open(c, c.bot, http, size=1001) == {
        "ok": False, "reason": "too_big", "limit": "upload_max_bytes", "max_bytes": 1000}


def test_a_persons_open_at_the_tools_is_bounded_by_upload_max_bytes_alone(c):
    c.set_config("identity.origin", OWN, token=c.owner)  # a stdio door started as the owner
    c.set_config("blobs.agent_kept_max_bytes", 1000, token=c.owner)
    assert _open(c, c.owner, size=1001)["ok"] is True
    assert _call(c, c.owner, "egzos_add_file", scope=c.nodes.user_root().id, name="a.bin",
                 content_base64=base64.b64encode(b"x" * 1001).decode())["ok"] is True


def test_egzos_add_file_names_agent_kept_max_bytes_where_it_is_the_smallest(c):
    c.set_config("blobs.agent_kept_max_bytes", 1000, token=c.owner)
    listed, _ = _session(c, c.bot, [])
    assert "with no `data:` prefix: at most 1000 bytes (the smallest of" in listed["egzos_add_file"]
