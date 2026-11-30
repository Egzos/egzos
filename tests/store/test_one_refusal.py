# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A token that lacks the capability on a covered scope gets the uncovered scope's refusal: the
same exception type and text, and nothing written (capabilities.md §6 clause 1, #169)."""

from __future__ import annotations

from typing import Any

import pytest

from egzos._ids import ulid
from egzos.ledger import Ledger
from egzos.model import Node, Token
from egzos.store.items import Store
from egzos.store.nodes import NodeService

OWNER = "self"


@pytest.fixture
def store(backend: Any, blobs: Any) -> Store:
    ledger = Ledger(backend)
    nodes = NodeService(backend, ledger)
    nodes.ensure_roots(actor=OWNER, principal="interactive")
    store = Store(backend, ledger, nodes, blobs)
    covers = lambda token, node: "*" in token.scopes  # noqa: E731
    store.covers = nodes.covers = covers
    return store


def _token(caps: list[str], scopes: list[str]) -> Token:
    return Token(id=ulid(), principal="interactive", owner=OWNER, client="cli",
                 capabilities=caps, scopes=scopes)


def _written(store: Store) -> tuple:
    b = store.backend
    nodes = b.list_nodes()
    items = b.query([n.id for n in nodes], include_tombstoned=True)
    return [n.id for n in nodes], [i.id for i in items], len(list(b.audit_iter()))


def _refusal(call) -> tuple[type, str]:
    with pytest.raises(Exception) as e:
        call()
    return type(e.value), str(e.value)


@pytest.mark.parametrize("case", ["inbox", "scope", "bad-kind"])
def test_add_without_remember_is_refused_as_an_uncovered_scope(store: Store, case: str):
    thread = store.nodes.create("thread", "t", store.nodes.inbox(), token=None, actor=OWNER,
                                principal="interactive")
    args = {"body": "x", "actor": OWNER, "principal": "interactive"}
    if case != "inbox":
        args["scope"] = thread
    if case == "bad-kind":
        args["kind"] = "zzz"
    before = _written(store)
    lacking = _refusal(lambda: store.add(token=_token(["fetch"], ["*"]), **args))
    uncovered = _refusal(lambda: store.add(token=_token(["remember"], ["project:else"]), **args))
    assert lacking == uncovered
    assert _written(store) == before


def test_create_without_admin_is_refused_as_an_absent_parent(store: Store):
    nodes, parent = store.nodes, store.nodes.user_root()
    gone = Node(id=ulid(), type="project", name="gone", parent=parent.id)
    before = _written(store)

    def create(token: Token, at=parent):
        return nodes.create("team", "t", at, token=token, actor=OWNER, principal="interactive")

    lacking = _refusal(lambda: create(_token(["organize", "fetch"], ["*"])))
    uncovered = _refusal(lambda: create(_token(["admin"], ["project:else"])))
    absent = _refusal(lambda: create(_token(["admin"], ["*"]), gone))
    assert lacking == uncovered == absent
    assert _written(store) == before
