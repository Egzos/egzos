# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Append-only, hash-chained audit (v0.4 §15; a3-ledger charter). Each entry carries the hash of the
previous one; verification fails loudly and specifically. Reads are logged, not just writes.

The event taxonomy is `_types.EVENTS` (spec/contracts/events.md §1); an append outside it is
refused, and so is `principal: none` under any event outside `_types.PRINCIPAL_NONE_EVENTS`
(events.md §2): a read, a pull or an act is never unattributed. The converse holds too (#159):
those five carry `none` and nothing else, so the principal never tells a reader which cause a
uniform page had.
"""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any

from egzos._types import EVENTS as CONTRACT_EVENTS
from egzos._types import GENESIS_HASH, PRINCIPAL_NONE_EVENTS, PRINCIPALS
from egzos.backends.base import Backend, ChainConflict
from egzos.model import canonical, now_iso

GENESIS = GENESIS_HASH

# The vocabulary is the contract's (`_types.py`, events.md §1), imported, never restated.
EVENTS: tuple[str, ...] = CONTRACT_EVENTS


def _hash(prev_hash: str, body: dict[str, Any]) -> str:
    return hashlib.sha256((prev_hash + canonical(body)).encode("utf-8")).hexdigest()


#: The user an agent acts for, while a request it made runs (identity.md §3a): every entry that
#: request appends names both, the agent as `actor` and the user as `details.for`.
_acting_for: ContextVar[str | None] = ContextVar("acting_for", default=None)


#: The client id of the terminal a person's request came through (identity.md §3a): every entry
#: that request appends names the person as `actor` and the terminal as `details.terminal`.
_through_terminal: ContextVar[str | None] = ContextVar("through_terminal", default=None)


#: The chain's head each ledger last appended inside `Ledger.run`, by ledger; None outside one.
_heads: ContextVar[dict[int, dict[str, Any] | None] | None] = ContextVar("heads", default=None)


@contextmanager
def acting_for(user: str | None) -> Iterator[None]:
    """Stamp `details.for` on every entry appended inside, wherever in the engine it is made."""
    reset = _acting_for.set(user)
    try:
        yield
    finally:
        _acting_for.reset(reset)


@contextmanager
def through_terminal(client_id: str | None) -> Iterator[None]:
    """Stamp `details.terminal` on every entry appended inside, `step_up` included, wherever in
    the engine it is made, as `acting_for` stamps `details.for` (identity.md §3a)."""
    reset = _through_terminal.set(client_id)
    try:
        yield
    finally:
        _through_terminal.reset(reset)


@contextmanager
def attributed(token: Any) -> Iterator[None]:
    """Both stamps a caller's token asks for, for every entry appended inside: `details.for` for
    an agent, `details.terminal` for a person at a terminal (identity.md §3a, rest.md §4). A token
    that is neither stamps nothing. The door wraps each verified request in it, and a `BlobGrant`
    redeemed with no bearer wraps its entries in the token its descriptor names (rest.md §6)."""
    with acting_for(getattr(token, "acting_for", None)), \
            through_terminal(getattr(token, "terminal", None)):
        yield


class Ledger:
    def __init__(self, backend: Backend):
        self.backend = backend

    def append(
        self,
        event: str,
        *,
        actor: str,
        principal: str,
        subject: str | None = None,
        scope: str | None = None,
        **details: Any,
    ) -> dict[str, Any]:
        if event not in EVENTS:
            raise ValueError(f"unknown audit event {event!r}")
        if principal not in PRINCIPALS:
            raise ValueError(f"unknown audit principal {principal!r}")
        if principal == "none" and event not in PRINCIPAL_NONE_EVENTS:
            raise ValueError(f"audit event {event!r} cannot be unattributed")
        if event in PRINCIPAL_NONE_EVENTS and principal != "none":
            raise ValueError(f"audit event {event!r} carries no caller")
        user = _acting_for.get()
        if user is not None and principal != "none":
            details = {**details, "for": user}
        terminal = _through_terminal.get()
        if terminal is not None and principal != "none":
            details = {**details, "terminal": terminal}
        # Read the head, chain onto it, append. Two processes (the CLI and `serve --mcp`) can read
        # the same head; the backend accepts one successor per entry, and the loser re-chains.
        # Inside `run`, the head this ledger appended last is chained onto without a read.
        heads = _heads.get()
        held = heads is not None and id(self) in heads
        for _ in range(64):
            last = heads[id(self)] if held and heads[id(self)] is not None \
                else self.backend.audit_last()
            prev_hash = last["hash"] if last else GENESIS
            body = {
                "ts": now_iso(),
                "event": event,
                "actor": actor,
                "principal": principal,
                "subject": subject,
                "scope": scope,
                "details": details,
                "prev_hash": prev_hash,
            }
            entry = {**body, "hash": _hash(prev_hash, body)}
            try:
                appended = self.backend.audit_append(entry)
            except ChainConflict:
                if held:
                    heads[id(self)] = None  # read the head again
                continue
            if held:
                heads[id(self)] = appended
            return appended
        raise ChainConflict("could not append after 64 attempts: the chain head keeps moving")

    @contextmanager
    def run(self) -> Iterator[None]:
        """A run of appends inside one block under the write lock: each chains onto the entry
        appended before it in the run, and the head is read from the store once, at the first.
        Opened inside the block and ended before it, whether it commits or rolls back, so what is
        kept never outlives the block; a run opened inside another joins it."""
        heads = _heads.get()
        if heads is not None and id(self) in heads:
            yield
            return
        reset = _heads.set({**(heads or {}), id(self): None})
        try:
            yield
        finally:
            _heads.reset(reset)

    def tail(self, n: int = 20) -> list[dict[str, Any]]:
        return self.backend.audit_tail(n)

    def verify(self) -> dict[str, Any]:
        """Walk the chain from genesis. Returns {ok, entries, broken_at, reason}."""
        prev = GENESIS
        count = 0
        for entry in self.backend.audit_iter():
            count += 1
            body = {
                k: entry[k]
                for k in (
                    "ts",
                    "event",
                    "actor",
                    "principal",
                    "subject",
                    "scope",
                    "details",
                    "prev_hash",
                )
            }
            if entry["prev_hash"] != prev:
                return {
                    "ok": False,
                    "entries": count,
                    "broken_at": entry["seq"],
                    "reason": f"prev_hash mismatch: expected {prev[:12]}…, "
                    f"found {entry['prev_hash'][:12]}…",
                }
            if _hash(prev, body) != entry["hash"]:
                return {
                    "ok": False,
                    "entries": count,
                    "broken_at": entry["seq"],
                    "reason": "entry hash does not match its content (entry rewritten)",
                }
            prev = entry["hash"]
        return {"ok": True, "entries": count, "head": prev}
