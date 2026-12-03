# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""`egzoscore mv` (rest.md §4.4, v0.7 §AV (h)): a file moved onto a name a file there already has
is refused in one plain line and nothing moves; `--replace` replaces that file on a move that
lands at once, and is refused before anything moves on a move that would park."""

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


def _setup(home, tmp_path):
    c = Container(home)
    token = c.require_token()
    root = c.nodes.user_root()
    a, b = (c.nodes.create("project", n, root, token=token, **KW) for n in "ab")
    (tmp_path / "a.pdf").write_bytes(b"one")
    item, there = (c.store.add(file=tmp_path / "a.pdf", scope=s, token=token, **KW)
                   for s in (a, b))
    return c, b, item, there


def _run(capsys, argv):
    capsys.readouterr()
    code = main(argv)
    return code, capsys.readouterr().out.strip()


def test_egzoscore_mv_refuses_in_one_line_and_replaces_with_its_flag(home, tmp_path, capsys):
    c, b, item, there = _setup(home, tmp_path)
    assert _run(capsys, ["mv", item.id, b.id]) == (
        1, "a file named 'a.pdf' is already there; nothing was moved (pass --replace to replace "
           "it)")
    assert Container(home).store.get(item.id).scope != b.id
    code, out = _run(capsys, ["--json", "mv", item.id, b.id, "--replace"])
    assert code == 0 and json.loads(out)["moved"] is True
    c = Container(home)
    assert c.store.get(item.id).scope == b.id and c.store.get(there.id) is None


def test_egzoscore_mv_replace_on_a_widening_move_is_refused_before_anything_moves(
        home, tmp_path, capsys):
    c, b, item, there = _setup(home, tmp_path)
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[b.id], **KW)
    assert _run(capsys, ["mv", item.id, b.id, "--replace"]) == (
        1, "this move needs a yes, and a yes here takes no replace: remove the other file first, "
           "or move it in the app")
    assert _run(capsys, ["mv", item.id, b.id]) == (
        1, "a file named 'a.pdf' is already there; nothing was moved")
    c = Container(home)
    assert not c.backend.list_proposals() and c.store.get(there.id) is not None
