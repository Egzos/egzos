# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A listing of places (rest.md §4.1 item 5), a place named by its path, and a place's audience
read the places' parents once for all of them: the number of store calls stays the same as the
cloud grows, for a caller over everything and for one whose access names some places."""

from __future__ import annotations

import asyncio
import json

import pytest
import test_remove_place_size as size
from fastapi.testclient import TestClient
from mcp import Client

from egzos._ids import ulid
from egzos.api.app import create_app
from egzos.container import OWNER, Container
from egzos.mcp.server import build
from egzos.model import Node

KW = {"actor": OWNER, "principal": "interactive"}


def _cloud(tmp_path, projects, threads):
    """`projects` projects of `threads` threads each; a token over everything and one whose
    access names the first three projects."""
    c = Container(tmp_path)
    c.owner = c.init()
    root = c.nodes.user_root()
    made = []
    for p in range(projects):
        top = c.nodes.create("project", f"p{p}", root, token=c.owner, **KW)
        made.append((top, [c.nodes.create("thread", f"t{t}", top, token=c.owner, **KW)
                           for t in range(threads)]))
    tokens = {}
    for who, scopes in (("wide", ["*"]), ("narrow", [top.id for top, _ in made[:3]])):
        tokens[who] = c.auth.mint(principal="client", owner=OWNER, client=who, role="contributor",
                                  scopes=scopes, actor=OWNER, by_principal="interactive")
    return c, made, tokens


def _counted(c, monkeypatch, run):
    with monkeypatch.context() as m:
        seen = size._calls(c, m)
        out = run()
        return seen[0], out


def _tool(c, token, arguments):
    async def go():
        async with Client(build(c, lambda: token)) as client:
            return await client.call_tool("egzos_places", arguments)
    return json.loads(asyncio.run(go()).content[0].text)


def _cases(c, door, made, t):
    auth, under = {"Authorization": f"Bearer {t.secret}"}, made[1][0].id
    return {
        "scopes": lambda: door.get("/v1/scopes", headers=auth).json(),
        "scopes_under": lambda: door.get(f"/v1/scopes?under={under}", headers=auth).json(),
        "tree": lambda: door.get("/v1/scopes?tree=1", headers=auth).json(),
        "tree_under": lambda: door.get(f"/v1/scopes?tree=1&under={under}", headers=auth).json(),
        "tool": lambda: _tool(c, t, {}),
        "tool_under": lambda: _tool(c, t, {"under": under}),
        "save_by_path": lambda: door.post("/v1/items", headers=auth, json={
            "body": "a note", "scope": "project:p1/thread:t0"}).status_code,
        "audience": lambda: c.trust.audience(made[1][1][0]),
    }


def counts(tmp_path, projects, threads, monkeypatch):
    """Store calls per case, and what each case answered."""
    c, made, tokens = _cloud(tmp_path, projects, threads)
    door = TestClient(create_app(c))
    out = {}
    for who, t in tokens.items():
        for name, run in _cases(c, door, made, t).items():
            out[(who, name)] = _counted(c, monkeypatch, run)
    return out


@pytest.mark.parametrize("who", ["wide", "narrow"])
def test_listings_and_a_path_read_the_same_number_of_times_as_the_cloud_grows(
        tmp_path, monkeypatch, who):
    small = counts(tmp_path / "s", 4, 3, monkeypatch)
    large = counts(tmp_path / "l", 10, 9, monkeypatch)
    for (w, name), (n, _) in small.items():
        if w == who:
            assert n == large[(w, name)][0], (who, name, n, large[(w, name)][0])


def test_audience_reads_the_places_path_up_once_for_every_token(tmp_path, monkeypatch):
    c, made, tokens = _cloud(tmp_path, 3, 1)
    deep = made[1][1][0]
    for i in range(2, 5):
        deep = c.nodes.create("thread", f"d{i}", deep, token=c.owner, **KW)
    for top, _ in made:
        c.auth.mint(principal="client", owner=OWNER, client="more", role="reader",
                    scopes=[top.id], actor=OWNER, by_principal="interactive")
    # A person's grant and an agent registered for her, so every kind of access is in the list.
    c.identity.grant_user("alice", name="alice", role="operator", scopes=[made[1][0].id], **KW)
    c.backend.put_agent_registration({
        "client_id": "a1", "sub": "alice", "name": "a1", "kind": "agent",
        "scopes": [made[1][0].id], "capabilities": ["fetch", "remember"],
        "created_at": "2026-10-23T00:00:00Z", "revoked": False})
    every = [*c.backend.list_tokens(), *c.trust.principals()]
    assert {t.principal for t in every} >= {"client", "interactive"} and len(every) >= 8
    want = sorted(t.id for t in every if c.trust.covers(t, deep))

    def reads():
        with monkeypatch.context() as m:
            asked = []
            real = c.backend.get_node
            m.setattr(c.backend, "get_node", lambda i: asked.append(i) or real(i))
            return c.trust.audience(deep), asked

    got, asked = reads()
    assert [a["token"] for a in got] == want
    for top, _ in made:  # more tokens that name a place above it: no more reads of its path up
        c.auth.mint(principal="client", owner=OWNER, client="again", role="reader",
                    scopes=[top.id], actor=OWNER, by_principal="interactive")
    more, asked_again = reads()
    assert len(more) > len(got) and len(asked_again) == len(asked), (asked, asked_again)
    # The whole list, every field in order, as each token asked one place at a time gives it.
    got = more
    with monkeypatch.context() as m:
        m.setattr(c.trust, "covered", lambda t, nodes, known=None: {
            n.id for n in nodes if t.live and (
                "*" in t.scopes or set(t.scopes) & {a.id for a in c.nodes.ancestors(n)})})
        assert c.trust.audience(deep) == got


def test_the_places_a_token_names_read_each_parent_once(tmp_path, monkeypatch):
    from egzos.places import granted

    c, made, _ = _cloud(tmp_path, 2, 6)
    deep = made[0][1][0]
    for i in range(2, 5):
        deep = c.nodes.create("thread", f"d{i}", deep, token=c.owner, **KW)
    named = [*made[0][1], *made[1][1], deep]
    t = c.auth.mint(principal="client", owner=OWNER, client="some", role="reader",
                    scopes=[n.id for n in named], actor=OWNER, by_principal="interactive")
    with monkeypatch.context() as m:
        asked = []
        real = c.backend.get_node
        m.setattr(c.backend, "get_node", lambda i: asked.append(i) or real(i))
        got = granted(c, t)
    assert len(got) == len(named)
    assert len(asked) == len(set(asked)), asked  # each named place and each parent once


# -- the same answers as each place checked and named one at a time ------------------------------
def _before_children(c, token, node):
    inside = [n for n in c.backend.list_nodes(parent=node.id) if c.trust.covers(token, n)]
    return sorted(({**n.to_dict(), "path": c.nodes.path(n)} for n in inside),
                  key=lambda n: n["path"])


def _before_granted(c, token):
    out = []
    for s in dict.fromkeys(token.scopes):
        n = c.backend.get_node(s) if s != "*" else None
        if n and c.trust.covers(token, n):
            above = c.backend.get_node(n.parent) if n.parent else None
            shown = {**n.to_dict(), "path": c.nodes.path(n)}
            if above is None or not c.trust.covers(token, above):
                shown["parent"] = None
            out.append(shown)
    return sorted(out, key=lambda n: n["path"])


def test_listings_and_paths_answer_as_before_for_hidden_twin_removed_and_deep_places(tmp_path):
    from egzos.model import now_iso
    from egzos.places import children, granted
    from egzos.store.nodes import AmbiguousRef

    c, made, tokens = _cloud(tmp_path, 5, 2)
    deep = made[0][1][0]
    for i in range(2, 6):
        deep = c.nodes.create("thread", f"d{i}", deep, token=c.owner, **KW)
    # p4 has t0 twice, stored as a container written before names were held apart (v0.7 §AQ)
    c.backend.put_node(Node(id=ulid(), type="thread", name="t0", parent=made[4][0].id))
    gone = made[2][1][1]
    c.backend.put_node(type(gone).from_dict({**gone.to_dict(), "removed_at": now_iso()}))
    # Stored by hand: a thread whose parent is not there (its path is its own name alone).
    lost = type(gone).from_dict({**made[3][1][0].to_dict(), "id": "01HZZZZZZZZZZZZZZZZZZZZZZA",
                                 "name": "lost", "parent": "01HNOSUCHPARENT"})
    c.backend.put_node(lost)
    edge = c.auth.mint(principal="client", owner=OWNER, client="edge", role="contributor",
                       scopes=[made[0][1][0].id, deep.id, made[4][1][0].id, "nosuch"],
                       actor=OWNER, by_principal="interactive")
    root = c.nodes.user_root()
    for t in [*tokens.values(), edge]:
        for at in [root, made[0][0], made[0][1][0], made[2][0], made[4][0], deep]:
            assert children(c, t, at) == _before_children(c, t, at)
        assert granted(c, t) == _before_granted(c, t)
    assert [n["path"] for n in granted(c, edge)] == [
        "user:self/project:p0/thread:t0", "user:self/project:p0/thread:t0/thread:d2/thread:d3"
        "/thread:d4/thread:d5", "user:self/project:p4/thread:t0"]
    assert [n["parent"] for n in granted(c, edge)][:2] == [None, deep.parent]

    wide, narrow = tokens["wide"], tokens["narrow"]
    assert c.nodes.resolve_ref("d5", narrow).id == deep.id
    assert c.nodes.resolve_ref("p0/t0/d2/d3/d4/d5", wide).id == deep.id
    assert c.nodes.resolve_ref("p4/t0", narrow) is None  # p4 is not covered: absent
    with pytest.raises(AmbiguousRef) as e:
        c.nodes.resolve_ref("p4/t0", wide)
    assert e.value.paths == ["user:self/project:p4/thread:t0"] * 2
    assert c.nodes.resolve_ref("p4/t0", edge).id == made[4][1][0].id  # its twin is not covered
    assert c.nodes.resolve_ref("p2/t1", wide) is None  # removed
    assert c.nodes.resolve_ref(gone.id, wide) is None
    assert c.nodes.resolve_ref("p1/t1", None).id == made[1][1][1].id
    assert c.nodes.resolve_ref("lost", wide).id == lost.id  # found by its own name
    assert c.nodes.resolve_ref("lost", narrow) is None  # nothing it names is on its path up
    assert c.nodes.path(lost, {}) == c.nodes.path(lost) == "thread:lost"


# -- every place under a start in one read (rest.md §4.1 item 5, `?tree=1`) ----------------------
def _walk(c, token, start):
    """What a client assembles from today's listings: the start listing, then the listing under
    every place found, breadth first, each place once; then put in the tree's order."""
    from egzos.places import children, granted

    if start is None and "*" not in token.scopes:
        level = granted(c, token)
    else:
        level = children(c, token, start or c.nodes.user_root())
    found = {}
    while level:
        fresh = [n for n in level if n["id"] not in found]
        found.update((n["id"], n) for n in fresh)
        level = [k for n in fresh for k in children(c, token, c.backend.get_node(n["id"]))]
    return sorted(found.values(), key=lambda n: (n["path"], n["id"]))


def test_one_read_answers_what_the_walk_of_listings_assembles(tmp_path):
    from egzos.model import now_iso
    from egzos.places import tree

    c, made, tokens = _cloud(tmp_path, 4, 2)
    deep = made[0][1][0]
    for i in range(2, 6):  # a thread five levels under the project
        deep = c.nodes.create("thread", f"d{i}", deep, token=c.owner, **KW)
    # p3 has t0 twice, stored as a container written before names were held apart (v0.7 §AQ)
    c.backend.put_node(Node(id=ulid(), type="thread", name="t0", parent=made[3][0].id))
    gone = made[2][1][1]
    c.backend.put_node(type(gone).from_dict({**gone.to_dict(), "removed_at": now_iso()}))
    c.identity.grant_user("bob", name="bob", role="operator",
                          scopes=[made[1][0].id, made[3][0].id], **KW)
    ticked = [made[0][1][0].id, made[2][0].id]  # a thread whose project is not ticked, a project
    c.identity.grant_user("carol", name="carol", role="operator", scopes=["*"], **KW)
    c.backend.put_agent_registration({
        "client_id": "a1", "sub": "carol", "name": "a1", "kind": "agent", "scopes": ticked,
        "capabilities": ["fetch", "remember"], "created_at": "2026-10-23T00:00:00Z",
        "revoked": False})
    person = next(t for t in c.trust.principals() if t.owner == "user:bob"
                  and t.principal == "interactive")
    agent = next(t for t in c.trust.principals() if t.principal == "client")
    callers = {"owner": c.owner, **tokens, "person": person, "agent": agent}
    for who, t in callers.items():
        for start in [None, made[0][0], made[0][1][0], made[3][0], deep]:
            if start is not None and not c.trust.covers(t, start):
                continue
            got = tree(c, t, start)
            assert got == {"nodes": _walk(c, t, start)}, (who, start)
    whole = tree(c, c.owner, None)["nodes"]
    paths = [n["path"] for n in whole]
    assert paths.count("user:self/project:p3/thread:t0") == 2
    assert len({n["id"] for n in whole}) == len(whole)  # each place once
    assert "user:self/project:p2/thread:t1" not in paths  # removed
    assert paths[-1].endswith("project:p3/thread:t1") and any(p.endswith("d5") for p in paths)
    mine = tree(c, agent, None)["nodes"]
    assert {n["id"]: n["parent"] for n in mine if n["id"] in ticked} == {
        ticked[0]: None, ticked[1]: None}  # neither's parent is ticked: null, as `granted`
    assert len(mine) == 2 + 4 + 1  # the thread and the four under it, the project and its live t0


def _answer(door, c, query, auth):
    """A response's status, body and headers, and the entry it appended without its place on the
    chain: what two answers must share to be the same answer."""
    r = door.get(f"/v1/scopes{query}", headers=auth)
    entry = {k: v for k, v in c.ledger.tail(1)[-1].items()
             if k not in ("ts", "seq", "hash", "prev_hash")}
    return r.status_code, r.content, sorted(r.headers.items()), entry


def test_the_tree_is_complete_and_is_refused_as_a_listing_is(tmp_path):
    c, made, tokens = _cloud(tmp_path, 3, 2)
    door = TestClient(create_app(c))
    auth = {"Authorization": f"Bearer {c.owner.secret}"}
    before = len(c.ledger.tail(50))
    whole = door.get("/v1/scopes?tree=1", headers=auth).json()
    assert len(c.ledger.tail(50)) == before + 1  # one read, one entry
    read = c.ledger.tail(1)[-1]
    assert whole == {"nodes": _walk(c, c.owner, None)}
    assert len(whole["nodes"]) == 1 + 3 + 6  # the inbox counted: every place, none left out
    assert (read["event"], read["subject"], read["details"]["read"],
            read["details"]["places"]) == ("context.fetch", c.nodes.user_root().id, "tree", 10)
    for query in ["?tree=0", "?tree=", "?tree=1&tree=1", "?tree=1&deep=1"]:
        assert door.get(f"/v1/scopes{query}", headers=auth).status_code == 400, query
    other = c.auth.mint(principal="client", owner=OWNER, client="w", role="contributor",
                        scopes=[made[0][0].id], actor=OWNER, by_principal="interactive")
    blind = c.auth.mint(principal="client", owner=OWNER, client="b", role="contributor",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    blind.capabilities = ["remember"]  # may write, may not list places
    c.backend.put_token(blind)
    for t in (other, blind):
        h = {"Authorization": f"Bearer {t.secret}"}
        for under in [made[1][0].id, "nosuch", made[0][1][0].id]:
            if t is other and under == made[0][1][0].id:
                continue  # covered: served, not refused
            tree_answer = _answer(door, c, f"?tree=1&under={under}", h)
            assert tree_answer == _answer(door, c, f"?under={under}", h), (t.client, under)
            assert tree_answer[0] == 404
    h = {"Authorization": f"Bearer {blind.secret}"}
    assert _answer(door, c, "?tree=1", h) == _answer(door, c, "", h)  # no `fetch`, no `under`
    gone = c.auth.mint(principal="client", owner=OWNER, client="g", role="contributor",
                       scopes=["nosuch"], actor=OWNER, by_principal="interactive")
    nothing = {"Authorization": f"Bearer {gone.secret}"}
    assert door.get("/v1/scopes?tree=1", headers=nothing).json() == {"nodes": []}
    assert door.get("/v1/scopes", headers=nothing).status_code == 404
    limits = door.get("/v1/limits", headers=auth).json()["features"]
    assert "scopes.tree" in limits
