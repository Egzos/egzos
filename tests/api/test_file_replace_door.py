# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.4, "Two files in one place do not have the same name" (v0.7 §AT), at the doors that
take a replace: the open's and the item's `replace`, an item's id, which replaces only the file it
names; the item's `name`, under which a refused save goes on; `egzoscore add --replace`; and the
count of what an agent's own save replaced toward its bound, for the 30 days its bytes wait."""

from __future__ import annotations

import hashlib

import pytest
import test_file_name_taken as rule

from egzos.cli import main
from egzos.container import OWNER
from egzos.store.uploads import TooManyBytes

c, door = rule.c, rule.door
ONE, TWO, NO_ITEM, taken = rule.ONE, rule.TWO, rule.NO_ITEM, rule.taken
_auth, _mint, _add, _seq, _since = rule._auth, rule._mint, rule._add, rule._seq, rule._since
_save = rule._save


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


def test_a_replace_named_at_the_open_and_at_the_item_replaces_that_file(c, door):
    old = _save(door, c.owner, c.plans.id, "plan.md")
    upload = _staged(door, c.owner, c.plans.id, "Plan.md", replace=old)  # past the open's check
    r = _item(door, c.owner, upload)  # the item's step decides, and it was not asked there
    assert (r.status_code, r.content) == taken(old) and c.store.get(old) is not None
    seq = _seq(c)
    new = _item(door, c.owner, upload, replace=old).json()["item"]
    assert c.store.get(old) is None and new["trust"]["status"] == "unverified"
    entries = {e["event"]: e for e in _since(c, seq)}
    assert entries["item.add"]["details"]["replaces"] == old
    assert entries["item.tombstone"]["details"]["replaced_by"] == new["id"]


def test_a_replace_that_names_another_file_or_none_is_answered_as_a_save_without_one(c, door):
    seen = _save(door, c.owner, c.plans.id, "plan.md")
    assert door.delete(f"/v1/items/{seen}", headers=_auth(c.owner)).status_code == 200
    since = _save(door, c.owner, c.plans.id, "plan.md", b"another file, saved meanwhile\n")
    for asked in (seen, NO_ITEM):
        r = _open(door, c.owner, c.plans.id, "plan.md", replace=asked)
        assert (r.status_code, r.content) == taken(since)
    assert c.store.get(since) is not None
    # Where no file has the name, a save that says replace is a save.
    assert _open(door, c.owner, c.other.id, "plan.md", replace=NO_ITEM).status_code == 200


@pytest.mark.parametrize("value", [True, False, 1, None, "", [NO_ITEM]])
def test_replace_is_an_items_id_or_left_out(c, door, value):
    assert _open(door, c.owner, c.plans.id, "plan.md", replace=value).status_code == 400
    upload = _open(door, c.owner, c.plans.id, "plan.md").json()["upload"]
    assert _item(door, c.owner, upload, replace=value).status_code == 400


@pytest.mark.parametrize("field", ["replace", "name"])
def test_replace_and_name_ride_only_beside_an_upload(c, door, field):
    r = door.post("/v1/items", headers=_auth(c.owner),
                  json={"body": "a note", "scope": c.plans.id, field: "plan.md"})
    assert r.status_code == 400


def test_a_save_refused_at_its_item_goes_on_under_another_name(c, door):
    old = _save(door, c.owner, c.plans.id, "plan.md")
    upload = _staged(door, c.owner, c.plans.id, "other.md")
    r = _item(door, c.owner, upload, name="Plan.md")  # a name given at the item is held too
    assert (r.status_code, r.content) == taken(old)
    assert _item(door, c.owner, upload, name="a\nb").status_code == 400  # a file's name's rule
    new = _item(door, c.owner, upload, name="plan (2).md").json()["item"]
    assert new["content"]["filename"] == "plan (2).md"
    record = c.backend.get_upload(upload)
    assert (record["name"], record["opened_as"]) == ("plan (2).md", "other.md")


def test_an_agent_replaces_its_own_file_at_the_door_and_no_other(c, door):
    c.uploads.agents_replace = True  # rest.md §4.4: what runs once the hold is lifted
    one, two = _mint(c), _mint(c)
    mine = _save(door, one, c.plans.id, "notes.md")
    r = _open(door, two, c.plans.id, "notes.md", replace=mine)
    assert (r.status_code, r.content) == taken(None)
    seq = _seq(c)
    new = _item(door, one, _staged(door, one, c.plans.id, "notes.md", replace=mine),
                replace=mine).json()["item"]
    tomb = next(e for e in _since(c, seq) if e["event"] == "item.tombstone")
    assert (tomb["principal"], tomb["subject"], tomb["details"]["replaced_by"]) == (
        "client", mine, new["id"])


def test_what_an_agents_own_save_replaced_counts_toward_its_bound_for_thirty_days(c):
    c.uploads.agents_replace = True  # rest.md §4.4: what runs once the hold is lifted
    now = [c.uploads.clock()]
    c.uploads.clock = lambda: now[0]
    agent = c.agent()
    old = _add(c, agent, "state.bin", b"x" * 60)
    same = _add(c, agent, "state.bin", b"x" * 60, replace=old.id)  # the same bytes wait nowhere
    assert c.uploads.kept_bytes(agent) == 60
    new = _add(c, agent, "state.bin", b"y" * 40, replace=same.id)
    assert c.uploads.kept_bytes(agent) == 100  # the 40 it holds and the 60 that wait
    with pytest.raises(TooManyBytes):  # so saving again and again takes no more room
        _add(c, agent, "more.bin", b"z" * 10, kept_max=105)
    now[0] += 30 * 86400 - 1
    assert c.uploads.kept_bytes(agent) == 100
    now[0] += 1
    assert c.uploads.kept_bytes(agent) == 40
    # A file a person's save replaced makes room at once, as a person's removal does.
    _add(c, c.owner, "state.bin", b"z" * 5, replace=new.id)
    assert c.uploads.kept_bytes(agent) == 0


def test_the_terminal_replaces_only_where_asked_and_only_what_it_could_remove(c, tmp_path,
                                                                              monkeypatch, capsys):
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    file = tmp_path / "plan.md"
    file.write_bytes(ONE)
    add = ["add", str(file), "--scope", "plans"]
    assert main(add) == 0
    first = c.backend.query([c.plans.id], kinds=["artifact"])[0]
    capsys.readouterr()
    assert main(add) != 0 and "or pass --replace" in "".join(capsys.readouterr())
    assert main([*add, "--replace"]) == 0
    second = c.backend.query([c.plans.id], kinds=["artifact"])
    assert [i.id for i in second] != [first.id] and len(second) == 1
    # A file a person promoted is removed only at the door, with the confirm: never replaced.
    c.trust.promote(second[0], token=c.owner, actor=OWNER)
    capsys.readouterr()
    assert main([*add, "--replace"]) != 0
    assert "or pass --replace" not in "".join(capsys.readouterr())
    assert c.store.get(second[0].id).status == "verified"
