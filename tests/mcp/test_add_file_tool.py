# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.7 `egzos_add_file`: §4.4's open, bytes and item as one step, under the routes'
checks and refusals, its shapes and its own limit decided before any lookup. An agent's file is
kept at once (item 3's keep) and holds none of its person's 16."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json

import pytest
from mcp import Client

from egzos.container import OWNER, Container
from egzos.mcp.server import NOT_LIVE, build
from egzos.store.items import StoreError
from egzos.store.uploads import FILE_CALL_MAX_BYTES, MAX_HELD

KW = {"actor": OWNER, "principal": "interactive"}
DATA = b"\x89PNG small"
B64 = base64.b64encode(DATA).decode()
INVALID = "Error executing tool egzos_add_file: invalid_request"
ABSENT = {"ok": False, "reason": "scope not found"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    box.music = box.nodes.create("project", "Music", box.nodes.user_root(), token=box.owner, **KW)
    box.taxes = box.nodes.create("project", "Taxes", box.nodes.user_root(), token=box.owner, **KW)
    box.identity.grant_user("alice", name="alice", role="admin", scopes=["*"], **KW)
    for client_id, caps, scopes in (("one", ["fetch", "remember"], [box.music.id]),
                                    ("scribe", ["remember"], ["*"]), ("reader", ["fetch"], ["*"])):
        box.backend.put_agent_registration({
            "client_id": client_id, "sub": "alice", "name": client_id, "capabilities": caps,
            "scopes": scopes, "created_at": "2026-11-28T00:00:00Z", "revoked": False})
    box.agent = lambda client_id="one": box.identity._agent(client_id, "alice")
    return box


def _call(c, token, **arguments):
    async def go():
        async with Client(build(c, lambda: token)) as client:
            return await client.call_tool("egzos_add_file", arguments)

    r = asyncio.run(go())
    return r.content[0].text if r.is_error else json.loads(r.content[0].text)


def _seq(c):
    return c.ledger.tail(1)[-1]["seq"]


def _since(c, seq):  # the entries appended after `seq`
    return [e for e in c.backend.audit_iter() if e["seq"] > seq]


@pytest.mark.parametrize("who", ["the owner", "an agent"])
def test_one_call_saves_the_file_unverified_with_the_routes_entries(c, who):
    token = c.owner if who == "the owner" else c.agent()
    seq = _seq(c)
    given = {"mime": "image/png", "key": "cover"} if who == "the owner" else {}
    answer = _call(c, token, scope="Music", name="cover.png", content_base64=B64, tags=["art"],
                   **given)
    sha = hashlib.sha256(DATA).hexdigest()
    assert answer == {"ok": True, "id": answer["id"], "status": "unverified",
                      "scope": "user:self/project:Music", "name": "cover.png",
                      "size": len(DATA), "sha256": sha}
    item = c.store.get(answer["id"])
    assert (item.content["mime"], item.key, item.tags) == (
        given.get("mime", "application/octet-stream"), given.get("key"), ["art"])
    entries = _since(c, seq)
    assert [e["event"] for e in entries] == ["upload.put", "blob.put", "item.add"]
    assert {e["actor"] for e in entries} == {token.owner}
    (record,) = c.backend.list_uploads()
    assert record["item"] == item.id and record["promoted"] is True
    assert c.blobs.get(sha) == DATA and not c.uploads.holds(record)  # kept, holding no slot


#: No padding, a line break, a space, a prefix, URL-safe, pad bits set, extra padding, a non-ASCII.
MALFORMED = ["iVBORw", "iVBORw==\n", " iVBORw==", "data:image/png;base64,iVBORw==", "iV-_",
             "QR==", "QQ===", "iVBORw=é"]


@pytest.mark.parametrize("arguments", [{"content_base64": b} for b in MALFORMED] + [
    {"name": ""}, {"name": "a‮b"}, {"name": "x" * 256}, {"mime": "text/plain; charset=x"},
    {"mime": "text"}, {"sha256": "A" * 64}, {"sha256": hashlib.sha256(b"other").hexdigest()},
    {"key": ""}, {"key": "k" * 256}, {"tags": [""]}, {"scope": ""}, {"scope": "x" * 1025}],
    ids=repr)
def test_a_malformed_call_is_one_invalid_request_before_any_lookup(c, arguments):
    seq = _seq(c)
    for scope in ("Music", "Nowhere"):
        for token in (c.owner, c.agent(), None):
            call = {"scope": scope, "name": "f", "content_base64": B64, **arguments}
            assert _call(c, token, **call) == INVALID
    assert _since(c, seq) == [] and c.backend.list_uploads() == []


def test_a_file_past_the_limit_in_force_is_too_big_before_it_is_decoded(c):
    seq = _seq(c)
    big = {"ok": False, "reason": "too_big", "limit": "file_call_max_bytes",
           "max_bytes": FILE_CALL_MAX_BYTES}
    assert len(base64.b64encode(bytes(FILE_CALL_MAX_BYTES))) == 174764
    for text in ("A" * 174765, "A" * 174764):  # the second decodes to 131,073 bytes
        assert _call(c, c.agent(), scope="Nowhere", name="f", content_base64=text) == big
    c.set_config("blobs.upload_max_bytes", len(DATA) - 1, token=c.owner)
    seq = _seq(c)
    assert _call(c, c.agent(), scope="Music", name="f", content_base64=B64) == {
        "ok": False, "reason": "too_big", "limit": "upload_max_bytes", "max_bytes": len(DATA) - 1}
    assert _call(c, None, scope="Music", name="f", content_base64=B64) == json.loads(NOT_LIVE)
    assert _since(c, seq) == [] and c.backend.list_uploads() == []  # a caller not live: one answer
    c.set_config("blobs.upload_max_bytes", len(DATA), token=c.owner)
    assert _call(c, c.agent(), scope="Music", name="f", content_base64=B64)["ok"]


def test_an_uncovered_absent_remember_less_or_ambiguous_place_is_refused_with_its_probe(
        c, monkeypatch):
    seq = _seq(c)
    for token, scope in ((c.agent(), "Taxes"), (c.agent(), c.taxes.id), (c.agent(), "Nowhere"),
                         (c.agent("reader"), "Music")):
        assert _call(c, token, scope=scope, name="f", content_base64=B64) == ABSENT
    for scope in ("Music", "Taxes"):
        c.nodes.create("thread", "drafts", getattr(c, scope.lower()), token=c.owner, **KW)
    for token in (c.agent("scribe"), c.agent("reader")):  # no `fetch`, or no `remember`
        assert _call(c, token, scope="drafts", name="f", content_base64=B64) == ABSENT
    assert _call(c, c.owner, scope="drafts", name="f", content_base64=B64)["matches"] == [
        "user:self/project:Music/thread:drafts", "user:self/project:Taxes/thread:drafts"]
    probes = [e for e in _since(c, seq) if e["event"] != "node.create"]
    assert [(e["event"], e["details"]["items"]) for e in probes] == [("context.fetch", [])] * 7
    assert c.backend.list_uploads() == [] and c.backend.query([c.taxes.id]) == []
    answer = _call(c, c.agent(), scope="drafts", name="f", content_base64=B64)  # among its own
    assert answer["scope"] == "user:self/project:Music/thread:drafts"
    monkeypatch.setattr(c.uploads, "add_file", lambda *_, **__: (_ for _ in ()).throw(
        StoreError("scope not found")))  # a place gone by the write: the write's refusal
    seq = _seq(c)
    assert _call(c, c.owner, scope="Music", name="f", content_base64=B64) == ABSENT
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]


def test_a_file_saved_where_only_verified_items_are_served_answers_served_false(c):
    answer = _call(c, c.agent("scribe"), scope=c.nodes.user_root().id, name="f",
                   content_base64=B64)
    assert answer["served"] is False and answer["status"] == "unverified"
    assert answer["scope"] == c.nodes.user_root().id  # it may not read, so its own argument
    assert "served" not in _call(c, c.agent(), scope="Music", name="f", content_base64=B64)


def test_an_agents_kept_files_hold_no_slot_of_its_persons_sixteen(c):
    for i in range(MAX_HELD):
        assert _call(c, c.agent(), scope="Music", name=f"f{i}",
                     content_base64=base64.b64encode(b"%d" % i).decode())["ok"]
    assert _call(c, c.agent("scribe"), scope="Music", name="f", content_base64=B64)["ok"]


def test_an_agents_staged_files_refuse_its_persons_next_file(c, older_agent_file):
    for i in range(MAX_HELD):
        older_agent_file(c.uploads, c.agent(), c.music, b"%d" % i)
    seq = _seq(c)
    assert _call(c, c.agent("scribe"), scope="Music", name="f", content_base64=B64) == {
        "ok": False, "reason": "too_many_uploads"}
    assert _since(c, seq) == [] and len(c.backend.list_uploads()) == MAX_HELD


def test_a_name_a_file_there_has_answers_name_taken_and_writes_nothing(c):
    """rest.md §4.4's taken name as a tool answers it (§4.7), with the probe its route appends."""
    mine = _call(c, c.agent(), scope="Music", name="cover.png", content_base64=B64)
    theirs = _call(c, c.owner, scope="Music", name="liner.png", content_base64=B64)
    seq = _seq(c)
    # rest.md §4.4: held, so a tool replaces nothing, its caller's own file included.
    assert _call(c, c.agent(), scope="Music", name=" Cover.PNG", content_base64=B64) == {
        "ok": False, "reason": "name_taken", "replace": None}
    assert _call(c, c.agent(), scope="Music", name="liner.png", content_base64=B64) == {
        "ok": False, "reason": "name_taken", "replace": None}  # a person's is never its own
    # A tool is held to that rule whoever calls it: a person's token removes no agent's file.
    assert _call(c, c.owner, scope="Music", name="cover.png", content_base64=B64) == {
        "ok": False, "reason": "name_taken", "replace": None}
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [
        ("context.fetch", [])] * 3
    assert c.store.get(mine["id"]) is not None and c.store.get(theirs["id"]) is not None
    assert len(c.backend.query([c.music.id], kinds=["artifact"])) == 2
