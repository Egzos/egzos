# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""What `egzoscore trust pending` and `ls` serve a token that may read less than everything:
`trust pending` the items in places it covers and the proposals it decides over, `ls` only what it
covers and holds `fetch` for; the rest is absent (capabilities.md §6). And
`credential rm`, which removes a credential only as it stands under the lock (rest.md §4.3)."""

from __future__ import annotations

import json

import pytest

from egzos.cli import main
from egzos.container import OWNER, Container

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("EGZOS_HOME", str(tmp_path / ".egzos"))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    return tmp_path / ".egzos"


def test_an_invocations_context_does_not_outlive_it(home):
    """#337: `_container` registers its close on the running invocation's context alone, so none
    is kept once the invocation has ended."""
    from egzos import cli

    assert main(["ls"]) == 0
    assert "ctx" not in cli._state


def _json(capsys, argv):
    capsys.readouterr()
    code = main(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)


def _without_fetch(c, token):
    stored = c.backend.get_token(token.id)
    stored.capabilities = [x for x in stored.capabilities if x != "fetch"]
    c.backend.put_token(stored)


def _proposal(c, pid, frm, to, item):
    c.backend.put_proposal({
        "id": pid, "status": "open", "kind": "move", "items": [item.id], "from": frm.id,
        "to": to.id, "from_path": c.nodes.path(frm), "to_path": c.nodes.path(to), "audience": [],
        "audience_delta": [], "blast_radius": 0, "manifest": "m", "reason": "r",
        "proposed_by": {"actor": OWNER, "principal": "interactive", "client": "cli"},
        "created_at": "2026-11-29T00:00:00Z"})


@pytest.fixture
def two_projects(home):
    c = Container(home)
    owner = c.auth.interactive_token()
    a = c.nodes.create("project", "alpha", c.nodes.user_root(), token=owner, **KW)
    b = c.nodes.create("project", "beta", c.nodes.user_root(), token=owner, **KW)
    t = c.nodes.create("thread", "inner", a, token=owner, **KW)
    in_a = c.store.add(body="in alpha", scope=a, token=owner, **KW)
    in_b = c.store.add(body="in beta", scope=b, token=owner, **KW)
    _proposal(c, "p-inside", a, t, in_a)
    _proposal(c, "p-across", a, b, in_a)
    narrow = c.auth.mint(principal="interactive", owner=OWNER, client="tab", role="admin",
                         scopes=[a.id], actor=OWNER, by_principal="interactive")
    return c, narrow, in_a, in_b


def test_trust_pending_shows_only_what_the_token_reads_or_decides(two_projects, capsys,
                                                                   monkeypatch):
    c, narrow, in_a, in_b = two_projects
    code, out = _json(capsys, ["trust", "pending"])  # the owner sees the whole queue
    assert code == 0 and {i["id"] for i in out["items"]} == {in_a.id, in_b.id}
    assert {p["id"] for p in out["proposals"]} == {"p-inside", "p-across"}
    monkeypatch.setenv("EGZOS_TOKEN", narrow.secret)
    code, out = _json(capsys, ["trust", "pending"])
    assert code == 0 and [i["id"] for i in out["items"]] == [in_a.id]
    assert [p["id"] for p in out["proposals"]] == ["p-inside"]
    entry = c.ledger.tail(1)[0]["details"]
    assert entry["items"] == [in_a.id] and entry["proposals"] == ["p-inside"]
    assert entry["withheld"] == 0
    capsys.readouterr()
    assert main(["trust", "pending"]) == 0
    text = capsys.readouterr().out
    assert in_b.id not in text and "p-across" not in text and "beta" not in text


def _ls_answers(c, capsys, monkeypatch, token):
    """What `ls --scope alpha`, `ls` and `ls --inbox` answer this token, and what each appends."""
    monkeypatch.setenv("EGZOS_TOKEN", token.secret)
    seen = []
    for argv in (["ls", "--scope", "project:alpha"], ["ls"], ["ls", "--inbox"]):
        before = len(c.ledger.tail(1000))
        code, out = _json(capsys, argv)
        appended = [e["details"] for e in c.ledger.tail(1000)[before:]]
        seen.append((code, out, [(e["view"], e["items"], e["withheld"]) for e in appended]))
    return seen


def test_ls_fetch_and_find_show_no_inline_that_is_not_exact(home, capsys, tmp_path):
    """context-item.md §3 (#407): a lossy `inline` an older container stored is left off in
    `--json`, as the door leaves it off; an exact one stays."""
    c = Container(home)
    owner = c.auth.interactive_token()
    a = c.nodes.create("project", "alpha", c.nodes.user_root(), token=owner, **KW)
    (tmp_path / "old.txt").write_bytes(b"caf\xe9")
    (tmp_path / "new.txt").write_bytes("café".encode())
    old = c.store.add(file=tmp_path / "old.txt", scope=a, token=owner, **KW)
    new = c.store.add(file=tmp_path / "new.txt", scope=a, token=owner, **KW)
    old.content["inline"] = b"caf\xe9".decode("utf-8", errors="replace")  # as stored before #407
    c.backend.put(old)
    c.close()
    _, listed = _json(capsys, ["ls", "--scope", "project:alpha"])
    _, fetched = _json(capsys, ["fetch", "project:alpha"])
    _, found = _json(capsys, ["find", "kind:artifact"])
    for rows in (listed, [e["item"] for e in fetched["items"]], found):
        by_id = {r["id"]: r["content"] for r in rows}
        assert "inline" not in by_id[old.id] and by_id[new.id]["inline"] == "café"


def test_ls_answers_a_token_without_fetch_as_one_that_covers_nothing(home, capsys, monkeypatch):
    c = Container(home)
    owner = c.auth.interactive_token()
    a = c.nodes.create("project", "alpha", c.nodes.user_root(), token=owner, **KW)
    c.store.add(body="in alpha", scope=a, token=owner, **KW)
    c.store.add(body="captured", token=owner, **KW)
    beta = c.nodes.create("project", "beta", c.nodes.user_root(), token=owner, **KW)
    elsewhere = c.auth.mint(principal="client", owner=OWNER, client="far", role="reader",
                            scopes=[beta.id], actor=OWNER, by_principal="interactive")
    blind = c.auth.mint(principal="client", owner=OWNER, client="blind", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    _without_fetch(c, blind)
    uncovered = _ls_answers(c, capsys, monkeypatch, elsewhere)
    assert uncovered[0][:2] == (1, {"error": "scope not found"}) and uncovered[0][2] == []
    assert uncovered[1][1] == [] and uncovered[2][1] == []
    assert _ls_answers(c, capsys, monkeypatch, blind) == uncovered


def test_ls_and_find_rows_keep_the_places_id_and_add_its_path(home, capsys):
    """#524: a row's `scope` is the id of the place the item is in, as the item itself says, and
    `path` is that place's path, as `cd` and `pwd` answer both; the text shows the path."""
    c = Container(home)
    owner = c.auth.interactive_token()
    a = c.nodes.create("project", "alpha", c.nodes.user_root(), token=owner, **KW)
    t = c.nodes.create("thread", "inner", a, token=owner, **KW)
    in_a = c.store.add(body="river one", scope=a, promote=True, token=owner, **KW)
    in_t = [c.store.add(body=f"river {n}", scope=t, promote=True, token=owner, **KW)
            for n in (2, 3)]
    captured = c.store.add(body="river four", token=owner, **KW)
    queue = c.backend.get_node(c.backend.get(captured.id).scope)
    at = {a.id: c.nodes.path(a), t.id: c.nodes.path(t), queue.id: c.nodes.path(queue)}
    c.close()
    assert at[t.id] == at[a.id] + "/thread:inner" and len(set(at.values())) == 3

    def rows(argv):
        code, out = _json(capsys, argv)
        assert code == 0
        return {(r["id"], r["scope"], r["path"]) for r in out}, out

    listed, raw = rows(["ls", "--scope", at[t.id]])
    assert listed == {(i.id, t.id, at[t.id]) for i in in_t}
    assert raw[0]["kind"] == "memory" and raw[0]["content"]["body"].startswith("river")
    assert rows(["ls", "--inbox"])[0] == {(captured.id, queue.id, at[queue.id])}
    found, raw = rows(["find", "river"])
    assert found == {(in_a.id, a.id, at[a.id]), *((i.id, t.id, at[t.id]) for i in in_t),
                     (captured.id, queue.id, at[queue.id])}
    assert sorted(r["n"] for r in raw) == [1, 2, 3, 4]
    capsys.readouterr()
    assert main(["ls", "--scope", at[t.id]]) == 0
    assert capsys.readouterr().out.count(f" {at[t.id]}  ") == 2


def test_ls_works_a_places_path_out_once_however_many_items_it_lists(home, capsys,
                                                                      monkeypatch):
    """#524: one place's path is read once for a listing, not twice for every item in it."""
    from egzos.backends.sqlite import SqliteBackend

    c = Container(home)
    owner = c.auth.interactive_token()
    a = c.nodes.create("project", "alpha", c.nodes.user_root(), token=owner, **KW)
    few = c.nodes.create("thread", "few", a, token=owner, **KW)
    many = c.nodes.create("thread", "many", a, token=owner, **KW)
    c.store.add(body="one", scope=few, token=owner, **KW)
    for n in range(5):
        c.store.add(body=f"note {n}", scope=many, token=owner, **KW)
    paths = {name: c.nodes.path(node) for name, node in (("few", few), ("many", many))}
    c.close()
    read: list[str] = []
    real = SqliteBackend.get_node

    def counting(self, node_id):
        read.append(node_id)
        return real(self, node_id)

    monkeypatch.setattr(SqliteBackend, "get_node", counting)
    counts = {}
    for name, held in (("few", 1), ("many", 5)):
        for argv in (["--json", "ls", "--scope", paths[name]], ["ls", "--scope", paths[name]]):
            read.clear()
            capsys.readouterr()
            assert main(argv) == 0
            said = capsys.readouterr().out
            assert said.count(paths[name]) == held
            counts[name, argv[0]] = len(read)
    assert len(set(counts.values())) == 1, counts  # the same reads for one item and for five


def test_credential_rm_reads_again_under_the_lock(home, capsys, monkeypatch):
    c = Container(home)
    c.backend.put_credential({
        "id": "cred-1", "person": "user:alice", "credential_id": "x", "public_key": "y",
        "sign_count": 0, "rp_id": "egzos.io", "name": "phone", "created_at": "2026-11-29T00:00:00Z",
        "last_used": None, "removed": False})
    real_get = type(c.backend).get_credential
    raced = []

    def get_credential(self, credential_id):
        seen = real_get(self, credential_id)
        if not raced:  # another removal lands between this first read and the lock
            raced.append(True)
            other = Container(home)
            other.confirm.remove(other.auth.interactive_token(), seen)
        return seen

    monkeypatch.setattr(type(c.backend), "get_credential", get_credential)
    code, out = _json(capsys, ["credential", "rm", "cred-1"])
    assert code == 1 and out == {"error": "no credential with that id"}
    removals = [e for e in Container(home).ledger.tail(50) if e["event"] == "identity.credential"]
    assert len(removals) == 1


def test_trust_pending_shows_the_uploads_and_staged_lists_the_door_shows(
        two_projects, capsys, monkeypatch, older_agent_file):
    # rest.md §4.1 item 9: the command's four parts are GET /v1/pending's, by the same function.
    import hashlib
    import time

    import egzos.cli as cli
    from egzos.ledger import attributed

    c, narrow, in_a, in_b = two_projects
    beta = c.backend.get_node(in_b.scope)
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=[beta.id], actor=OWNER, by_principal="interactive")
    staged = older_agent_file(c.uploads, agent, beta, b"old bytes", name="old.txt").id
    with attributed(c.auth.interactive_token()):
        owner = c.auth.interactive_token()
        left = c.uploads.open(owner, scope=beta, name="left.txt", mime="text/plain", size=4,
                              sha256=hashlib.sha256(b"left").hexdigest())
        assert c.uploads.put(owner, left["id"], b"left") == "staged"
    opened = cli._container

    def later():  # 31 days on: the upload has lapsed, the file is past its retention
        box = opened()
        box.uploads.clock = lambda: time.time() + 31 * 86400
        return box

    monkeypatch.setattr(cli, "_container", later)
    code, out = _json(capsys, ["trust", "pending"])
    assert code == 0 and set(out) == {"items", "proposals", "uploads", "staged"}
    assert [i["id"] for i in out["staged"]] == [staged]
    assert staged not in [i["id"] for i in out["items"]]
    assert [u["upload"] for u in out["uploads"]] == [left["id"]]
    assert set(out["uploads"][0]) == {"upload", "name", "size", "sha256", "scope", "opened_at"}
    entry = c.ledger.tail(1)[0]["details"]
    assert (entry["staged"], entry["uploads"]) == ([staged], [left["id"]])
    capsys.readouterr()
    assert main(["trust", "pending"]) == 0
    text = capsys.readouterr().out
    assert "uploads never written into an item:" in text and left["id"] in text
    assert "files staged past retention" in text and staged in text and "old.txt" in text
    monkeypatch.setenv("EGZOS_TOKEN", narrow.secret)  # covers alpha only: neither, no count
    code, out = _json(capsys, ["trust", "pending"])
    assert (out["uploads"], out["staged"]) == ([], [])
    entry = c.ledger.tail(1)[0]["details"]
    assert (entry["staged"], entry["uploads"]) == ([], [])


def test_trust_pending_and_a_decision_show_a_place_by_the_name_it_bears_now(
        two_projects, capsys, monkeypatch):
    """rest.md §4.5: the command line shows a proposal's places as their ids stand now."""
    from egzos.authz.presence import Presence, build_act

    c, _narrow, _in_a, _in_b = two_projects
    beta = c.backend.get_node(c.backend.get_proposal("p-across")["to"])
    beta.name = "gamma"
    c.backend.put_node(beta)
    code, out = _json(capsys, ["trust", "pending"])
    [across] = [p for p in out["proposals"] if p["id"] == "p-across"]
    assert code == 0 and across["to_path"].endswith("project:gamma")
    assert main(["trust", "pending"]) == 0
    text = capsys.readouterr().out
    assert "project:gamma" in text and "project:beta" not in text
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "300")
    owner = c.auth.interactive_token()
    act = build_act(c, "p-across", token=owner)
    Presence(c).record(act, via="tap", outcome="approved", windowed=True)
    code, out = _json(capsys, ["trust", "deny", "p-across"])
    assert code == 0 and out["status"] == "denied" and out["to_path"].endswith("project:gamma")
    assert c.backend.get_proposal("p-across")["to_path"].endswith("project:beta")
