# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "Two files in one place do not have the same name" (v0.7 §AT): a save whose name
a file its caller is shown there already has answers `409` `name_taken`, at the open and again at
the item, and writes nothing; `replace` in the answer is that file's id where a save naming it
would replace it, in one step; and an agent replaces only what its own upload wrote."""

from __future__ import annotations

import dataclasses
import hashlib
import json

import pytest
from fastapi.testclient import TestClient

from egzos._ids import ulid
from egzos.api.app import create_app
from egzos.cli import main
from egzos.container import OWNER, Container
from egzos.model import Node
from egzos.store.items import FileNameTaken, StoreError

KW = {"actor": OWNER, "principal": "interactive"}
ONE, TWO = b"the first state\n", b"the second state\n"
NO_ITEM = "01ARZ3NDEKTSV4RRFFQ69G5FAV"  # an id's shape, of no item here


def taken(replace: str | None) -> tuple[int, bytes]:
    return 409, json.dumps({"error": "name_taken", "replace": replace},
                           separators=(",", ":")).encode()


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    box.plans = box.nodes.create("project", "plans", box.nodes.user_root(), token=box.owner, **KW)
    box.other = box.nodes.create("project", "other", box.nodes.user_root(), token=box.owner, **KW)
    # An agent's grant: alice's registration of the client `one` (identity.md §4).
    box.identity.grant_user("alice", name="alice", role="admin", scopes=["*"], **KW)
    box.backend.put_agent_registration({
        "client_id": "one", "sub": "alice", "name": "one", "capabilities": ["fetch", "remember"],
        "scopes": ["*"], "created_at": "2026-12-02T00:00:00Z", "revoked": False})
    box.agent = lambda: box.identity._agent("one", "alice")
    return box


@pytest.fixture
def door(c):
    return TestClient(create_app(c))


def _auth(token):
    return {"Authorization": f"Bearer {token.secret}"}


def _mint(c, capabilities=None):
    token = c.auth.mint(principal="client", owner=OWNER, client="agent", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    if capabilities is not None:
        token.capabilities = capabilities
        c.backend.put_token(token)
    return token


def _open(door, token, scope, name, data=ONE):
    body = {"scope": scope, "name": name, "mime": "text/plain", "size": len(data),
            "sha256": hashlib.sha256(data).hexdigest()}
    return door.post("/v1/uploads", headers=_auth(token), json=body)


def _item(door, token, upload):
    return door.post("/v1/items", headers=_auth(token), json={"kind": "artifact", "upload": upload})


def _staged(door, token, scope, name, data=ONE):
    opened = _open(door, token, scope, name, data)
    assert opened.status_code == 200, opened.content
    upload = opened.json()["upload"]
    assert door.put(f"/v1/uploads/{upload}", headers=_auth(token),
                    content=data).status_code == 200
    return upload


def _save(door, token, scope, name, data=ONE):
    written = _item(door, token, _staged(door, token, scope, name, data))
    assert written.status_code == 200, written.content
    return written.json()["item"]["id"]


def _asks(c, token, scope, name, replace=None):
    """An open naming `replace`, in the store: None where it opens, else `(the answer's id,)`."""
    try:
        c.uploads.open(token, scope=scope, name=name, mime="text/plain", size=len(TWO),
                       sha256=hashlib.sha256(TWO).hexdigest(), replace=replace)
    except FileNameTaken as refused:
        return (refused.replace,)
    return None


def _add(c, token, name, data, scope=None, **more):
    return c.uploads.add_file(token, scope=scope or c.plans, name=name, mime="text/plain",
                              data=data, key=None, tags=[], **more)


def _seq(c):
    return c.ledger.tail(1)[-1]["seq"]


def _since(c, seq):
    return [e for e in c.backend.audit_iter() if e["seq"] > seq]


@pytest.mark.parametrize("again", ["Plan.md", "plan.md", "PLAN.MD", " Plan.md ", "Plan.md　"])
def test_a_name_a_file_there_has_is_refused_at_the_open_and_opens_nothing(c, door, again):
    old = _save(door, c.owner, c.plans.id, "Plan.md")
    before, seq = len(c.backend.list_uploads()), _seq(c)
    r = _open(door, c.owner, c.plans.id, again, TWO)
    assert (r.status_code, r.content) == taken(old)
    assert r.headers["cache-control"] == "no-store"
    assert len(c.backend.list_uploads()) == before  # nothing was opened: no bytes travel
    # The probe a refused open appends, and nothing else.
    assert [(e["event"], e["details"]["items"]) for e in _since(c, seq)] == [("context.fetch", [])]
    # The rule holds within one place: the same name is free beside it.
    assert _open(door, c.owner, c.other.id, again, TWO).status_code == 200


def test_the_item_step_refuses_a_name_taken_since_the_open_and_spends_nothing(c, door):
    first = _staged(door, c.owner, c.plans.id, "plan.md")
    second = _staged(door, c.owner, c.plans.id, "plan.md", TWO)  # the name was free at its open
    old = _item(door, c.owner, first).json()["item"]["id"]
    seq = _seq(c)
    r = _item(door, c.owner, second)
    assert (r.status_code, r.content) == taken(old)
    held = c.backend.get_upload(second)
    assert (held["staged"], held["item"]) == (True, None)  # not spent: it stays staged
    assert [e["event"] for e in _since(c, seq)] == ["context.fetch"]
    assert not c.blobs.exists(hashlib.sha256(TWO).hexdigest())  # and nothing of it is promoted
    # Its opener writes its item again, naming the file it replaces.
    seq = _seq(c)
    new = c.uploads.item(c.owner, second, scope=None, key=None, tags=[], replace=old)
    assert c.store.get(old) is None and c.store.get(new.id).content["sha256"] == (
        hashlib.sha256(TWO).hexdigest())
    assert (new.status, new.lifecycle["version"]) == ("unverified", 1)
    entries = {e["event"]: e for e in _since(c, seq)}
    assert [e["event"] for e in _since(c, seq)].count("blob.put") == 1
    assert entries["item.add"]["details"]["replaces"] == old
    assert entries["item.tombstone"]["subject"] == old
    assert entries["item.tombstone"]["details"]["replaced_by"] == new.id
    assert entries["item.add"]["seq"] < entries["item.tombstone"]["seq"]  # the new one first


def test_a_replace_never_removes_a_file_its_caller_did_not_name(c, door):
    seen = _save(door, c.owner, c.plans.id, "plan.md")
    assert door.delete(f"/v1/items/{seen}", headers=_auth(c.owner)).status_code == 200
    since = _save(door, c.owner, c.plans.id, "plan.md", b"another file, saved meanwhile\n")
    for asked in (seen, NO_ITEM):  # the file it saw is gone; an id of nothing: one answer,
        assert _asks(c, c.owner, c.plans, "plan.md", asked) == (since,)  # a save without one's
    assert c.store.get(since) is not None


def test_a_file_whose_removal_takes_the_confirm_is_not_replaced(c, door):
    old = _save(door, c.owner, c.plans.id, "plan.md")
    c.trust.promote(c.store.get(old), token=c.owner, actor=OWNER)
    r = _open(door, c.owner, c.plans.id, "plan.md", TWO)
    assert (r.status_code, r.content) == taken(None)
    assert _asks(c, c.owner, c.plans, "plan.md", old) == (None,)
    assert c.store.get(old).status == "verified"


def test_an_open_reads_the_place_as_it_stands_under_its_lock(c, door):
    """A place found before the lock and moved out of its caller's reach since is refused, and
    nothing is recorded."""
    thread = c.nodes.create("thread", "drafts", c.plans, token=c.owner, **KW)
    _save(door, c.owner, thread.id, "plan.md")
    narrow = c.auth.mint(principal="client", owner=OWNER, client="agent", role="contributor",
                         scopes=[c.plans.id], actor=OWNER, by_principal="interactive")
    assert _asks(c, narrow, thread, "plan.md") == (None,)  # shown the file while it covers it
    found = c.backend.get_node(thread.id)  # as a door finds it, before the lock
    c.backend.put_node(dataclasses.replace(found, parent=c.other.id))  # moved meanwhile
    held = len(c.backend.list_uploads(principal=narrow.id))
    with pytest.raises(StoreError):
        _asks(c, narrow, found, "plan.md")
    assert len(c.backend.list_uploads(principal=narrow.id)) == held
    with pytest.raises(StoreError):
        _add(c, narrow, "plan.md", TWO, scope=c.backend.get_node(thread.id))


def test_an_open_into_a_place_gone_since_it_was_found_records_nothing(c):
    gone = Node(id=ulid(), type="thread", name="gone", parent=c.plans.id)  # never stored
    before, seq = len(c.backend.list_uploads()), _seq(c)
    with pytest.raises(StoreError):
        _asks(c, c.owner, gone, "plan.md")
    assert len(c.backend.list_uploads()) == before
    assert not [r for r in c.backend.list_uploads() if r["scope"] == gone.id]
    assert _seq(c) == seq


def test_the_door_answers_an_open_refused_under_its_lock_as_any_refused_open(c, door,
                                                                            monkeypatch):
    before = len(c.backend.list_uploads())
    # The door's lookup still finds the place; under the lock its caller no longer covers it.
    monkeypatch.setattr(c.store, "covers_now", lambda token, node: False)
    r1 = _open(door, c.owner, c.plans.id, "x.md")
    e1 = c.ledger.tail(1)[-1]
    assert (r1.status_code, r1.json()) == (404, {"error": "not_found"})
    # The same token, refused at the door's lookup for the same place.
    monkeypatch.setattr(c.trust, "covers", lambda token, node: False)
    r2 = _open(door, c.owner, c.plans.id, "x.md")
    e2 = c.ledger.tail(1)[-1]
    assert (r1.status_code, r1.content) == (r2.status_code, r2.content)
    assert ({k: v for k, v in r1.headers.items() if k != "date"}
            == {k: v for k, v in r2.headers.items() if k != "date"})
    assert e1["event"] == e2["event"] == "context.fetch" and e1["seq"] < e2["seq"]
    chained = {"seq", "ts", "hash", "prev_hash"}  # each entry's own place in the chain
    assert ({k: v for k, v in e1.items() if k not in chained}
            == {k: v for k, v in e2.items() if k not in chained})
    assert len(c.backend.list_uploads()) == before  # neither call recorded an upload


def test_a_caller_shown_no_file_is_told_of_none_and_two_of_a_name_are_never_replaced(c, door):
    blind = _mint(c, ["remember"])  # without `fetch` it is shown nothing
    first = _save(door, c.owner, c.plans.id, "plan.md")
    second = _save(door, blind, c.plans.id, "plan.md", TWO)  # so it is told of none, and saves
    r = _open(door, c.owner, c.plans.id, "plan.md", TWO)
    assert (r.status_code, r.content) == taken(None)
    for asked in (first, second):
        assert _asks(c, c.owner, c.plans, "plan.md", asked) == (None,)
    assert c.store.get(first) is not None and c.store.get(second) is not None


def test_a_quarantined_file_and_a_removed_one_hold_no_name(c, door):
    gone = _save(door, c.owner, c.plans.id, "gone.md")
    assert door.delete(f"/v1/items/{gone}", headers=_auth(c.owner)).status_code == 200
    held = _save(door, c.owner, c.plans.id, "held.md")
    c.trust.quarantine(c.store.get(held), token=c.owner, actor=OWNER, reason="x")
    assert _open(door, c.owner, c.plans.id, "gone.md", TWO).status_code == 200
    assert _open(door, c.owner, c.plans.id, "held.md", TWO).status_code == 200


def test_an_agent_replaces_only_the_file_its_own_upload_wrote(c, door):
    c.uploads.agents_replace = True  # rest.md §4.4: what runs once the hold is lifted
    one, two = _mint(c), _mint(c)
    mine = _save(door, one, c.plans.id, "notes.md")
    # Another agent is shown the file, and may not replace it, asked or not.
    r = _open(door, two, c.plans.id, "notes.md", TWO)
    assert (r.status_code, r.content) == taken(None)
    assert _asks(c, two, c.plans, "notes.md", mine) == (None,)
    # Its own agent is told it may, and nothing is replaced until it asks.
    r = _open(door, one, c.plans.id, "notes.md", TWO)
    assert (r.status_code, r.content) == taken(mine) and c.store.get(mine) is not None
    seq = _seq(c)
    new = _add(c, one, "notes.md", TWO, replace=mine)
    assert c.store.get(mine) is None and new.status == "unverified"
    tomb = next(e for e in _since(c, seq) if e["event"] == "item.tombstone")
    assert (tomb["principal"], tomb["subject"], tomb["details"]["replaced_by"]) == (
        "client", mine, new.id)
    # A person's file of that name is never an agent's to replace.
    theirs = _save(door, c.owner, c.other.id, "notes.md")
    assert _asks(c, one, c.other, "notes.md", theirs) == (None,)
    assert c.store.get(theirs) is not None


@pytest.mark.parametrize("act", ["promoted", "moved", "copied"])
def test_only_a_persons_promoting_an_agents_file_ends_its_replace(c, door, act):
    c.uploads.agents_replace = True  # rest.md §4.4: what runs once the hold is lifted
    one = _mint(c)
    mine = _save(door, one, c.plans.id, "notes.md")
    if act == "promoted":
        c.trust.promote(c.store.get(mine), token=c.owner, actor=OWNER)
        assert _asks(c, one, c.plans, "notes.md", mine) == (None,)
    elif act == "moved":  # it is still its agent's to replace, where it now sits
        c.trust.move(c.store.get(mine), c.other, token=c.owner, actor=OWNER)
        assert _asks(c, one, c.other, "notes.md") == (mine,)
    else:  # a copy is no file an upload of the agent's wrote, and it outlives the file's replace
        r = door.post(f"/v1/items/{mine}/copy", headers=_auth(c.owner), json={"to": c.other.id})
        copy = r.json()["item"]
        assert _asks(c, one, c.other, "notes.md", copy["id"]) == (None,)
        _add(c, one, "notes.md", TWO, replace=mine)
        assert c.store.get(mine) is None and c.blobs.exists(copy["content"]["sha256"])


def test_an_agents_replaced_bytes_go_to_the_place_for_deleted_bytes_unless_the_new_file_has_them(c):
    c.uploads.agents_replace = True  # rest.md §4.4: what runs once the hold is lifted
    agent = c.agent()
    old = _add(c, agent, "state.bin", b"first")
    seq = _seq(c)
    same = _add(c, agent, "state.bin", b"first", replace=old.id)  # the same bytes, a new id
    assert c.store.get(old.id) is None and c.blobs.exists(same.content["sha256"])
    assert "blob.delete" not in [e["event"] for e in _since(c, seq)]
    seq = _seq(c)
    _add(c, agent, "state.bin", b"second", replace=same.id)
    gone = [e for e in _since(c, seq) if e["event"] == "blob.delete"]
    assert [e["subject"] for e in gone] == [same.content["sha256"]]
    assert not c.blobs.exists(same.content["sha256"])


def test_a_tool_replaces_only_what_its_callers_own_upload_wrote_whoever_calls_it(c):
    """A save through a tool is held to the agent's rule (`own`), a person's included."""
    c.uploads.agents_replace = True  # rest.md §4.4: what runs once the hold is lifted
    theirs = _add(c, c.agent(), "plan.md", ONE)
    with pytest.raises(FileNameTaken) as refused:
        _add(c, c.owner, "plan.md", TWO, replace=theirs.id, own=True)
    assert refused.value.replace is None and c.store.get(theirs.id) is not None
    mine = _add(c, c.owner, "mine.md", ONE)
    with pytest.raises(FileNameTaken) as refused:
        _add(c, c.owner, "mine.md", TWO, own=True)
    assert refused.value.replace == mine.id
    _add(c, c.owner, "mine.md", TWO, replace=mine.id, own=True)
    assert c.store.get(mine.id) is None
    # At the door the same person removes the agent's file by replacing it, as they could by hand.
    _add(c, c.owner, "plan.md", TWO, replace=theirs.id)
    assert c.store.get(theirs.id) is None


def test_a_file_a_capture_puts_in_a_thread_of_its_own_is_held_against_nothing(c, tmp_path):
    file = tmp_path / "plan.md"
    file.write_bytes(ONE)
    kw = {"token": c.owner, "actor": OWNER, "principal": "interactive"}
    first = c.store.add(file=file, **kw)
    second = c.store.add(file=file, **kw)  # no place named: each opens its own inbox thread
    assert first.scope != second.scope
    # Named into one place, the second is refused, and replaces the first where it names it;
    # a replace asked where no file has the name is a save like any other.
    one = c.store.add(file=file, scope=c.plans, replace=NO_ITEM, **kw)
    assert "replaces" not in c.ledger.tail(1)[-1]["details"]
    with pytest.raises(FileNameTaken) as refused:
        c.store.add(file=file, scope=c.plans, **kw)
    assert refused.value.replace == one.id
    two = c.store.add(file=file, scope=c.plans, replace=one.id, **kw)
    assert c.store.get(one.id) is None and c.store.get(two.id) is not None


def test_the_terminal_refuses_a_second_file_of_a_name_in_one_place(c, tmp_path, monkeypatch,
                                                                    capsys):
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    (tmp_path / "plan.md").write_bytes(ONE)
    assert main(["add", str(tmp_path / "plan.md"), "--scope", "plans"]) == 0
    capsys.readouterr()
    assert main(["add", str(tmp_path / "plan.md"), "--scope", "plans"]) != 0
    assert "a file of that name is already there" in "".join(capsys.readouterr())
    assert len(c.backend.query([c.plans.id], kinds=["artifact"])) == 1


@pytest.mark.parametrize(("given", "kind"), [("file", "memory"), ("file", "rule"),
                                             ("text", "artifact")])
def test_the_terminal_saves_a_file_only_as_an_artifact_and_text_only_under_a_text_kind(
        c, tmp_path, monkeypatch, capsys, given, kind):
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    here = tmp_path / "elsewhere"
    here.mkdir()
    monkeypatch.chdir(here)
    (here / "plan.md").write_bytes(ONE)
    what = str(here / "plan.md") if given == "file" else "a note"
    seq = _seq(c)
    assert main(["add", what, "--kind", kind, "--scope", "plans"]) != 0
    assert "a file is saved as an artifact" in "".join(capsys.readouterr())
    assert _seq(c) == seq and c.backend.query([c.plans.id]) == []
    assert not c.blobs.exists(hashlib.sha256(ONE).hexdigest())
    assert main(["add", str(here / "plan.md"), "--kind", "artifact", "--scope", "plans"]) == 0
    assert [i.kind for i in c.backend.query([c.plans.id])] == ["artifact"]


def test_the_store_writes_text_under_a_text_kind_and_a_file_only_as_an_artifact(c, tmp_path):
    file = tmp_path / "plan.md"
    file.write_bytes(ONE)
    kw = {"scope": c.plans, "token": c.owner, "actor": OWNER, "principal": "interactive"}
    for mixed in ({"file": file, "kind": "memory"}, {"body": "x", "kind": "artifact"},
                  {"body": "x", "file": file, "kind": "memory"},
                  {"body": "x", "file": file, "kind": "artifact"}):
        seq = _seq(c)
        with pytest.raises(StoreError):
            c.store.add(**mixed, **kw)
        assert _seq(c) == seq and c.backend.query([c.plans.id]) == []
        assert not c.blobs.exists(hashlib.sha256(ONE).hexdigest())
    assert c.store.add(file=file, **kw).kind == "artifact"
    assert c.store.add(body="x", **kw).kind == "memory"
