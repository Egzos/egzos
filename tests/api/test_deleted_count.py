# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The count before v0.7 §AW's code lands (storage.md §4): `egzoscore deleted count` reads the
home's database read-only and answers what the first run would record, deciding each address by
`first_run_decision`, as the run does. On sqlite; the cases taken by `either`, and the session's
own, on postgres too when `EGZOS_TEST_POSTGRES` names a database, each on a schema and a role of
its own, as `test_copy_entry.py`'s do."""

from __future__ import annotations

import contextlib
import json
import os
import time
import traceback

import pytest
import test_copy_entry as at_door
import test_deleted_decision as decision

from egzos import census
from egzos.cli import main
from egzos.container import Container
from egzos.model import Node, now_iso
from egzos.store.deleted import MARK, purge_after

c, SHB, T0 = decision.c, decision.SHB, decision.T0
_save, _upload, _remove = decision._save, decision._upload, decision._remove
DAY = 86400


def _days(n):
    """The clock `n` days from now, passed in: never a sleep."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() + n * DAY))


def _count(c, now=None):
    c.close()
    return census.count(c.home, now=now)


def _record(sha, due, *, delete, settled=True, purged=False, **more):
    return {"sha256": sha, "purge_after": due, "settled": settled, "purged": purged, "item": "f1",
            "delete": delete, "actor": "user:a", "principal": "interactive", **more}


@pytest.fixture(params=["sqlite", "postgres"])
def either(request, tmp_path, monkeypatch):
    if request.param == "postgres" and not at_door.POSTGRES:
        pytest.skip("no postgres database is named (EGZOS_TEST_POSTGRES)")
    monkeypatch.delenv("EGZOS_DATABASE_URL", raising=False)
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    with at_door._database(monkeypatch) if request.param == "postgres" \
            else contextlib.nullcontext():
        box = Container(tmp_path / "home")
        if request.param == "postgres":
            box.init()  # made on its database: the home is bound to it (storage.md §3.7)
        yield box
        box.close()


def test_the_count_writes_nothing(c, monkeypatch, capsys):
    _remove(c, _save(c, "f1"))
    c.close()
    db = c.home / "egzos.db"
    before, files = db.read_bytes(), sorted(p.name for p in c.home.iterdir())
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    capsys.readouterr()
    assert main(["--json", "deleted", "count"]) == 0
    assert json.loads(capsys.readouterr().out)["files"] == 1
    assert db.read_bytes() == before  # the chain, the records and every item as they were
    side = {"egzos.db-wal", "egzos.db-shm"}  # sqlite's own, as any reader of the file makes
    assert sorted(p.name for p in c.home.iterdir() if p.name not in side) == files
    assert not (c.home / "egzos.db-wal").exists() or (c.home / "egzos.db-wal").stat().st_size == 0


def test_the_count_counts_a_persons_removed_file_once_per_address(either):
    c = either
    _remove(c, _save(c, "f1", size=3))
    _remove(c, _save(c, "f2", size=5))
    _remove(c, _save(c, "f3", SHB, size=7, by="self"), by="self")  # a home's own terminal
    answer = _count(c)
    assert (answer["files"], answer["addresses"], answer["bytes"]) == (3, 2, 12)
    assert answer["first_run"] == "not run"


@pytest.mark.parametrize("status", ["unverified", "quarantined"])
def test_the_count_skips_an_address_a_live_item_names(c, status):
    _remove(c, _save(c, "f1"))
    _save(c, "f2", status=status)
    answer = _count(c)
    assert (answer["files"], answer["kept_live_holder"]) == (0, 1)


def test_the_count_skips_staged_removed_files(c):
    staged = _save(c, "f1", agent="helper")
    _upload(c, "f1", promoted=False)  # an agent's file no one ever promoted: its bytes staged
    _remove(c, staged)
    answer = _count(c)
    assert (answer["files"], answer["agent_only"]) == (0, 1)


def test_the_count_leaves_an_agent_only_address_out(c):
    kept = _save(c, "f1", agent="helper")
    _upload(c, "f1")  # kept, no person promoted it: §AN's file, on its own 30 days
    _remove(c, kept)
    _remove(c, _save(c, "f2", SHB))
    answer = _count(c)
    assert (answer["files"], answer["addresses"], answer["agent_only"]) == (1, 1, 1)


def test_the_count_reads_files_of_a_removed_place(c):
    c.backend.put_node(Node(id="t1", type="thread", name="T", parent="root", created_at=T0))
    item = _save(c, "f1", scope="t1")
    c.backend.put_node(Node(id="t1", type="thread", name="T", parent="root", created_at=T0,
                            extra={"removed_at": now_iso()}))
    _remove(c, item)
    assert _count(c)["files"] == 1


def test_the_count_reports_another_persons_file_under_kept_someone_else(either):
    c = either
    _remove(c, _save(c, "f1", by="user:b", size=4), by="user:a")
    answer = _count(c)
    assert answer["files"] == 0
    assert answer["kept"]["someone_else"] == {"files": 1, "bytes": 4}


def test_the_count_shows_what_each_word_changes(c):
    _remove(c, _save(c, "f1", agent="helper", approved_by="user:a", size=6))  # approved
    _remove(c, _save(c, "f2", SHB, by="user:b", size=2))  # someone else's
    soon, later = _count(c, _days(1)), _count(c, _days(31))
    assert (soon["files"], soon["approved_also_erased"]) == (1, {"files": 1, "bytes": 6})
    assert soon["erased_at_once_if_counted_back"] == {"files": 0, "bytes": 0}
    assert later["erased_at_once_if_counted_back"] == {"files": 1, "bytes": 6}  # over 30 days
    assert later["kept"]["someone_else"] == {"files": 1, "bytes": 2}


def test_the_count_erases_at_once_only_what_it_would_record(c):
    _remove(c, _save(c, "f1", size=3))
    _remove(c, _save(c, "f2", SHB, size=5))
    later = _days(31)
    c.backend.put_deleted(_record(SHB, _days(62), delete=1))  # its own time stays: unsettled
    answer = _count(c, later)
    assert (answer["files"], answer["addresses"]) == (2, 2)
    assert answer["erased_at_once_if_counted_back"] == {"files": 1, "bytes": 3}


def test_the_count_decides_from_the_first_runs_own_time_while_it_runs(c):
    since = now_iso()
    _remove(c, _save(c, "f1"))
    _remove(c, _save(c, "f2", SHB))
    c.backend.put_deleted(_record(MARK, since, delete=5, purged=True, first_run="running",
                                  after=""))
    c.backend.put_deleted(_record(decision.SHA, _days(40), delete=6))  # written after the mark
    c.backend.put_deleted(_record(SHB, purge_after(since), delete=4, settled=False))
    answer = _count(c, _days(10))  # from now, the second would be recorded again
    assert (answer["files"], answer["already_waiting"]) == (0, 2)
    assert answer["first_run"] == "running"


def test_the_count_reads_postgres_read_only_with_the_urls_own_options(tmp_path, monkeypatch):
    if not at_door.POSTGRES:
        pytest.skip("no postgres database is named (EGZOS_TEST_POSTGRES)")
    from psycopg.conninfo import make_conninfo

    with at_door._database(monkeypatch):
        url = os.environ["EGZOS_DATABASE_URL"]
        monkeypatch.setenv("EGZOS_DATABASE_URL",
                           make_conninfo(url, options="-c application_name=count-probe"))
        reader = census._open(tmp_path)
        try:
            shown = [reader.db.execute(f"SHOW {name}").fetchone()[0]
                     for name in ("transaction_read_only", "application_name")]
        finally:
            reader.close()
        assert shown == ["on", "count-probe"]
        # Asked for is not given (a pooler may drop the option): a session that could write is
        # read no further.
        monkeypatch.setattr(census, "_READ_ONLY", "-c application_name=asked-for-nothing")
        with pytest.raises(census.Refused, match="^the database did not open read-only$"):
            census.count(tmp_path)
        monkeypatch.setattr(census, "_READ_ONLY", "-c default_transaction_read_only=on")
        monkeypatch.setenv("EGZOS_DATABASE_URL", make_conninfo(url, options="-c search_path=x\\"))
        with pytest.raises(census.Refused):  # its own option would swallow the count's: unread
            census.count(tmp_path)
        # A password the server refuses, or, where the server asks for none, a database that is
        # not there: either way the binding's own stop, and nothing of the driver's behind it.
        monkeypatch.setenv("EGZOS_DATABASE_URL", make_conninfo(
            url, password="not-it", dbname="egzos_no_such_database"))
        with pytest.raises(census.Refused) as refused:
            census.count(tmp_path)
        err = refused.value
        assert str(err).startswith("the container stops (unreachable): the database "
                                   "EGZOS_DATABASE_URL names cannot be reached")
        assert err.__cause__ is None and err.__context__ is None
        shown = str(err) + "".join(traceback.TracebackException(
            type(err), err, err.__traceback__, capture_locals=True).format())
        assert "not-it" not in shown and "egzos_no_such_database" not in shown
        assert str(tmp_path) not in str(err)
        monkeypatch.setenv("EGZOS_DATABASE_URL", url)  # a made home: read, its binding unwritten
        box = Container(tmp_path / "home")
        box.init()
        box.close()
        bound = (tmp_path / "home" / "binding.json").read_bytes()
        assert census.count(tmp_path / "home")["first_run"] == "not run"
        assert (tmp_path / "home" / "binding.json").read_bytes() == bound
        with pytest.raises(census.Refused, match=r"^the container stops \(unbound\): "):
            census.count(tmp_path / "another")  # a home that holds no binding to it


def test_a_read_that_fails_leaves_no_error_behind_the_counts_own(c, monkeypatch):
    _remove(c, _save(c, "f1"))
    c.close()

    def fail(*_a, **_k):
        raise RuntimeError("password=not-it")

    monkeypatch.setattr(census, "_count", fail)
    with pytest.raises(census.Refused) as r:
        census.count(c.home)
    assert str(r.value) == "the database could not be read (RuntimeError)"
    shown = "".join(traceback.TracebackException(
        type(r.value), r.value, r.value.__traceback__, capture_locals=True).format())
    assert r.value.__cause__ is None and r.value.__context__ is None and "not-it" not in shown


def test_the_count_refuses_a_home_bound_to_a_database_where_the_variable_is_unset(
        c, monkeypatch, capsys):
    _remove(c, _save(c, "f1"))
    c.close()
    (c.home / "binding.json").write_text("{}")
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    capsys.readouterr()
    assert main(["deleted", "count"]) == 2
    assert capsys.readouterr().out.strip().startswith(
        "the container stops (unset): this home is bound to a database, and EGZOS_DATABASE_URL "
        "is unset")


def test_the_count_never_opens_a_container(c, monkeypatch):
    _remove(c, _save(c, "f1"))
    c.close()
    def refuse(*_a, **_k):
        raise AssertionError("a container was opened")
    monkeypatch.setattr(Container, "__init__", refuse)
    assert census.count(c.home)["files"] == 1


def test_the_count_refuses_by_kind_where_the_read_only_open_fails(c, monkeypatch, capsys):
    c.close()
    monkeypatch.setenv("EGZOS_HOME", str(c.home))
    (c.home / "egzos.db").write_bytes(b"not a database, " * 64)
    for p in c.home.glob("egzos.db-*"):
        p.unlink()
    capsys.readouterr()
    assert main(["--json", "deleted", "count"]) == 2
    said = json.loads(capsys.readouterr().out)["error"]
    assert said.startswith("the database could not be opened read-only (DatabaseError)")
    assert str(c.home) not in said
    monkeypatch.setenv("EGZOS_HOME", str(c.home / "nothing"))
    assert main(["deleted", "count"]) == 2
    assert capsys.readouterr().out.strip() == "no container here"
    assert not (c.home / "nothing").exists()
