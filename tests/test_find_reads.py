# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""What a search reads: the places once, the store for all of them together (`PLACES_A_QUERY` at
a time), and every result's place named from that one read, however many results there are. In
`find` itself, at the REST door, on the command line and on the lifeboat's page. Every public
method of the backend is counted, so a read through any of them shows."""

from __future__ import annotations

import inspect
import json
import types
from collections import Counter

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.backends.sqlite import SqliteBackend
from egzos.cli import main
from egzos.container import OWNER, Container
from egzos.store.find import find
from egzos.web.app import Lifeboat
from egzos.web.app import create_app as lifeboat_app

KW = {"actor": OWNER, "principal": "interactive"}
SIZES = [(2, 2), (4, 3)]  # projects, threads in each
ORIGIN = "http://testserver"


@pytest.fixture
def calls(monkeypatch) -> Counter:
    """Every call of a public method of the backend from here on, by name."""
    seen: Counter = Counter()
    for name, real in inspect.getmembers(SqliteBackend, inspect.isfunction):
        plain = isinstance(inspect.getattr_static(SqliteBackend, name), types.FunctionType)
        if name.startswith("_") or not plain:
            continue

        def counting(self, *a, _real=real, _name=name, **k):
            seen[_name] += 1
            return _real(self, *a, **k)

        monkeypatch.setattr(SqliteBackend, name, counting)
    return seen


def _cloud(home, projects: int, threads: int, notes: int = 1) -> Container:
    """A cloud of `projects`, each of `threads`, each thread holding `notes` verified notes."""
    c = Container(home)
    c.owner = c.init()
    c.projects, c.threads = [], []
    for p in range(projects):
        project = c.nodes.create("project", f"p{p}", c.nodes.user_root(), token=c.owner, **KW)
        c.projects.append(project)
        for t in range(threads):
            thread = c.nodes.create("thread", f"t{t}", project, token=c.owner, **KW)
            c.threads.append(thread)
            for n in range(notes):
                c.store.add(body=f"river {p} {t} {n}", scope=thread, promote=True,
                            token=c.owner, **KW)
    return c


def _agent(c: Container, *places):
    return c.auth.mint(principal="client", owner=OWNER, client="probe", role="reader",
                       scopes=[p.id for p in places], actor=OWNER, by_principal="interactive")


def _bearer(token) -> dict[str, str]:
    return {"Authorization": f"Bearer {token.secret}"}


def _during(calls: Counter, act):
    """`act()`'s answer, and the calls made while it ran."""
    calls.clear()
    answer = act()
    return answer, dict(calls)


@pytest.mark.parametrize("who", ["owner", "project", "thread"])
def test_a_search_reads_the_places_once_and_asks_the_store_once(tmp_path, calls, who):
    for projects, threads in SIZES:
        c = _cloud(tmp_path / f"{projects}-{threads}", projects, threads)
        token, found = {"owner": (c.owner, projects * threads),
                        "project": (_agent(c, c.projects[0]), threads),
                        "thread": (_agent(c, c.threads[0]), 1)}[who]
        hits, made = _during(calls, lambda c=c, token=token: find(c, token, "river"))
        assert made == {"list_nodes": 1, "query": 1}, (projects, threads)
        assert len(hits) == found


@pytest.mark.parametrize("who", ["owner", "project"])
def test_a_search_under_a_scope_costs_the_same_on_a_larger_cloud(tmp_path, calls, who):
    made = []
    for projects, threads in SIZES:
        c = _cloud(tmp_path / f"{projects}-{threads}", projects, threads)
        token = c.owner if who == "owner" else _agent(c, c.projects[0])
        by_id = f"scope:{c.projects[0].id} river"
        hits, counts = _during(calls, lambda c=c, token=token, q=by_id: find(c, token, q))
        assert len(hits) == threads and counts["list_nodes"] == counts["query"] == 1
        made.append(counts)
        # Named by its path, the scope is looked up before the search reads: the search still
        # asks the store once, and finds the same.
        named, counts = _during(calls, lambda c=c, token=token: find(c, token, "scope:p0 river"))
        assert [i.id for _, i in named] == [i.id for _, i in hits] and counts["query"] == 1
    assert made[0] == made[1]


def test_a_search_asks_in_pieces_and_finds_the_same_in_the_same_order(tmp_path, calls, monkeypatch):
    c = _cloud(tmp_path / "home", 2, 2, notes=2)
    places = len(c.backend.list_nodes())
    whole = [i.id for _, i in find(c, c.owner, "river")]
    monkeypatch.setattr("egzos.store.find.PLACES_A_QUERY", 2)
    hits, made = _during(calls, lambda: find(c, c.owner, "river"))
    assert [i.id for _, i in hits] == whole and len(whole) == 8
    assert made == {"list_nodes": 1, "query": -(-places // 2)} and places > 2


def test_the_places_a_search_read_name_every_result_with_no_further_read(tmp_path, calls):
    c = _cloud(tmp_path / "home", 2, 2)
    known: dict = {}
    hits = find(c, c.owner, "river", known)
    assert set(known) == {n.id for n in c.backend.list_nodes()}
    paths, made = _during(calls, lambda: [c.nodes.path(n, known) for n, _ in hits])
    assert made == {} and sorted(paths) == sorted(c.nodes.path(t) for t in c.threads)


@pytest.mark.parametrize("who", ["owner", "project"])
def test_the_door_answers_a_search_with_the_same_calls_however_many_results(tmp_path, calls, who):
    made = []
    for projects, threads, notes in ((2, 2, 1), (2, 2, 3), (4, 3, 3)):
        c = _cloud(tmp_path / f"{projects}-{threads}-{notes}", projects, threads, notes)
        token = c.owner if who == "owner" else _agent(c, c.projects[0])
        door = TestClient(create_app(c))
        r, counts = _during(calls, lambda door=door, token=token: door.get(
            "/v1/find", params={"q": "river"}, headers=_bearer(token)))
        assert r.status_code == 200, r.content
        items = r.json()["items"]
        assert len(items) == (projects if who == "owner" else 1) * threads * notes
        covered = c.threads if who == "owner" else c.threads[:threads]
        assert {e["layer"] for e in items} == {c.nodes.path(t) for t in covered}
        assert counts["list_nodes"] == counts["query"] == 1 and "get_node" not in counts
        made.append(counts)
    assert made[0] == made[1] == made[2]


def test_the_command_line_names_every_result_with_no_further_read(tmp_path, calls, monkeypatch,
                                                                  capsys):
    made = []
    for notes in (1, 3):
        home = tmp_path / f"home-{notes}"
        c = _cloud(home, 2, 2, notes)
        paths = [c.nodes.path(t) for t in c.threads]
        c.close()
        monkeypatch.setenv("EGZOS_HOME", str(home))
        monkeypatch.delenv("EGZOS_TOKEN", raising=False)
        monkeypatch.chdir(tmp_path)
        capsys.readouterr()
        code, counts = _during(calls, lambda: main(["find", "river"]))
        said = capsys.readouterr().out
        assert code == 0 and all(said.count(path + "  ") == notes for path in paths), said
        assert counts["list_nodes"] == counts["query"] == 1 and "get_node" not in counts
        made.append(counts)
        code, counts = _during(calls, lambda: main(["--json", "find", "river"]))
        assert code == 0 and len(json.loads(capsys.readouterr().out)) == 4 * notes
        assert counts == made[-1]  # the same reads whichever way it prints
    assert made[0] == made[1]


def test_the_lifeboat_page_names_its_rows_with_no_further_read(tmp_path, calls):
    made = []
    for notes in (1, 3):
        c = _cloud(tmp_path / f"home-{notes}", 2, 2, notes)
        boat = Lifeboat(c, key="k" * 32, host="testserver")
        page = TestClient(lifeboat_app(boat, ORIGIN), base_url=ORIGIN)
        assert page.get(f"/?k={boat.key}", follow_redirects=False).status_code == 303
        r, counts = _during(calls, lambda page=page: page.get("/", params={"q": "river"}))
        assert r.status_code == 200 and r.text.count("thread:t0") == 2 * notes
        assert counts["list_nodes"] == counts["query"] == 1 and "get_node" not in counts
        made.append(counts)
    assert made[0] == made[1]
