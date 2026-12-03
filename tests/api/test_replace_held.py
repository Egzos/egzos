# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "Held until the Chief's word" (v0.7 §AT (g), (h)): no agent's save replaces a
file, and no save through §4.7's tools does. A `client` principal's taken name, and every tool's,
answers `"replace": null`, and a `replace` a `client` principal sends at the routes is answered as
a save without one (no tool takes `replace` until then, §4.7). The one replace that runs is a
person's, at the routes and at `egzoscore add`."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from urllib.parse import urlsplit

import pytest
import test_file_name_taken as rule
from mcp import Client

from egzos.mcp.server import build
from egzos.store.items import FileNameTaken

c, door = rule.c, rule.door
ONE, TWO, taken = rule.ONE, rule.TWO, rule.taken
_auth, _mint, _add, _seq, _since = rule._auth, rule._mint, rule._add, rule._seq, rule._since
_save, _asks = rule._save, rule._asks
OWN = "http://127.0.0.1:7426"
NULL = {"ok": False, "reason": "name_taken", "replace": None}


def _open(door, token, scope, name, data=TWO, **more):
    body = {"scope": scope, "name": name, "mime": "text/plain", "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest(), **more}
    return door.post("/v1/uploads", headers=_auth(token), json=body)


def _item(door, token, upload, **more):
    return door.post("/v1/items", headers=_auth(token),
                     json={"kind": "artifact", "upload": upload, **more})


def _staged(door, token, scope, name, data=TWO, **more):
    opened = _open(door, token, scope, name, data, **more)
    assert opened.status_code == 200, opened.content
    upload = opened.json()["upload"]
    assert door.put(f"/v1/uploads/{upload}", headers=_auth(token),
                    content=data).status_code == 200
    return upload


def _tool(c, token, tool, **arguments):
    """One call of a §4.7 tool through a real MCP client, on a door that names an origin."""
    async def go():
        async with Client(build(c, lambda: token, origin=lambda: OWN)) as client:
            return await client.call_tool(tool, arguments)

    r = asyncio.run(go())
    return r.content[0].text if r.is_error else json.loads(r.content[0].text)


def _added(c, token, name, data=ONE):
    return _tool(c, token, "egzos_add_file", scope=c.plans.id, name=name,
                 content_base64=base64.b64encode(data).decode())


def _tool_staged(c, door, token, name, data=TWO):
    """An upload opened through egzos_upload_open, its bytes sent to its `put_url`."""
    opened = _tool(c, token, "egzos_upload_open", scope=c.plans.id, name=name,
                   mime="text/plain", size=len(data), sha256=hashlib.sha256(data).hexdigest())
    assert opened["ok"], opened
    url = urlsplit(opened["put_url"])
    assert door.put(f"{url.path}?{url.query}", content=data).status_code == 200
    return opened["upload"]


def _events(c, seq):
    return [e["event"] for e in _since(c, seq)]


def test_an_agents_save_at_the_door_replaces_nothing(c, door):
    one = _mint(c)
    first = _staged(door, one, c.plans.id, "notes.md", ONE)
    second = _staged(door, one, c.plans.id, "notes.md")  # the name was free at both opens
    mine = _item(door, one, first).json()["item"]["id"]
    for asked in ({}, {"replace": mine}):
        r = _open(door, one, c.plans.id, "notes.md", **asked)
        assert (r.status_code, r.content) == taken(None)
    seq = _seq(c)
    r = _item(door, one, second, replace=mine)
    assert (r.status_code, r.content) == taken(None)
    assert c.store.get(mine) is not None and _events(c, seq) == ["context.fetch"]
    held = c.backend.get_upload(second)
    assert (held["staged"], held["item"]) == (True, None)  # not spent: it stays staged


def test_an_agents_replace_where_the_name_is_free_is_a_save_like_any_other(c, door):
    one = _mint(c)
    mine = _save(door, one, c.plans.id, "notes.md")
    seq = _seq(c)
    r = _item(door, one, _staged(door, one, c.plans.id, "other.md", replace=mine), replace=mine)
    assert r.status_code == 200 and r.json()["item"]["content"]["filename"] == "other.md"
    assert c.store.get(mine) is not None and "item.tombstone" not in _events(c, seq)
    added = next(e for e in _since(c, seq) if e["event"] == "item.add")
    assert "replaces" not in added["details"]


def test_a_persons_replace_at_the_door_still_runs(c, door):
    one = _mint(c)
    for who in (c.owner, one):  # the person's own file, and a file an agent saved
        old = _save(door, who, c.plans.id, "plan.md")
        r = _open(door, c.owner, c.plans.id, "plan.md")
        assert (r.status_code, r.content) == taken(old)
        seq = _seq(c)
        new = _item(door, c.owner, _staged(door, c.owner, c.plans.id, "plan.md", replace=old),
                    replace=old).json()["item"]
        assert c.store.get(old) is None
        tomb = next(e for e in _since(c, seq) if e["event"] == "item.tombstone")
        assert (tomb["principal"], tomb["subject"], tomb["details"]["replaced_by"]) == (
            "interactive", old, new["id"])
        assert door.delete(f"/v1/items/{new['id']}", headers=_auth(c.owner)).status_code == 200


def test_every_tool_answers_a_taken_name_with_replace_null_and_removes_nothing(c, door):
    c.set_config("identity.origin", OWN, token=c.owner)
    for token, name in ((c.agent(), "cover.png"), (c.owner, "mine.png")):
        staged = _tool_staged(c, door, token, name)  # opened while the name was free
        mine = _added(c, token, name)
        assert mine["ok"], mine
        seq = _seq(c)
        assert _added(c, token, name, TWO) == NULL
        assert _tool(c, token, "egzos_upload_open", scope=c.plans.id, name=name,
                     mime="text/plain", size=len(TWO),
                     sha256=hashlib.sha256(TWO).hexdigest()) == NULL
        assert _tool(c, token, "egzos_upload_finish", upload=staged) == NULL
        assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [
            ("context.fetch", [])] * 3  # one probe each, as at the routes
        assert c.store.get(mine["id"]) is not None
        assert c.backend.get_upload(staged)["item"] is None  # it stays staged


def test_no_replaced_at_is_stamped_while_held(c, door):
    agent = c.agent()
    old = _add(c, agent, "state.bin", b"x" * 60)
    with pytest.raises(FileNameTaken) as refused:
        _add(c, agent, "state.bin", b"y" * 40, replace=old.id)
    assert refused.value.replace is None and c.store.get(old.id) is not None
    with pytest.raises(FileNameTaken) as refused:
        _add(c, agent, "state.bin", b"y" * 40, replace=old.id, own=True)
    assert refused.value.replace is None
    assert not [r for r in c.backend.list_uploads() if "replaced_at" in r]
    assert c.uploads.kept_bytes(agent) == 60  # the live file's size and nothing waiting


def test_with_the_hold_lifted_an_agent_replaces_its_own_file(c, door):
    one = _mint(c)
    mine = _save(door, one, c.plans.id, "notes.md")
    assert _asks(c, one, c.plans, "notes.md", mine) == (None,)
    c.uploads.agents_replace = True  # the one difference
    assert _asks(c, one, c.plans, "notes.md") == (mine,)
    new = _add(c, one, "notes.md", TWO, replace=mine)
    assert c.store.get(mine) is None and c.store.get(new.id) is not None
