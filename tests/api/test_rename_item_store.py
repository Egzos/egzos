# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A person renames an item in the store (rest.md §4.5, v0.7 §AK, §AV (g)): one field is set, an
artifact's file name or a text item's title, with the item's version and `item.rename` in one
step; a verified or promoted item takes the confirm; a file name another file there has is
refused as a save's is, with the same offer to replace, and a title gets a save's number."""

from __future__ import annotations

from pathlib import Path

import pytest

from egzos import renames
from egzos.container import OWNER, Container
from egzos.store.nodes import InvalidName

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path / "home")
    box.owner = box.init()
    box.a = box.nodes.create("project", "a", box.nodes.user_root(), token=box.owner, **KW)
    box.dir = tmp_path
    return box


def _file(c, name="a.pdf", data=b"one"):
    (c.dir / name).write_bytes(data)
    return c.store.add(file=Path(c.dir / name), scope=c.a, token=c.owner, **KW)


def _note(c, body):
    return c.store.add(body=body, scope=c.a, token=c.owner, **KW)


def _seq(c):
    return c.ledger.tail(1)[0]["seq"]


def _since(c, seq):
    return [e for e in c.backend.audit_iter() if e["seq"] > seq]


def _yes(c):
    def conclude(found):
        c.ledger.append("step_up", actor=OWNER, principal="interactive",
                        subject=found["item"].id, via="confirm", act="rename",
                        proof="webauthn", outcome="confirmed")
        return None
    return conclude


def _promote(c, item):
    item = c.backend.get(item.id)
    item.provenance["approved_by"] = OWNER
    item.trust = {"status": "verified"}
    c.backend.put(item)
    return item


def test_an_unverified_file_is_renamed_at_once_with_its_version_and_entry(c):
    item = _file(c)
    seq = _seq(c)
    result, found = renames.rename(c, c.owner, item.id, "b.pdf")
    assert result == "renamed"
    now = c.store.get(item.id)
    assert now.content["filename"] == "b.pdf"
    assert now.content["sha256"] == item.content["sha256"]
    assert now.content["auto_title"] == item.content["auto_title"]  # one field is set
    assert now.lifecycle["version"] == item.lifecycle["version"] + 1
    assert (now.scope, now.status) == (item.scope, item.status)
    [entry] = _since(c, seq)
    assert entry["event"] == "item.rename"
    assert (entry["subject"], entry["scope"]) == (item.id, c.a.id)
    assert entry["details"] == {"kind": "artifact", "field": "filename", "from": "a.pdf",
                                "name": "b.pdf"}


def test_a_notes_rename_sets_a_persons_title(c):
    note = _note(c, "first words")
    assert renames.rename(c, c.owner, note.id, "Plan")[0] == "renamed"
    now = c.store.get(note.id)
    assert (now.content["auto_title"], now.content["title_engine"]) == ("Plan", "person")
    assert now.content["body"] == "first words"
    entry = c.ledger.tail(1)[0]
    assert (entry["event"], entry["details"]["field"]) == ("item.rename", "title")


def test_a_confirm_given_for_an_unverified_item_concludes_nothing(c):
    item = _file(c)

    def conclude(found):
        raise AssertionError("no confirm is concluded for an item renamed at once")

    assert renames.rename(c, c.owner, item.id, "b.pdf", conclude=conclude)[0] == "renamed"


def test_a_promoted_item_takes_the_confirm_and_names_what_it_renames(c):
    item = _promote(c, _file(c))
    seq = _seq(c)
    result, found = renames.rename(c, c.owner, item.id, "b.pdf")
    assert result == "confirm" and _since(c, seq) == []
    assert found["renames"] == {"item": item.id, "kind": "artifact", "from": "a.pdf",
                                "to": "b.pdf"}
    assert renames.rename(c, c.owner, item.id, "b.pdf",
                          conclude=lambda f: "mismatch")[0] == "unconfirmed"
    assert c.store.get(item.id).content["filename"] == "a.pdf" and _since(c, seq) == []
    assert renames.rename(c, c.owner, item.id, "b.pdf", conclude=_yes(c))[0] == "renamed"
    assert [e["event"] for e in _since(c, seq)] == ["step_up", "item.rename"]
    assert c.store.get(item.id).content["filename"] == "b.pdf"


def test_the_binding_moves_with_the_name_the_replace_and_the_version(c):
    item = _promote(c, _file(c))
    bound = renames.rename(c, c.owner, item.id, "b.pdf")[1]["binding"]
    assert renames.rename(c, c.owner, item.id, "b.pdf")[1]["binding"] == bound
    assert renames.rename(c, c.owner, item.id, "c.pdf")[1]["binding"] != bound
    moved = c.backend.get(item.id)
    moved.lifecycle["version"] += 1
    c.backend.put(moved)
    assert renames.rename(c, c.owner, item.id, "b.pdf")[1]["binding"] != bound


def test_an_agent_an_unverified_rule_and_a_quarantined_item_are_absent(c):
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    item = _file(c)
    rule = c.store.add(body="always", kind="rule", scope=c.a, token=c.owner, **KW)
    assert renames.rename(c, agent, item.id, "b.pdf") == ("absent", None)
    assert renames.rename(c, c.owner, rule.id, "never") == ("absent", None)
    c.trust.quarantine(item, token=c.owner, actor=OWNER, reason="x")
    seq = _seq(c)
    assert renames.rename(c, c.owner, item.id, "b.pdf") == ("absent", None)
    assert renames.rename(c, c.owner, "01ABSENT", "b.pdf") == ("absent", None)
    assert _since(c, seq) == []


def test_an_item_a_read_does_not_serve_its_caller_is_absent(c):
    tab = c.auth.mint(principal="interactive", owner=OWNER, client="tab", role="operator",
                      scopes=["*"], actor=OWNER, by_principal="interactive")
    (c.dir / "a.pdf").write_bytes(b"one")
    root = c.nodes.user_root()
    item = c.store.add(file=c.dir / "a.pdf", scope=root, token=c.owner, **KW)
    node = c.backend.get_node(item.scope)
    assert not tab.has("curate") and not c.resolver.serve(item, node)
    seq = _seq(c)
    assert renames.rename(c, tab, item.id, "a.pdf") == ("absent", None)
    assert renames.rename(c, tab, item.id, "b.pdf") == ("absent", None)
    assert _since(c, seq) == [] and c.store.get(item.id).content["filename"] == "a.pdf"


def test_a_tombstoned_item_is_absent(c):
    item = _file(c)
    c.uploads.tombstone(c.owner, item.id)
    assert renames.rename(c, c.owner, item.id, "b.pdf") == ("absent", None)


def test_the_same_name_writes_nothing(c):
    item, note = _file(c), _note(c, "x")
    seq = _seq(c)
    assert renames.rename(c, c.owner, item.id, "a.pdf")[0] == "same"
    assert renames.rename(c, c.owner, note.id, note.content["auto_title"])[0] == "same"
    assert _since(c, seq) == []
    assert c.store.get(item.id).lifecycle == item.lifecycle


def test_a_name_of_the_wrong_shape_is_refused_before_anything_is_read(c):
    for name in ("", "a‮b.pdf", "a\nb", "x" * 256):
        with pytest.raises(InvalidName):
            renames.rename(c, c.owner, "01ABSENT", name)


def test_a_taken_file_name_offers_the_replace_and_writes_nothing(c):
    item, other = _file(c), _file(c, "b.pdf", b"two")
    seq = _seq(c)
    assert renames.rename(c, c.owner, item.id, "B.PDF") == ("name_taken", {"replace": other.id})
    assert _since(c, seq) == []
    _promote(c, other)
    assert renames.rename(c, c.owner, item.id, "b.pdf", replace=other.id) == (
        "name_taken", {"replace": None})


def test_a_replace_removes_the_other_in_the_same_step(c):
    item, other = _file(c), _file(c, "b.pdf", b"two")
    seq = _seq(c)
    result, found = renames.rename(c, c.owner, item.id, "b.pdf", replace=other.id)
    assert result == "renamed" and found["renames"]["replaces"] == other.id
    events = _since(c, seq)
    assert [e["event"] for e in events][:2] == ["item.rename", "item.tombstone"]
    assert events[0]["details"]["replaces"] == other.id
    assert events[1]["subject"] == other.id and events[1]["details"]["replaced_by"] == item.id
    assert c.store.get(other.id) is None
    assert c.store.get(item.id).content["filename"] == "b.pdf"


def test_a_replace_with_the_same_bytes_keeps_them(c):
    item, other = _file(c), _file(c, "b.pdf", b"one")
    assert renames.rename(c, c.owner, item.id, "b.pdf", replace=other.id)[0] == "renamed"
    assert c.blobs.exists(item.content["sha256"])


def test_a_case_only_rename_of_its_own_name_is_not_taken(c):
    item = _file(c)
    assert renames.rename(c, c.owner, item.id, "A.PDF")[0] == "renamed"
    assert c.store.get(item.id).content["filename"] == "A.PDF"


def test_a_taken_title_gets_a_number(c):
    _note(c, "one")
    renames.rename(c, c.owner, _note(c, "a").id, "Plan")
    note = _note(c, "b")
    result, found = renames.rename(c, c.owner, note.id, "plan")
    assert result == "renamed" and found["renames"]["to"] == "plan (2)"
    assert c.store.get(note.id).content["auto_title"] == "plan (2)"
    assert c.ledger.tail(1)[0]["details"]["name"] == "plan (2)"


def test_a_number_landing_on_its_own_title_is_the_same(c):
    renames.rename(c, c.owner, _note(c, "a").id, "Plan")
    note = _note(c, "b")
    assert renames.rename(c, c.owner, note.id, "Plan")[1]["renames"]["to"] == "Plan (2)"
    seq = _seq(c)
    assert renames.rename(c, c.owner, note.id, "Plan")[0] == "same"
    assert _since(c, seq) == []
