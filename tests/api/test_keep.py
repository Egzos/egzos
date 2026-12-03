# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4 item 3's keep, read back on every path that serves an artifact, with
`test_copy_entry.py`'s container, door and sign-ins: an agent's file is kept at once where the
place for deleted bytes is there, and on a store whose owner has not run the schema step (the step
undone on postgres; on sqlite, which always holds the place, its index of items by address
dropped) it is staged, and every path answers as it did before keep."""

from __future__ import annotations

import asyncio
import hashlib
import itertools
import json

import pytest
import test_copy_entry as at_door
from fastapi.testclient import TestClient
from mcp import Client
from test_holds import _apart

from egzos import binding
from egzos.mcp.server import build
from egzos.web.app import Lifeboat
from egzos.web.app import create_app as lifeboat

c, door, sign, places, _copy = at_door.c, at_door.door, at_door.sign, at_door.places, at_door._copy
DATA = b"\x89PNG kept"
SHA = hashlib.sha256(DATA).hexdigest()
#: rest.md §4.4: two files in one place do not have the same name; each file here has its own.
NAMES = itertools.count()


def before_the_step(c):
    """The place for deleted bytes taken away, as on a store whose owner has not run the step."""
    if type(c.backend).__name__ == "PostgresBackend":
        from psycopg import connect

        from egzos.backends.postgres import downgrade_schema

        with connect(at_door.POSTGRES, autocommit=True) as owner:
            downgrade_schema(owner, binding.SCHEMA)
    else:
        c.backend.db.execute("DROP INDEX items_sha256")
    assert c.backend.deleted_ready() is False
    c.uploads.place = None


@pytest.fixture(params=["the step run", "before the step"])
def ready(request, c, places):
    if request.param == "before the step":
        before_the_step(c)
    return request.param == "the step run"


def _save(door, headers, scope):
    opened = door.post("/v1/uploads", headers=headers, json={
        "scope": scope, "name": f"k{next(NAMES)}.png", "mime": "image/png", "size": len(DATA),
        "sha256": SHA})
    upload = opened.json()["upload"]
    assert door.put(f"/v1/uploads/{upload}", headers=headers, content=DATA).status_code == 200
    item = door.post("/v1/items", headers=headers, json={"kind": "artifact", "upload": upload})
    return item.json()["item"]["id"]


def _got(c, door, headers, item_id):
    """Its bytes as each read hands them out: a grant at the route, redeemed; one in the fetch
    list; egzos_get's `download`; and the lifeboat's download, the owner's own pull."""
    token = c.identity.verify(headers["Authorization"].removeprefix("Bearer "))
    url = door.get(f"/v1/items/{item_id}", headers=headers).json().get("grant_url")
    scope = c.store.get(item_id).scope
    listed = door.get(f"/v1/fetch?scope={scope}", headers=headers).json()["items"]
    fetched = any("grant" in e for e in listed if e["item"]["id"] == item_id)

    async def get():
        async with Client(build(c, lambda: token, origin=lambda: "https://box.test")) as client:
            answer = await client.call_tool("egzos_get", {"id": item_id})
            return json.loads(answer.content[0].text)

    boat = Lifeboat(c, key="k" * 32, host="testserver")
    pane = TestClient(lifeboat(boat, "http://testserver"), base_url="http://testserver")
    pane.get(f"/?k={boat.key}")
    pulled = pane.get(f"/items/{item_id}/download").content
    return (url and door.get(url).content, fetched, "download" in asyncio.run(get()), pulled)


def test_an_agents_file_is_kept_at_once_where_the_place_is_there_and_staged_before_the_step(
        c, door, sign, places, ready):
    a, _, _ = places
    seq = c.ledger.tail(1)[-1]["seq"]
    kept = _save(door, sign("helper"), a.id)
    entries = [e for e in c.backend.audit_iter() if e["seq"] > seq]
    assert [e["event"] for e in entries][-2:] == (["blob.put", "item.add"] if ready
                                                  else ["upload.put", "item.add"])
    assert (entries[-1]["actor"], entries[-1]["details"]["for"]) == ("agent:helper", "user:alice")
    item = c.store.get(kept)
    assert (item.status, item.provenance["principal"], item.provenance["approved_by"]) == (
        "unverified", "client", None)
    (record,) = [r for r in c.backend.list_uploads() if r["item"] == kept]
    assert record["promoted"] is ready and c.uploads.holds(record) is not ready
    # Served as any unverified item: to its person and to its agent alike.
    for who in (sign(), sign("helper")):
        route, listed, got, pulled = _got(c, door, who, kept)
        assert (route == DATA, listed, got, pulled == DATA) == (ready,) * 4
    copy = _copy(door, sign("helper"), kept, _apart(c, a.id))["item"]["id"]
    assert door.delete(f"/v1/items/{kept}", headers=sign()).status_code == 200
    assert _got(c, door, sign(), copy)[0] == (DATA if ready else None)  # its source removed
    pending = door.get("/v1/pending", headers=sign()).json()
    assert copy in [i["id"] for i in pending["items"]]  # listed to its person as before
    assert "files.agent" not in door.get("/v1/limits", headers=sign()).json()["features"]


def test_a_file_kept_in_a_place_that_serves_verified_items_only_is_not_served_to_its_agent(
        c, door, sign, places):
    kept = _save(door, sign("helper"), c.nodes.user_root().id)
    assert c.backend.upload_of(kept)["promoted"] is True
    answer = door.get(f"/v1/items/{kept}", headers=sign("helper"))
    assert answer.status_code == 404  # its agent included, until a person promotes it


def test_the_lifeboat_pulls_no_bytes_of_an_artifact_its_upload_record_holds_staged(
        c, door, sign, places, older_agent_file):
    token = c.identity.verify(sign("helper")["Authorization"].removeprefix("Bearer "))
    older = older_agent_file(c.uploads, token, places[0], DATA, name="k.png").id
    kept = _save(door, sign("helper"), places[0].id)
    assert [_got(c, door, sign(), i)[3] == DATA for i in (older, kept)] == [False, True]
    pulls = {e["subject"] for e in c.backend.audit_iter() if e["event"] == "blob.pull"}
    assert older not in pulls and kept in pulls  # as the grant reads the record


def test_before_the_step_the_download_refuses_nothing_by_an_uploads_record(
        c, sign, places, older_agent_file):
    before_the_step(c)
    token = c.identity.verify(sign("helper")["Authorization"].removeprefix("Bearer "))
    older = older_agent_file(c.uploads, token, places[0], DATA, name="k.png")
    assert c.trust._staged(older) and not c.store.staged(older)  # the save's gate, read here too


def test_before_the_step_no_read_of_an_artifact_asks_for_its_upload_record(
        c, door, sign, places, monkeypatch):
    before_the_step(c)
    kept = _save(door, sign("helper"), places[0].id)
    copy = _copy(door, sign("helper"), kept, _apart(c, places[0].id))["item"]["id"]
    asked = []
    for name in ("upload_of", "items_naming"):
        monkeypatch.setattr(c.backend, name, lambda *v, name=name: asked.append(name))
    for who in (sign(), sign("helper")):
        for item_id in (kept, copy):
            assert _got(c, door, who, item_id)[:3] == (None, False, False)
    door.get("/v1/pending", headers=sign())
    assert asked == []
