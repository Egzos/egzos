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


#: Each ledger's open `Ledger.run`, by ledger; None outside one.
_runs: ContextVar[dict[int, _Run] | None] = ContextVar("runs", default=None)


class _Run:
    """A run's entries, each chained onto the one before it and given the seq the store will give
    it, held until the run ends; `head` is the chain's head as read from the store at its first."""

    def __init__(self) -> None:
        self.read = False
        self.head: dict[str, Any] | None = None
        self.entries: list[dict[str, Any]] = []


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
        run = (_runs.get() or {}).get(id(self))
        if run is not None:
            return self._held(run, event, actor, principal, subject, scope, details)
        # Read the head, chain onto it, append. Two processes (the CLI and `serve --mcp`) can read
        # the same head; the backend accepts one successor per entry, and the loser re-chains.
        for _ in range(64):
            last = self.backend.audit_last()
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
                return self.backend.audit_append(entry)
            except ChainConflict:
                continue
        raise ChainConflict("could not append after 64 attempts: the chain head keeps moving")

    def _held(self, run: _Run, event: str, actor: str, principal: str, subject: str | None,
              scope: str | None, details: dict[str, Any]) -> dict[str, Any]:
        """An entry of a run: chained onto the run's last (the head, read once, at its first),
        given the seq after it, returned as the store will hold it, and appended when it ends."""
        if not run.read:
            run.head, run.read = self.backend.audit_last(), True
        last = run.entries[-1] if run.entries else run.head
        prev_hash = last["hash"] if last else GENESIS
        body = {"ts": now_iso(), "event": event, "actor": actor, "principal": principal,
                "subject": subject, "scope": scope, "details": details, "prev_hash": prev_hash}
        entry = {**body, "hash": _hash(prev_hash, body), "seq": (last["seq"] if last else 0) + 1}
        run.entries.append(entry)
        return dict(entry)

    @contextmanager
    def run(self) -> Iterator[None]:
        """A run of appends inside one block under the write lock, refused outside one: each entry
        chains onto the one before it in the run, the head read from the store once, at the first,
        and is returned at once with the seq after the one before it, which nobody else can take
        while the block holds the lock. They reach the store in one `audit_append_all` as the run
        ends without an error, inside the block; a seq the store gives otherwise than promised
        raises `ChainConflict`, as the store's own refusal does, and the block, left by that
        error, rolls back. A run left by an error appends nothing, and its block rolls back with
        that error too. A run opened inside another joins it."""
        runs = _runs.get()
        if runs is not None and id(self) in runs:
            yield
            return
        outside: list[bool] = []
        self.backend.after_commit(lambda: outside.append(True))  # at once only outside a block
        if outside:
            raise RuntimeError("a run of appends is opened inside a block")
        run = _Run()
        reset = _runs.set({**(runs or {}), id(self): run})
        try:
            yield
        finally:
            _runs.reset(reset)
        if not run.entries:
            return
        stored = self.backend.audit_append_all(
            [{k: v for k, v in e.items() if k != "seq"} for e in run.entries])
        if [e["seq"] for e in stored] != [e["seq"] for e in run.entries]:
            raise ChainConflict("the store gave a run's entries other seqs than promised")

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
