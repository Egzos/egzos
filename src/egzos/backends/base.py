# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
The backend contract, skeleton edition (v0.3 §8): put / get / query / tombstone / audit_append.
The backend returns candidates; the resolver applies precedence, trust and key-override.

This Protocol is the UNION the skeleton needed to run. The freeze splits it (Chief, 2026-09-21,
F3) into two contracts: ItemStore — put / get / query / tombstone, pluggable and delegable
(sqlite → postgres → mem0/zep) — and ContainerState — nodes, tokens, proposals and the audit
chain, sqlite by default, postgres at Phase 5, NEVER delegated to a third-party store. Blobs are
a third seam already: the blob store sits inside the store module (v0.5 §D, R5).
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable, Iterable, Iterator
from contextlib import AbstractContextManager
from typing import Any, Protocol

# Declared in the shared types (storage.md §3.6) and exported here too, so the ledger's and the
# sqlite backend's `from egzos.backends.base import ChainConflict` stay as they are.
from egzos._types import ChainConflict as ChainConflict
from egzos.model import ContextItem, Node, Token

log = logging.getLogger(__name__)

def holds_nul(value: Any) -> bool:
    """Whether a string in `value`, a key or an item at any depth, holds U+0000: no store keeps
    one outside a document (storage.md §3.7)."""
    return _any_string(value, lambda s: "\0" in s)


def _well_formed(text: str) -> bool:
    try:
        text.encode("utf-8")  # strict UTF-8 encodes every scalar value and no surrogate
    except UnicodeEncodeError:
        return False
    return True


def malformed(value: Any) -> bool:
    """Whether a string in `value`, a key or an item at any depth, holds U+0000 or is not
    well-formed Unicode (a surrogate code point outside a pair): request strings must be
    well-formed Unicode with no U+0000, so every door refuses either first (rest.md §3)."""
    return _any_string(value, lambda s: "\0" in s or not _well_formed(s))


def _any_string(value: Any, test: Callable[[str], bool]) -> bool:
    stack = [value]  # walked, not recursed, so no depth of nesting raises
    while stack:
        v = stack.pop()
        if isinstance(v, str):
            if test(v):
                return True
        elif isinstance(v, dict):
            stack.extend(v.keys())
            stack.extend(v.values())
        elif isinstance(v, (list, tuple)):
            stack.extend(v)
    return False


def refuse_nul(*values: Any) -> None:
    """storage.md §3.7: a value a backend stores or matches by, outside a document, is refused
    before any write when it holds U+0000, on every backend alike."""
    if holds_nul(values):
        raise ValueError("U+0000 is kept only inside a document")


def place_ready(missing: str | None) -> bool:
    """`deleted_ready`'s answer (storage.md §3.8): where a piece of the place for deleted bytes is
    missing or defined otherwise, one log line names it by kind, never by a value."""
    if missing is not None:
        log.warning("the place for deleted bytes is not ready: %s", missing)
    return missing is None


def naming(docs: Iterable[tuple[str]], path: tuple[str, ...], value: str) -> list[Any]:
    """The documents among `docs` whose value at `path` is `value`, by id. An indexed lookup reads
    each document it found again, since its index reads `?` for one it could not read (§2)."""
    found = []
    for (doc,) in docs:
        at = record = json.loads(doc)
        for key in path:
            at = at.get(key) if isinstance(at, dict) else None
        if at == value:
            found.append(record)
    return sorted(found, key=lambda d: d["id"])


class Backend(Protocol):
    # A human-only act's writes (moves, the proposal's status, the chain) land together or not at
    # all: a failure mid-act leaves nothing half-done for "Nothing changed" to misreport.
    def atomic(self) -> AbstractContextManager[None]: ...

    # nodes
    def put_node(self, node: Node) -> None: ...
    def get_node(self, node_id: str) -> Node | None: ...
    def list_nodes(self, parent: str | None = None, type: str | None = None) -> list[Node]: ...
    def find_root(self, type: str) -> Node | None: ...

    # items
    def put(self, item: ContextItem) -> None: ...
    def get(self, item_id: str) -> ContextItem | None: ...
    def query(
        self,
        scopes: Iterable[str],
        *,
        kinds: Iterable[str] | None = None,
        key: str | None = None,
        statuses: Iterable[str] | None = None,
        text: str | None = None,
        include_tombstoned: bool = False,
    ) -> list[ContextItem]: ...
    def tombstone(self, item_id: str) -> bool: ...
    def items_naming(self, sha256: str) -> list[ContextItem]: ...

    # audit (append-only; the ledger computes the chain, the backend only appends). A second
    # append after the same `prev_hash` raises ChainConflict, so the chain cannot fork.
    def audit_append(self, entry: dict[str, Any]) -> dict[str, Any]: ...
    def audit_last(self) -> dict[str, Any] | None: ...
    def audit_iter(self) -> Iterator[dict[str, Any]]: ...
    def audit_tail(self, n: int) -> list[dict[str, Any]]: ...

    # tokens
    def put_token(self, token: Token) -> None: ...
    def get_token(self, token_id: str) -> Token | None: ...
    def list_tokens(self) -> list[Token]: ...

    # pending proposals (cross-audience moves, staged artifacts)
    def put_proposal(self, proposal: dict[str, Any]) -> None: ...
    def get_proposal(self, proposal_id: str) -> dict[str, Any] | None: ...
    def list_proposals(self, status: str | None = None) -> list[dict[str, Any]]: ...
