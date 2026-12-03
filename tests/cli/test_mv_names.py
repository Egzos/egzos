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


def test_egzoscore_trust_approve_refuses_a_taken_name_and_keeps_the_proposal_open(
        home, tmp_path, capsys, monkeypatch):
    from egzos.authz.presence import Presence

    c = Container(home)
    token = c.require_token()
    root = c.nodes.user_root()
    a, b = (c.nodes.create("project", n, root, token=token, **KW) for n in "ab")
    c.identity.grant_user("bob", name="Bob", role="reader", scopes=[b.id], **KW)
    (tmp_path / "a.pdf").write_bytes(b"one")
    item = c.store.add(file=tmp_path / "a.pdf", scope=a, token=token, **KW)
    agent = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                        scopes=["*"], actor=OWNER, by_principal="interactive")
    pid = c.trust.move(item, b, token=agent, actor="bot")["proposal"]["id"]
    c.store.add(file=tmp_path / "a.pdf", scope=b, token=token, **KW)  # after it was parked
    c.close()

    def require(self, act, *, decide=None, **kw):
        decide("approved", False, None)
        return "approved"

    monkeypatch.setattr(Presence, "require", require)
    code, out = _run(capsys, ["--json", "trust", "approve", pid])
    assert (code, json.loads(out)) == (
        1, {"error": "a file of that name is already there; nothing was moved or copied"})
    after = Container(home)
    assert after.backend.get_proposal(pid)["status"] == "open"
    assert after.store.get(item.id).scope == a.id
    step = [e["details"] for e in after.ledger.tail(20) if e["event"] == "step_up"][-1]
    assert (step["outcome"], step["reason"]) == ("closed", "refused")
