# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.7's `egzos_upload_finish` takes `name`, as item 3 does (§4.4, v0.7 §AT (j)): a save
refused for a taken name goes on under another name without its bytes being sent again. `name` is
a file's name as item 1 has it, read with the call's other shapes before any lookup, held to the
name rule like any other, a `null` left out; a finish asked again answers as it was saved."""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parents[1] / "api"))
import test_replace_held as held  # noqa: E402

c, door = held.c, held.door
NULL, OWN = held.NULL, held.OWN
_tool, _added, _tool_staged, _seq, _since = (held._tool, held._added, held._tool_staged,
                                             held._seq, held._since)
INVALID = "Error executing tool egzos_upload_finish: invalid_request"
NO_UPLOAD = "01J0000000000000000000000Z"  # an upload id's shape, of no upload here


@pytest.fixture(autouse=True)
def origin(c):  # a door that names an origin hands out `put_url`
    c.set_config("identity.origin", OWN, token=c.owner)


def _finish(c, token, upload, **more):
    return _tool(c, token, "egzos_upload_finish", upload=upload, **more)


def test_a_finish_refused_for_a_taken_name_goes_on_under_another_name_without_its_bytes_again(
        c, door):
    agent = c.agent()
    staged = _tool_staged(c, door, agent, "cover.png")  # opened while the name was free
    assert _added(c, agent, "cover.png")["ok"]
    seq = _seq(c)
    assert _finish(c, agent, staged) == NULL
    record = c.backend.get_upload(staged)
    assert (record["staged"], record["item"], record["name"]) == (True, None, "cover.png")
    answer = _finish(c, agent, staged, name="cover (2).png")
    assert answer["ok"] and answer["name"] == "cover (2).png"
    assert c.store.get(answer["id"]).content["filename"] == "cover (2).png"
    record = c.backend.get_upload(staged)
    assert (record["name"], record["opened_as"], record["item"]) == (
        "cover (2).png", "cover.png", answer["id"])
    events = [e["event"] for e in _since(c, seq)]
    assert "upload.put" not in events and events.count("item.add") == 1  # no bytes sent again


def test_finishs_name_is_held_to_the_rule_too(c, door):
    agent = c.agent()
    staged = _tool_staged(c, door, agent, "a.png")
    assert _added(c, agent, "taken.png")["ok"]
    seq = _seq(c)
    assert _finish(c, agent, staged, name=" Taken.PNG") == NULL
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]
    record = c.backend.get_upload(staged)  # nothing spent, and the name it was opened with kept
    assert (record["staged"], record["item"], record["name"]) == (True, None, "a.png")
    assert "opened_as" not in record


@pytest.mark.parametrize("name", ["a\nb", "", "a\u202eb", "x" * 256], ids=repr)
@pytest.mark.parametrize("who", ["an agent", "no live token"])
def test_finishs_name_is_a_files_name_or_invalid_request_before_any_lookup(c, door, name, who):
    token = c.agent() if who == "an agent" else None
    staged = _tool_staged(c, door, c.agent(), "a.png")
    before = len(list(c.backend.audit_iter()))
    for upload in (staged, NO_UPLOAD):
        assert _finish(c, token, upload, name=name) == INVALID
    assert len(list(c.backend.audit_iter())) == before  # no probe, nothing written
    assert c.backend.get_upload(staged)["item"] is None


def test_a_null_name_at_finish_is_left_out(c, door):
    agent = c.agent()
    staged = _tool_staged(c, door, agent, "plan.md")
    answer = _finish(c, agent, staged, name=None)
    assert answer["ok"] and answer["name"] == "plan.md"
    assert "opened_as" not in c.backend.get_upload(staged)


def test_a_finish_asked_again_with_a_name_answers_the_name_it_was_saved_under(c, door):
    agent = c.agent()
    staged = _tool_staged(c, door, agent, "plan.md")
    first = _finish(c, agent, staged)
    assert first["ok"]
    again = _finish(c, agent, staged, name="other.md")
    assert again["again"] is True and (again["id"], again["name"]) == (first["id"], "plan.md")
    assert c.store.get(first["id"]).content["filename"] == "plan.md"
    assert "opened_as" not in c.backend.get_upload(staged)
