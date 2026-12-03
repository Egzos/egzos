# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "A text item is never refused for its title" (v0.7 §AT): a save whose title a
text item its caller is shown in that place already has is written with ` (2)` after it, or the
first number that is free; a caller shown nothing keeps its title; and a capture that opens its
own thread is held against nothing. The same through `egzos_remember` and `egzoscore add`."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from egzos.api.app import create_app
from egzos.cli import main
from egzos.container import OWNER, Container
from egzos.mcp.server import build
from egzos.store.autotitle import TITLE_KEEP

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    box.plans = box.nodes.create("project", "plans", box.nodes.user_root(), token=box.owner, **KW)
    box.other = box.nodes.create("project", "other", box.nodes.user_root(), token=box.owner, **KW)
    return box


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


def _note(door, token, body, scope=None, **more):
    sent = {"body": body, **({} if scope is None else {"scope": scope}), **more}
    r = door.post("/v1/items", headers={"Authorization": f"Bearer {token.secret}"}, json=sent)
    assert r.status_code == 200, r.content
    return r.json()["item"]


def _title(door, token, body, scope=None, **more):
    return _note(door, token, body, scope, **more)["content"]["auto_title"]


def _remember(c, token, **arguments):
    """`egzos_remember`'s answer, through a real MCP client with `token` as its caller."""
    async def go():
        async with Client(build(c, lambda: token)) as client:
            return await client.call_tool("egzos_remember", arguments)

    return json.loads(asyncio.run(go()).content[0].text)


def test_a_second_note_that_begins_the_same_gets_a_number_and_is_never_refused(c, door):
    assert _title(door, c.owner, "Shopping list\nmilk", c.plans.id) == "Shopping list"
    assert _title(door, c.owner, "Shopping list\neggs", c.plans.id) == "Shopping list (2)"
    assert _title(door, c.owner, " SHOPPING LIST \nbread", c.plans.id) == "SHOPPING LIST (3)"
    # The entry names the title as written, and the body is the writer's own.
    added = [e for e in c.ledger.tail(20) if e["event"] == "item.add"][-1]
    assert added["details"]["auto_title"] == "SHOPPING LIST (3)"
    # Within one place only, and whatever the kind of text item.
    assert _title(door, c.owner, "Shopping list", c.other.id) == "Shopping list"
    assert _title(door, c.owner, "Shopping list", c.plans.id, kind="preference") == (
        "Shopping list (4)")


def test_a_number_that_is_taken_is_passed_over_and_a_long_title_is_cut_to_keep_it(c, door):
    for body in ("Plan", "Plan (2)", "Plan"):  # the third finds (2) taken by a title of its own
        last = _title(door, c.owner, body, c.plans.id)
    assert last == "Plan (3)"
    long = "x" * TITLE_KEEP
    assert _title(door, c.owner, long, c.plans.id) == long
    numbered = _title(door, c.owner, long, c.plans.id)
    assert numbered == "x" * (TITLE_KEEP - 4) + " (2)" and len(numbered) == TITLE_KEEP


def test_a_caller_shown_nothing_keeps_its_title_and_a_removed_note_holds_none(c, door):
    blind = c.auth.mint(principal="client", owner=OWNER, client="agent", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    blind.capabilities = ["remember"]  # without `fetch` it is shown nothing
    c.backend.put_token(blind)
    first = _note(door, c.owner, "Notes", c.plans.id)
    assert _title(door, blind, "Notes", c.plans.id) == "Notes"  # told of no title it cannot read
    for i in c.backend.query([c.plans.id]):
        c.backend.tombstone(i.id)
    assert c.store.get(first["id"]) is None
    assert _title(door, c.owner, "Notes", c.plans.id) == "Notes"


def test_a_capture_that_opens_its_own_thread_is_held_against_nothing(c, door):
    one, two = _note(door, c.owner, "Idea"), _note(door, c.owner, "Idea")
    assert one["scope"] != two["scope"]
    assert (one["content"]["auto_title"], two["content"]["auto_title"]) == ("Idea", "Idea")


def test_a_note_saved_through_egzos_remember_gets_its_number(c):
    first = _remember(c, c.owner, text="Shopping list\nmilk", scope="plans")
    second = _remember(c, c.owner, text="Shopping list\neggs", scope="plans")
    assert first["ok"] is True and second["ok"] is True
    assert (first["auto_title"], second["auto_title"]) == ("Shopping list", "Shopping list (2)")
    assert c.store.get(second["id"]).content["auto_title"] == "Shopping list (2)"
    added = [e for e in c.ledger.tail(20) if e["event"] == "item.add"][-1]
    assert (added["subject"], added["details"]["auto_title"]) == (second["id"],
                                                                  "Shopping list (2)")


def test_a_note_saved_through_egzos_remember_by_a_caller_shown_nothing_keeps_its_title(c, door):
    blind = c.auth.mint(principal="client", owner=OWNER, client="agent", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    blind.capabilities = ["remember"]  # without `fetch` it is shown nothing
    c.backend.put_token(blind)
    _note(door, c.owner, "Notes", c.plans.id)
    saved = _remember(c, blind, text="Notes", scope=c.plans.id)
    assert saved["ok"] is True and saved["auto_title"] == "Notes"  # told of no title it cannot read
    assert c.store.get(saved["id"]).content["auto_title"] == "Notes"


def test_a_note_saved_through_the_terminal_gets_its_number(c, tmp_path, monkeypatch):
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    here = tmp_path / "elsewhere"
    here.mkdir()
    monkeypatch.chdir(here)  # so the text is never taken for a file
    assert main(["add", "Shopping list", "--scope", "plans"]) == 0
    assert main(["add", "Shopping list", "--scope", "plans"]) == 0
    titles = {i.content["auto_title"] for i in c.backend.query([c.plans.id])}
    assert titles == {"Shopping list", "Shopping list (2)"}
