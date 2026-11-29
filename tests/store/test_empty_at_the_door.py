# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A file of 0 bytes at the door (rest.md §4.4 item 1, §4.7), from open to a saved item that reads
back as 0 bytes, on the door's `Container` over the harness's backend and every blob store, the
one whose service answers a HEAD of an empty object with no length included (#473): through the
REST routes with a token, through an upload's own address, and through `egzos_add_file`."""

from __future__ import annotations

import asyncio
import hashlib
import json

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from egzos.api.app import create_app
from egzos.binding import HomeBinding
from egzos.container import OWNER, Container
from egzos.mcp.server import build

EMPTY = hashlib.sha256(b"").hexdigest()
SHAPE = {"name": "empty.txt", "mime": "text/plain", "size": 0, "sha256": EMPTY}


@pytest.fixture
def c(make_backend, blobs, tmp_path, monkeypatch):
    """The door's container, its state on this test's backend and its bytes in this test's store."""
    monkeypatch.setattr(HomeBinding, "open", lambda self: (make_backend(), blobs))
    box = Container(tmp_path)
    box.owner = box.init()
    box.agent = box.auth.mint(principal="client", owner="bot", client="probe", role="contributor",
                              scopes=["*"], actor=OWNER, by_principal="interactive")
    yield box
    box.close()


def _bearer(token) -> dict[str, str]:
    return {"Authorization": f"Bearer {token.secret}"}


def _saved(c, door, token, upload) -> None:
    r = door.post("/v1/items", headers=_bearer(token), json={"kind": "artifact", "upload": upload})
    assert r.status_code == 200, r.content
    item = c.store.get(r.json()["item"]["id"])
    assert item.content["sha256"] == EMPTY and item.content["size"] == 0
    assert c.blobs.get(EMPTY) == b"" and c.backend.upload_of(item.id)["promoted"] is True


@pytest.mark.parametrize("who", ["person", "agent"])
@pytest.mark.parametrize("way", ["token", "address"])
def test_an_empty_file_is_saved_through_the_rest_routes(c, who, way):
    token, door = c.owner if who == "person" else c.agent, TestClient(create_app(c))
    r = door.post("/v1/uploads", headers=_bearer(token),
                  json={"scope": c.nodes.user_root().id, **SHAPE})
    assert r.status_code == 200, r.content
    opened = r.json()
    if way == "token":
        r = door.put(f"/v1/uploads/{opened['upload']}", headers=_bearer(token), content=b"")
    else:
        r = door.put(opened["put_url"], content=b"")  # no Authorization header
    assert (r.status_code, r.json()) == (200, {"upload": opened["upload"], "sha256": EMPTY})
    _saved(c, door, token, opened["upload"])


@pytest.mark.parametrize("who", ["person", "agent"])
def test_an_empty_file_is_saved_through_the_tool_that_carries_it(c, who):
    token = c.owner if who == "person" else c.agent

    async def go():
        async with Client(build(c, lambda: token)) as client:
            return await client.call_tool("egzos_add_file", {
                "scope": "user:self", "name": "empty.txt", "content_base64": ""})

    r = asyncio.run(go())
    assert not r.is_error, r.content[0].text
    answer = json.loads(r.content[0].text)
    assert (answer["ok"], answer["size"], answer["sha256"]) == (True, 0, EMPTY)
    assert c.store.get(answer["id"]).content["size"] == 0 and c.blobs.get(EMPTY) == b""
