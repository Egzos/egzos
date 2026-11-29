# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4, "A refusal appends a read": the probe's `ref` is the name the call gave only where it
is text of 1 to 1024 characters with no tab, no newline and no character the door escapes; any
other name is written as one fixed word, and the answer is what it was. At every route and tool
that probes a name from its path, its query or a scope or upload field; the registration routes
read their names as provider ids before any probe, so only that shape reaches theirs."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from urllib.parse import quote

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from egzos._term import REF_MAX, UNKEPT, traced
from egzos.api.app import create_app
from egzos.container import OWNER, Container
from egzos.mcp.server import build

GHOST = "01ARZ3NDEKTSV4RRFFQ69G5FAV"  # an id in the door's shape that no record holds
ODD = {
    "long": "A" * 250_000,
    "just-over": "a" * (REF_MAX + 1),
    "escape": "project:a\x1b]52;c;x\x07",
    "newline": "project:a\nb",
    "tab": "project:a\tb",
    "zero-width": "project:a​b",
    "bidi": "project:a‮b",
    "c1": "project:a\x85b",
}
#: The largest a probe's entry can be: its fields, and a kept name at its widest in JSON.
ENTRY_MAX = 2048 + REF_MAX * 12


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    box.bot = box.auth.mint(principal="client", owner="bot", client="probe", role="contributor",
                            scopes=["*"], actor=OWNER, by_principal="interactive")
    return box


def _probes(c, since):
    return [e for e in c.ledger.tail(1000) if e["seq"] > since and e["event"] == "context.fetch"]


def _head(c):
    return c.ledger.tail(1)[-1]["seq"]


def test_a_name_in_the_doors_shape_is_kept_and_any_other_is_the_word():
    assert traced(None) is None
    for kept in (GHOST, "project:Music/thread:drafts", "inbox", "x" * REF_MAX, "café",
                 "a‌b", "☕️"):  # the joiners and selectors the door keeps raw
        assert traced(kept) == kept
    for odd in [*ODD.values(), "project:a\ud800b", "", 7, 7.5, True, ["x"], {"x": 1}, b"x"]:
        assert traced(odd) == UNKEPT


# -- the REST door: every route that names what it looks up ----------------------------------------
URL_NAME = 60_000  # within the longest URL the test client sends; a body carries 250,000
B64 = base64.b64encode(b"hi").decode()
ROUTES = [
    ("GET", "/v1/fetch?scope={}", None),
    ("GET", "/v1/scopes?under={}", None),
    ("GET", "/v1/items/{}", None),
    ("POST", "/v1/items", {"body": "x", "scope": "{}"}),
    ("POST", "/v1/items", {"kind": "artifact", "upload": "{}"}),
    ("POST", "/v1/uploads", {"scope": "{}", "name": "a.bin", "mime": "a/b", "size": 2,
                             "sha256": hashlib.sha256(b"hi").hexdigest()}),
    ("POST", "/v1/uploads/{}/address", None),
    ("PUT", "/v1/uploads/{}", None),
    ("DELETE", "/v1/uploads/{}", None),
    ("POST", "/v1/scopes", {"type": "project", "name": "n", "parent": "{}"}),
    ("POST", "/v1/items/{}/move", {"to": GHOST}),
    ("POST", "/v1/items/{}/copy", {"to": GHOST}),
    ("POST", "/v1/items/{}/promote", None),
    ("DELETE", "/v1/items/{}", None),
    ("POST", "/v1/pending/{}/approve", None),
    ("POST", "/v1/pending/{}/deny", None),
    ("DELETE", "/v1/grants/{}", None),
    ("DELETE", "/v1/agents/{}", None),
    ("GET", "/v1/agents/{}/log", None),
    ("DELETE", "/v1/terminals/{}", None),
    ("GET", "/v1/terminals/{}/log", None),
    ("DELETE", "/v1/credentials/{}", None),
]


def _ask(c, door, token, route, name):
    method, path, body = route
    if "{}" in path and len(name) > URL_NAME:
        name = name[:URL_NAME]  # the client refuses a longer URL before it is sent
    path = path.replace("{}", quote(name, safe=":"))
    payload = json.loads(json.dumps(body).replace('"{}"', json.dumps(name))) if body else None
    since = _head(c)
    r = door.request(method, path, json=payload,
                     headers={"Authorization": f"Bearer {token.secret}"})
    return (r.status_code, r.content), [e["details"].get("ref") for e in _probes(c, since)]


@pytest.mark.parametrize("who", ["owner", "bot"])
@pytest.mark.parametrize("route", ROUTES, ids=[f"{m} {p}" for m, p, _ in ROUTES])
def test_each_route_keeps_a_shaped_name_and_writes_the_word_for_any_other(c, route, who):
    door, token = TestClient(create_app(c)), getattr(c, who)
    answer, refs = _ask(c, door, token, route, GHOST)
    assert answer[0] == 404 and GHOST in refs  # the route refuses the ghost and names it
    for odd in ODD.values():
        odd_answer, odd_refs = _ask(c, door, token, route, odd)
        assert odd not in odd_refs
        if odd_answer == answer:  # a name the route's shape check takes: the same answer
            assert odd_refs == [UNKEPT if r == GHOST else r for r in refs]
        else:  # refused on its shape, before any lookup, as for any name of that shape
            assert odd_answer[0] == 400 and odd_refs == []
    sizes = [len(json.dumps(e, ensure_ascii=False).encode()) for e in _probes(c, 0)]
    assert max(sizes) < ENTRY_MAX


def test_a_wide_kept_name_bounds_the_entry(c):
    widest = "\U0001f600" * REF_MAX  # the most bytes a kept name can take
    door = TestClient(create_app(c))
    since = _head(c)
    r = door.get("/v1/fetch", params={"scope": widest},
                 headers={"Authorization": f"Bearer {c.bot.secret}"})
    assert r.content == b'{"error":"not_found"}'
    [entry] = _probes(c, since)
    assert entry["details"]["ref"] == widest
    assert len(json.dumps(entry).encode()) < ENTRY_MAX


def test_a_long_scope_is_refused_as_an_absent_one_and_written_as_the_word(c):
    door = TestClient(create_app(c))
    for name in ("a" * (REF_MAX + 1), "A" * URL_NAME):
        since = _head(c)
        r = door.get("/v1/fetch", params={"scope": name},
                     headers={"Authorization": f"Bearer {c.bot.secret}"})
        assert (r.status_code, r.content) == (404, b'{"error":"not_found"}')
        assert [e["details"]["ref"] for e in _probes(c, since)] == [UNKEPT]


def test_a_write_takes_a_scope_up_to_the_kept_length_and_no_longer(c):
    door = TestClient(create_app(c))
    for name, status, refs in (("a" * REF_MAX, 404, ["a" * REF_MAX]),
                               ("a" * (REF_MAX + 1), 400, [])):
        since = _head(c)
        r = door.post("/v1/items", json={"body": "x", "scope": name},
                      headers={"Authorization": f"Bearer {c.bot.secret}"})
        assert r.status_code == status
        assert [e["details"]["ref"] for e in _probes(c, since)] == refs


def test_an_address_refusal_writes_an_upload_id_outside_the_shape_as_the_word(c):
    from types import SimpleNamespace

    from egzos.api import addresses
    since = _head(c)
    addresses.refused(c, SimpleNamespace(count_token=lambda *a, **k: None), c.bot.id,
                      "A" * 250_000, 5)
    assert [e["details"]["ref"] for e in _probes(c, since)] == [UNKEPT]


# -- the agent door: every tool that probes a name ------------------------------------------------
SHAPE = {"name": "a.bin", "mime": "a/b", "size": 2, "sha256": hashlib.sha256(b"hi").hexdigest()}
TOOLS = [
    ("egzos_fetch", "scope", {}),
    ("egzos_remember", "scope", {"text": "x"}),
    ("egzos_places", "under", {}),
    ("egzos_get", "id", {}),
    ("egzos_add_file", "scope", {"name": "a.bin", "content_base64": B64}),
    ("egzos_upload_open", "scope", SHAPE),
    ("egzos_upload_address", "upload", {}),
    ("egzos_upload_finish", "upload", {}),
    ("egzos_upload_finish", "scope", {"upload": GHOST}),
    ("egzos_upload_discard", "upload", {}),
]


def _tool(c, token, tool, arg, rest, name):
    async def run():
        server = build(c, lambda: token, origin=lambda: "http://127.0.0.1:7426")
        async with Client(server) as client:
            r = await client.call_tool(tool, {**rest, arg: name})
            return r.is_error, r.content[0].text

    since = _head(c)
    answer = asyncio.run(run())
    return answer, [e["details"].get("ref") for e in _probes(c, since)]


@pytest.mark.parametrize("who", ["owner", "bot"])
@pytest.mark.parametrize("tool", TOOLS, ids=[f"{t} {a}" for t, a, _ in TOOLS])
def test_each_tool_keeps_a_shaped_name_and_writes_the_word_for_any_other(c, tool, who):
    token = getattr(c, who)
    answer, refs = _tool(c, token, *tool, GHOST)
    assert GHOST in refs  # the tool refuses the ghost and names it
    for odd in ODD.values():
        odd_answer, odd_refs = _tool(c, token, *tool, odd)
        assert odd not in odd_refs
        if odd_answer[0] and not answer[0]:  # refused on its shape, before any lookup
            assert odd_refs == []
            continue
        assert odd_refs == [UNKEPT if r == GHOST else r for r in refs]
        if tool[0] == "egzos_fetch":  # its silence echoes the scope it was given, as it did
            assert json.loads(odd_answer[1])["scope"] == odd
            odd_answer = (odd_answer[0], odd_answer[1].replace(json.dumps(odd)[1:-1], GHOST))
        assert odd_answer == answer
    sizes = [len(json.dumps(e, ensure_ascii=False).encode()) for e in _probes(c, 0)]
    assert max(sizes) < ENTRY_MAX


def test_a_long_scope_at_the_fetch_tool_is_its_silence_and_written_as_the_word(c):
    for name in ("a" * (REF_MAX + 1), "A" * 250_000):
        (failed, text), refs = _tool(c, c.bot, "egzos_fetch", "scope", {}, name)
        body = json.loads(text)
        assert not failed and body["scope"] == name and body["items"] == []
        assert refs == [UNKEPT]


def test_a_name_that_is_not_text_is_refused_before_any_probe(c):
    for value in (7, ["x"], {"x": "y"}):
        answer, refs = _tool(c, c.bot, "egzos_fetch", "scope", {}, value)
        assert answer[0] and refs == []
