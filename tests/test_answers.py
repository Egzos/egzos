# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §3's other answers at every door: U+0000 anywhere in a request is `400`
`invalid_request` before any lookup, a store that cannot take the write lock in time is `503`
`busy` with `Retry-After: 1`, and any other failure is `500` `internal`, each under the same four
headers; the MCP tools and the CLI carry the same words in their own channel, never a driver's
message (storage.md §3.6, §3.7)."""

from __future__ import annotations

import asyncio
import contextlib
import json
import sqlite3

import pytest
from fastapi.testclient import TestClient
from mcp import Client

from egzos._types import StorageAway, StorageBusy
from egzos.api.app import Door, create_app
from egzos.api.throttle import Throttle
from egzos.backends.sqlite import SqliteBackend
from egzos.cli import main
from egzos.container import OWNER, Container
from egzos.mcp.server import build

FOUR = {"content-type": "application/json", "cache-control": "no-store",
        "x-content-type-options": "nosniff"}
DRIVER = "database is locked at /home/someone/egzos.db"  # what no answer may carry


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    return box


def _agent(c):
    return c.auth.mint(principal="client", owner=OWNER, client="probe", role="admin",
                       scopes=["*"], actor=OWNER, by_principal="interactive")


def _bearer(token) -> dict[str, str]:
    return {"Authorization": f"Bearer {token.secret}"}


@contextlib.contextmanager
def _held(path):
    """The container's write lock, held by a second connection for the block."""
    holder = SqliteBackend(path)
    with holder.atomic():
        yield
    holder.db.close()


def _shape(r, status, body):
    assert (r.status_code, r.content) == (status, body)
    assert {k: r.headers.get(k) for k in FOUR} == FOUR
    assert r.headers.get("retry-after") == ("1" if status == 503 else None)


@pytest.mark.parametrize(("method", "path", "body"), [
    ("GET", "/v1/items/nope%00", None),  # a path parameter, naming nothing
    ("GET", "/v1/fetch?scope=nope%00", None),  # a query parameter
    ("POST", "/v1/items/nope/move", {"to": "nope\0"}),  # a body value, for an item that is absent
    ("POST", "/v1/items", {"body": "b", "tags": ["a", "b\0"]}),  # nested, where a store keeps it
], ids=["path", "query", "body", "nested"])
def test_u0000_anywhere_in_a_request_is_a_400_before_any_lookup(c, method, path, body):
    agent, door = _agent(c), TestClient(create_app(c))
    before = c.ledger.tail(1000)
    r = door.request(method, path, headers=_bearer(agent), json=body)
    _shape(r, 400, b'{"error":"invalid_request"}')
    assert c.ledger.tail(1000) == before  # no probe: a 404 would have appended one


def test_a_store_that_cannot_take_the_write_lock_in_time_is_a_503(c):
    agent, door = _agent(c), TestClient(create_app(c))
    c.backend.db.execute("PRAGMA busy_timeout = 50")
    with _held(c.backend.path):  # the token check writes, as the throttle does for no token
        answers = [door.get("/v1/fetch", headers=_bearer(agent)), door.get("/v1/fetch")]
    for r in answers:
        _shape(r, 503, b'{"error":"busy"}')
    assert door.get("/v1/fetch", headers=_bearer(agent)).status_code == 200  # nothing was left


@pytest.mark.parametrize(("raised", "status", "body"), [
    (StorageBusy, 503, b'{"error":"busy"}'),
    (sqlite3.OperationalError, 500, b'{"error":"internal"}'),
], ids=["busy", "internal"])
@pytest.mark.parametrize("where", ["token-check", "route"])
def test_a_failure_before_or_in_the_route_answers_its_word_alone(c, monkeypatch, raised, status,
                                                                 body, where):
    agent = _agent(c)

    def fail(*args, **kwargs):
        raise raised(DRIVER)

    monkeypatch.setattr(*((Door, "caller") if where == "token-check" else (c.resolver, "resolve")),
                        fail)
    _shape(TestClient(create_app(c)).get("/v1/fetch", headers=_bearer(agent)), status, body)


@pytest.mark.parametrize(("where", "status", "body"), [
    ("origins", 503, b'{"error":"busy"}'),
    ("throttle", 503, b'{"error":"busy"}'),
    ("token-check", 503, b'{"error":"busy"}'),
    ("route", 500, b'{"error":"internal"}'),
], ids=["origins", "throttle", "token-check", "route"])
def test_a_read_that_found_no_connection_is_busy_only_before_the_route(c, monkeypatch, where,
                                                                       status, body):
    """rest.md §3 (#508): `StorageAway` from a read the door makes before any route runs (the
    allowed origins, the throttle, the token check) is `busy`, for a caller with a credential and
    for one with none; raised inside a route it is `internal`, since an act of the request may
    have been written before it."""
    agent, before = _agent(c), c.ledger.tail(1000)

    def away(*args, **kwargs):
        raise StorageAway(DRIVER)

    monkeypatch.setattr(*{"origins": (Door, "origins"), "throttle": (Throttle, "holds"),
                          "token-check": (Door, "caller"),
                          "route": (c.resolver, "resolve")}[where], away)
    door = TestClient(create_app(c))
    site = {"Origin": "https://egzos.io"}  # only a request that names an origin reads them
    _shape(door.get("/v1/fetch", headers=_bearer(agent) | site), status, body)
    if where != "route":  # before any credential is read, or on a value that proves nothing
        _shape(door.get("/v1/fetch", headers={"Authorization": "Bearer nothing"} | site), status,
               body)
        _shape(door.post("/mcp", headers=_bearer(agent) | site, json={}), status, body)
        assert c.ledger.tail(1000) == before  # nothing was appended


def test_the_metadata_and_a_preflight_with_no_connection_are_busy(c, monkeypatch):
    """Neither reads a credential or reaches a route (rest.md §2 item 7): each reads the config,
    and with no connection to read it on answers `busy` as every other request does (#508)."""
    def away(*args, **kwargs):
        raise StorageAway(DRIVER)

    door = TestClient(create_app(c))  # made while the config could still be read
    monkeypatch.setattr(c, "config_value", away)
    _shape(door.get("/.well-known/oauth-protected-resource"), 503, b'{"error":"busy"}')
    _shape(door.options("/v1/fetch", headers={"Origin": "https://egzos.io"}), 503,
           b'{"error":"busy"}')


def test_any_other_failure_reading_the_origins_is_internal_with_the_four_headers(c, monkeypatch):
    """rest.md §3's catch-all covers the read the door makes first for a request that names an
    origin: the door's own `500`, never the framework's page."""
    def fail(*args, **kwargs):
        raise sqlite3.OperationalError(DRIVER)

    monkeypatch.setattr(Door, "origins", fail)
    door = TestClient(create_app(c), raise_server_exceptions=False)
    _shape(door.get("/v1/fetch", headers=_bearer(_agent(c)) | {"Origin": "https://egzos.io"}),
           500, b'{"error":"internal"}')


def test_a_read_that_found_no_connection_after_the_act_is_internal(c, monkeypatch):
    """The act's COMMIT went through and a read after it found no connection: never `busy`, whose
    "nothing was written" would have the caller save the note a second time."""
    agent, add = _agent(c), c.store.add

    def saved_then_away(**kwargs):
        add(**kwargs)
        raise StorageAway(DRIVER)

    monkeypatch.setattr(c.store, "add", saved_then_away)
    r = TestClient(create_app(c)).post("/v1/items", headers=_bearer(agent), json={"body": "once"})
    _shape(r, 500, b'{"error":"internal"}')
    assert [item.content["body"] for _, item in c.store.inbox_items()] == ["once"]  # saved once


def test_the_door_logs_an_internal_failure_by_its_class_and_each_class_once_a_period(
        c, monkeypatch, caplog):
    """rest.md §3 (#509): the operator's error line names the failure's class, the debug one adds
    the frames, and no record at any level carries the exception's text, the note's text or the
    token. A class already logged in the period logs nothing; its next line says how many it left
    out. `busy` and a refusal log nothing."""
    from egzos.api.app import FAILURE_LINE_SECONDS

    agent, door, now = _agent(c), Door(c), [1000.0]
    door.clock = lambda: now[0]
    message = f"{DRIVER} MARKER-7f3"  # a frame shows its source line, so the text is not on it

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError(message)

    def busy(*args, **kwargs):
        raise StorageBusy(message)

    client = TestClient(create_app(c, door=door))
    post = lambda: client.post("/v1/items", headers=_bearer(agent),  # noqa: E731
                               json={"body": "NOTE-9c1"})
    with caplog.at_level("DEBUG"):
        assert client.get("/v1/fetch").status_code == 401  # a refusal
        monkeypatch.setattr(c.store, "add", busy)
        _shape(post(), 503, b'{"error":"busy"}')
        ours = lambda: [r for r in caplog.records if r.name == "egzos.api.app"]  # noqa: E731
        assert ours() == []  # neither is a failure of the door's
        monkeypatch.setattr(c.store, "add", fail)
        for _ in range(3):
            _shape(post(), 500, b'{"error":"internal"}')
        assert [r.levelname for r in ours()] == ["ERROR", "DEBUG"]  # once, for the three
        assert ours()[0].getMessage() == "internal failure: OperationalError"
        assert "raise sqlite3.OperationalError(message)" in ours()[1].getMessage()  # the frames
        monkeypatch.setattr(c.store, "add", lambda **kw: {}["a class of its own"])
        _shape(post(), 500, b'{"error":"internal"}')
        assert ours()[2].getMessage() == "internal failure: KeyError"  # each class has its line
        monkeypatch.setattr(c.store, "add", fail)
        now[0] += FAILURE_LINE_SECONDS
        _shape(post(), 500, b'{"error":"internal"}')
    assert [r.getMessage() for r in ours() if r.levelname == "ERROR"] == [
        "internal failure: OperationalError", "internal failure: KeyError",
        "internal failure: OperationalError (2 more since its last line)"]
    for record in caplog.records:
        text = record.getMessage() + str(record.exc_info or "") + str(record.exc_text or "")
        for leak in ("MARKER-7f3", "locked", "Traceback", "NOTE-9c1", agent.secret):
            assert leak not in text


def test_the_door_logs_a_busy_answered_for_want_of_a_connection_once_a_period(c, monkeypatch,
                                                                              caplog):
    """rest.md §3 (#508, #509): the `busy` answered before a route because a read found no
    connection leaves one warning in fixed words, the next one after the period saying how many it
    left out; a `busy` for the write lock leaves none, as before."""
    from egzos.api.app import FAILURE_LINE_SECONDS

    agent, door, now = _agent(c), Door(c), [1000.0]
    door.clock = lambda: now[0]
    client = TestClient(create_app(c, door=door))

    def away(*args, **kwargs):
        raise StorageAway(f"{DRIVER} MARKER-7f3")

    def busy(*args, **kwargs):
        raise StorageBusy(f"{DRIVER} MARKER-7f3")

    ours = lambda: [(r.levelname, r.getMessage()) for r in caplog.records  # noqa: E731
                    if r.name == "egzos.api.app"]
    with caplog.at_level("DEBUG"):
        monkeypatch.setattr(Throttle, "holds", busy)
        _shape(client.get("/v1/fetch", headers=_bearer(agent)), 503, b'{"error":"busy"}')
        assert ours() == []  # the write lock's `busy`: no line
        monkeypatch.setattr(Throttle, "holds", away)
        for _ in range(3):
            _shape(client.get("/v1/fetch", headers=_bearer(agent)), 503, b'{"error":"busy"}')
        assert ours() == [("WARNING", "no usable connection to the database: busy answered")]
        now[0] += FAILURE_LINE_SECONDS
        _shape(client.get("/v1/fetch"), 503, b'{"error":"busy"}')
    assert ours()[1:] == [("WARNING", "no usable connection to the database: busy answered "
                                      "(2 more since its last line)")]
    assert not [r for r in caplog.records if "MARKER-7f3" in r.getMessage() + str(r.exc_info)]


def test_the_mcp_tools_answer_u0000_and_a_busy_store_with_the_doors_words(c):
    agent = _agent(c)
    server = build(c, lambda: agent)
    c.backend.db.execute("PRAGMA busy_timeout = 50")

    async def call(name, arguments):
        async with Client(server) as client:
            return await client.call_tool(name, arguments)

    answers = {"invalid_request": asyncio.run(call("egzos_remember", {"text": "t",
                                                                      "scope": "nope\0"}))}
    with _held(c.backend.path):
        answers["busy"] = asyncio.run(call("egzos_remember", {"text": "t"}))
    for word, r in answers.items():
        assert r.is_error and r.content[0].text.endswith(f": {word}")
        assert "locked" not in r.content[0].text
    assert c.store.inbox_items() == []  # neither wrote


def test_an_unexpected_failure_in_a_tool_answers_internal_alone(c, monkeypatch, caplog):
    """rest.md §3: any other failure ends the call with `internal` in its error result, and
    no log record at any level carries the exception's text, the note's text or the token: the
    operator's error line names the tool and the class, the debug one adds the frames alone."""
    agent = _agent(c)
    message = f"{DRIVER} MARKER-7f3"  # a frame shows its source line, so the text is not on it

    def fail(*args, **kwargs):
        raise sqlite3.OperationalError(message)

    monkeypatch.setattr(c.store, "add", fail)

    async def call():
        async with Client(build(c, lambda: agent)) as client:
            return await client.call_tool("egzos_remember", {"text": "NOTE-9c1"})

    with caplog.at_level("DEBUG"):
        r = asyncio.run(call())
    assert r.is_error and r.content[0].text.endswith(": internal")
    seen = r.model_dump_json()
    for leak in ("MARKER-7f3", "locked", "OperationalError", "Traceback", "NOTE-9c1"):
        assert leak not in seen
    ours = [r for r in caplog.records if r.name == "egzos.mcp.server"]
    assert [r.levelname for r in ours] == ["ERROR", "DEBUG"]
    assert ours[0].getMessage() == "tool egzos_remember failed: OperationalError"
    assert "raise sqlite3.OperationalError(message)" in ours[1].getMessage()  # the frames
    for record in caplog.records:
        text = record.getMessage() + str(record.exc_info or "") + str(record.exc_text or "")
        for leak in ("MARKER-7f3", "locked", "Traceback", "NOTE-9c1", agent.secret):
            assert leak not in text


def test_the_cli_answers_u0000_and_a_busy_store_with_the_doors_words(tmp_path, monkeypatch,
                                                                     capsys):
    monkeypatch.setenv("EGZOS_HOME", str(tmp_path / ".egzos"))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    capsys.readouterr()
    assert main(["add", "x\0"]) == 2 and capsys.readouterr().err == "Error: invalid_request\n"
    assert main(["--json", "add", "x\0"]) == 2
    assert json.loads(capsys.readouterr().out) == {"error": "invalid_request"}
    monkeypatch.setattr("egzos.backends.sqlite.LOCK_TIMEOUT", 0.05)
    with _held(tmp_path / ".egzos" / "egzos.db"):
        assert main(["--json", "add", "note"]) == 1
    out = capsys.readouterr().out
    assert json.loads(out) == {"error": "busy"} and "locked" not in out


def test_the_cli_answers_any_other_failure_internal_and_logs_its_class(tmp_path, monkeypatch,
                                                                        capsys, caplog):
    """The word on stderr, never the exception's text or a traceback; the log gets one error
    line with the class alone and, at debug, the frames without the message."""
    monkeypatch.setenv("EGZOS_HOME", str(tmp_path / ".egzos"))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0

    def driver_fails(self):
        raise sqlite3.OperationalError(DRIVER)

    monkeypatch.setattr(Container, "require_token", driver_fails)
    capsys.readouterr()
    assert main(["whoami"]) == 1
    seen = capsys.readouterr()
    # With no logging set up, Python's last-resort handler may add the error line on stderr.
    assert seen.out == "" and "Error: internal" in seen.err.splitlines()
    assert set(seen.err.splitlines()) <= {"Error: internal", "internal failure: OperationalError"}
    assert main(["--json", "whoami"]) == 1
    seen = capsys.readouterr()
    assert json.loads(seen.out) == {"error": "internal"}
    assert set(seen.err.splitlines()) <= {"internal failure: OperationalError"}
    caplog.clear()
    caplog.set_level("DEBUG")
    assert main(["whoami"]) == 1
    assert DRIVER not in capsys.readouterr().err
    ours = [r for r in caplog.records if r.name == "egzos.cli"]
    assert [r.levelname for r in ours] == ["ERROR", "DEBUG"]
    assert ours[0].getMessage() == "internal failure: OperationalError"
    assert "raise sqlite3.OperationalError(DRIVER)" in ours[1].getMessage()  # the frames
    for record in caplog.records:
        text = record.getMessage() + str(record.exc_info or "") + str(record.exc_text or "")
        assert DRIVER not in text and "locked" not in text and "Traceback" not in text


def test_a_deeply_nested_body_is_refused_by_its_shape_not_by_recursion(c):
    agent, door = _agent(c), TestClient(create_app(c))
    deep: list = []
    for _ in range(900):
        deep = [deep]
    r = door.post("/v1/items", headers=_bearer(agent), json={"body": "b", "tags": deep})
    assert r.status_code == 400
