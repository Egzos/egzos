# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §6 items 1 and 2 (#407), with `test_blob_grant.py`'s container and door: a small
`text/*` file whose bytes are not valid UTF-8 is served with no `inline` and a grant that redeems
to the bytes written; so is one an older container stored with a lossy `inline`, which no read
rewrites; and an agent's read never hands out the lossy text."""

from __future__ import annotations

import asyncio
import json

import pytest
import test_blob_grant as at_grant
from mcp import Client

from egzos.mcp.server import build

c, door, _auth, _artifact = at_grant.c, at_grant.door, at_grant._auth, at_grant._artifact
LOSSY = {"cp1252": b"caf\xe9", "utf16-bom": "café".encode("utf-16"), "cut": b"\xf0\x9f\x98"}


def _item(c, tmp_path, data, stored):
    """A file written now, or given the lossy `inline` an older container stored for it."""
    item = _artifact(c, tmp_path, "t.txt", data)
    if stored == "stored lossy":
        item.content["inline"] = data.decode("utf-8", errors="replace")
        c.backend.put(item)
    return item.id


@pytest.mark.parametrize("stored", ["written now", "stored lossy"])
@pytest.mark.parametrize("data", LOSSY.values(), ids=LOSSY.keys())
def test_bytes_that_are_not_utf8_come_back_whole_by_grant(c, door, tmp_path, data, stored):
    item_id = _item(c, tmp_path, data, stored)
    before = c.backend.get(item_id).to_dict()
    entry = door.get(f"/v1/items/{item_id}", headers=_auth(c.owner)).json()
    listed = door.get("/v1/fetch?scope=project:p", headers=_auth(c.owner)).json()["items"]
    (fetched,) = [e for e in listed if e["item"]["id"] == item_id]
    for e in (entry, fetched):
        assert "inline" not in e["item"]["content"] and door.get(e["grant_url"]).content == data
    found = door.get("/v1/find?q=kind:artifact", headers=_auth(c.owner)).json()["items"]
    (hit,) = [e for e in found if e["item"]["id"] == item_id]  # a listing: left off, no grant
    assert "inline" not in hit["item"]["content"] and "grant" not in hit
    assert c.backend.get(item_id).to_dict() == before  # no read wrote the record


def test_an_old_lossy_copy_rides_on_no_other_answer_of_the_door(c, door, tmp_path):
    """#407: `GET /v1/pending` and the item a move answers with leave it off too."""
    item_id = _item(c, tmp_path, LOSSY["cp1252"], "stored lossy")
    before = c.backend.get(item_id).content["inline"]
    pending = door.get("/v1/pending", headers=_auth(c.owner)).json()
    (listed,) = [i for i in pending["items"] if i["id"] == item_id]
    assert "inline" not in listed["content"]
    q = c.nodes.create("project", "q", c.nodes.user_root(), token=c.owner, **at_grant.KW)
    moved = door.post(f"/v1/items/{item_id}/move", headers=_auth(c.owner), json={"to": q.id})
    assert moved.status_code == 200 and "inline" not in moved.json()["item"]["content"]
    assert c.backend.get(item_id).content["inline"] == before  # no answer rewrote the record
    copied = door.post(f"/v1/items/{item_id}/copy", headers=_auth(c.owner), json={"to": c.p.id})
    assert copied.status_code == 200 and "inline" not in copied.json()["item"]["content"]
    assert "inline" not in c.backend.get(copied.json()["item"]["id"]).content  # nor is one stored


@pytest.mark.parametrize("stored", ["written now", "stored lossy"])
def test_an_agents_read_returns_the_bytes_by_download_never_the_lossy_text(
        c, door, tmp_path, stored):
    data = LOSSY["cp1252"]
    item_id = _item(c, tmp_path, data, stored)

    async def call(tool, args):
        async with Client(build(c, lambda: c.owner, origin=lambda: "https://box.test")) as client:
            return json.loads((await client.call_tool(tool, args)).content[0].text)

    def empty(fence):  # the answer for a file that is not text the block can carry
        return f"<<<egzos-item {item_id} {fence}>>>\n\n<<<end {item_id} {fence}>>>"

    got = asyncio.run(call("egzos_get", {"id": item_id}))
    assert got["items"][0]["content"] == empty(got["fence"])
    assert door.get(got["download"]["url"].removeprefix("https://box.test")).content == data
    listed = asyncio.run(call("egzos_fetch", {"scope": "project:p"}))
    (block,) = [b for b in listed["items"] if b["id"] == item_id]
    assert block["content"] == empty(listed["fence"])
