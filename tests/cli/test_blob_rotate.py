# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""`egzoscore blob rotate` (rest.md §6): the owner token replaces the grant key and the chain
records it; anyone else is refused before anything changes."""

from __future__ import annotations

import errno
import json
import os
import stat

import pytest

from egzos.cli import main
from egzos.container import OWNER, Container


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("EGZOS_HOME", str(tmp_path / ".egzos"))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.chdir(tmp_path)
    assert main(["init"]) == 0
    return tmp_path / ".egzos"


def _json(capsys, argv):
    capsys.readouterr()
    code = main(["--json", *argv])
    return code, json.loads(capsys.readouterr().out)


def _rotations(home) -> list[dict]:
    c = Container(home)
    try:
        return [e for e in c.ledger.tail(1000) if e["event"] == "blob.rotate"]
    finally:
        c.close()


def test_the_owner_rotates_a_key_that_is_there_and_one_that_is_not(home, capsys):
    assert not (home / "grant.key").exists()  # made at first need, and none has come
    assert _json(capsys, ["blob", "rotate"]) == (0, {"rotated": True})
    first = (home / "grant.key").read_bytes()
    assert len(first) == 32 and (home / "grant.key").stat().st_mode & 0o777 == 0o600
    capsys.readouterr()
    assert main(["blob", "rotate"]) == 0
    said = capsys.readouterr().out
    assert "the grant key is replaced" in said and first.hex() not in said
    second = (home / "grant.key").read_bytes()
    assert second != first and len(second) == 32
    entries = _rotations(home)
    assert [(e["actor"], e["principal"], e["subject"], e["scope"], e["details"])
            for e in entries] == [(OWNER, "interactive", None, None, {})] * 2


def test_a_client_token_is_refused_and_nothing_changes(home, capsys, monkeypatch):
    c = Container(home)
    agent = c.auth.mint(principal="client", owner=OWNER, client="agent", role="admin",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    c.close()
    assert main(["blob", "rotate"]) == 0
    key = (home / "grant.key").read_bytes()
    monkeypatch.setenv("EGZOS_TOKEN", agent.secret)
    code, said = _json(capsys, ["blob", "rotate"])
    assert code == 1 and "the owner's" in said["error"]
    assert (home / "grant.key").read_bytes() == key and len(_rotations(home)) == 1


def test_a_key_that_cannot_be_replaced_is_one_line_and_no_entry(home, capsys):
    (home / "grant.key").mkdir()
    code, said = _json(capsys, ["blob", "rotate"])
    assert (code, said) == (1, {
        "error": "the grant key could not be replaced, and nothing is recorded"})
    assert not _rotations(home)


def test_a_failure_once_the_key_is_replaced_says_so_and_records_nothing(home, capsys, monkeypatch):
    """rest.md §6: the entry rolls back with its block, the new key stays, and the command says
    which of the two happened."""
    assert main(["blob", "rotate"]) == 0
    key = (home / "grant.key").read_bytes()
    flush = os.fsync

    def no_directory(fd):
        if stat.S_ISDIR(os.fstat(fd).st_mode):
            raise OSError(errno.EIO, "the home's names are not flushed")
        return flush(fd)

    with monkeypatch.context() as only_this:  # never `undo()`: it would end the fixture's home too
        only_this.setattr(os, "fsync", no_directory)
        code, said = _json(capsys, ["blob", "rotate"])
    assert os.environ["EGZOS_HOME"] == str(home)
    assert (code, said) == (1, {
        "error": "the grant key was replaced, but no rotation is recorded: run it again"})
    assert (home / "grant.key").read_bytes() != key and len(_rotations(home)) == 1
    assert main(["blob", "rotate"]) == 0 and len(_rotations(home)) == 2
