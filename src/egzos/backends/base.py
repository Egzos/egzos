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

import dataclasses
import json
import logging
import re
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager
from typing import Any, Protocol

# Declared in the shared types (storage.md §3.6) and exported here too, so the ledger's and the
# sqlite backend's `from egzos.backends.base import ChainConflict` stay as they are.
from egzos._types import ChainConflict as ChainConflict
from egzos._types import DeletedRecord
from egzos.model import ContextItem, Node, Token

log = logging.getLogger(__name__)

#: `audit_newest_each` (storage.md §3): the entries one read takes for a description, newest
#: first, and the reads it makes for one before the chain is walked for it instead.
NEWEST_CANDIDATES = 64
NEWEST_ROUNDS = 4
#: The most values of a description whose text a read tests rows on.
NEWEST_TEXTS = 5
#: The newest rows every description is tested on first, in one read: this many for each, and
#: fewer as the descriptions are more, `NEWEST_ROWS` in all. And how many descriptions not
#: answered there are each read to the chain's end: more than that are answered by one walk for
#: all of them. So a call's cost has a bound that the number of descriptions does not move.
NEWEST_WINDOW = 1000
NEWEST_ROWS = 16_000
NEWEST_DEEP = 4
#: The values a description may name beside `details`.
_NAMED = ("event", "actor", "subject")
#: A string the chain's writer (`json.dumps`, on both stores) stores as itself between two
#: quotes, as does any writer that escapes only what JSON makes it escape, and those that
#: escape `/`, `<`, `>` or `&` beside: letters, digits, the space and `-._:@`.
_PLAIN = re.compile(r"[A-Za-z0-9 ._:@-]+")


def entry_has(entry: Mapping[str, Any], want: Mapping[str, Any]) -> bool:
    """Whether `entry` is one `want` describes (`audit_newest_each`, storage.md §3): its `event`,
    `actor` and `subject` equal those `want` names, and its `details` hold each key `want`'s
    `details` name with that value. The one exact test, on every backend and in the walk."""
    details, asked = entry.get("details") or {}, want.get("details") or {}
    return (all(entry.get(name) == want[name] for name in _NAMED if name in want)
            and all(details.get(key) == value for key, value in asked.items()))


def held_texts(want: Mapping[str, Any]) -> list[str] | None:
    """Texts the stored document of every entry `want` describes holds: its values,
    `NEWEST_TEXTS` of them at most, each between two quotes, as the chain's writer stores a
    string of `_PLAIN`'s characters. A document can hold them and be another entry (the exact test
    is `entry_has`); one that lacks any of them is never the entry. The longest come first and
    a person's name (`user:`…) last: most entries of a chain hold one, so the others rule a row
    out sooner; the order changes no answer. None where a value is not such a string, or `want`
    names none: the store then walks the chain."""
    values = [want[name] for name in _NAMED if name in want]
    values += (want.get("details") or {}).values()
    if not values or not all(isinstance(v, str) and _PLAIN.fullmatch(v) for v in values):
        return None
    first = sorted(set(values), key=lambda v: (v.startswith("user:"), -len(v), v))
    return [f'"{v}"' for v in first[:NEWEST_TEXTS]]


def newest_each(
    wanted: Iterable[Mapping[str, Any]],
    first: Callable[[dict[int, list[str]], int, int | None], dict[int, list[dict[str, Any]]]],
    more: Callable[[list[str], int, int], list[dict[str, Any]]],
    walk: Callable[[], Iterator[dict[str, Any]]],
) -> list[dict[str, Any] | None]:
    """`audit_newest_each`'s answer on any backend (storage.md §3). `first(texts, n, window)`
    reads, for every description given by its place in `wanted`, its newest `n` entries whose
    documents hold its texts, newest first, among the newest `window` rows of the chain, or among
    all of them where `window` is None; `more(texts, seq, n)` reads one description's next ones,
    older than `seq`; `walk` reads the whole chain, oldest first.

    Every description that has texts is tried on the chain's newest rows (`NEWEST_WINDOW` of
    them, fewer where the descriptions are many: `NEWEST_ROWS` in all, and none where they are
    more than that) and answered by the first candidate `entry_has` accepts. Those left are
    read to the chain's end where they are `NEWEST_DEEP` at most: answered by the first
    candidate accepted, by None once fewer candidates came back than were asked for, and by the
    walk after `NEWEST_ROUNDS` reads of only other entries. More than `NEWEST_DEEP`, and every
    description that has no texts, are answered by one walk for all of them."""
    wanted = list(wanted)
    texts = {i: found for i, want in enumerate(wanted) if (found := held_texts(want)) is not None}
    out: list[dict[str, Any] | None] = [None] * len(wanted)
    walked = [i for i in range(len(wanted)) if i not in texts]
    window = min(NEWEST_WINDOW, NEWEST_ROWS // len(texts)) if texts else 0
    near = first(texts, NEWEST_CANDIDATES, window) if window else {}  # past NEWEST_ROWS, no read
    for i in texts:
        out[i] = next((entry for entry in near.get(i, []) if entry_has(entry, wanted[i])), None)
    left = {i: held for i, held in texts.items() if out[i] is None}
    if len(left) > NEWEST_DEEP:
        walked += left
    elif left:
        deep = first(left, NEWEST_CANDIDATES, None)
        for i, held in left.items():
            batch = deep.get(i, [])
            for reads in range(NEWEST_ROUNDS, 0, -1):
                out[i] = next((entry for entry in batch if entry_has(entry, wanted[i])), None)
                if out[i] is not None or len(batch) < NEWEST_CANDIDATES:
                    break
                if reads == 1:  # only other entries, read after read: the walk decides
                    walked.append(i)
                    break
                batch = more(held, batch[-1]["seq"], NEWEST_CANDIDATES)
    if walked:
        _walk_for(wanted, walked, walk(), out)
    return out


def _walk_for(wanted: list[Mapping[str, Any]], walked: list[int],
              chain: Iterator[dict[str, Any]], out: list[dict[str, Any] | None]) -> None:
    """One walk of the chain for every description in `walked`: `out` gets, for each, the last
    entry `entry_has` accepts. Descriptions naming the same fields are found by their values in
    one lookup an entry, so the walk costs what it costs for one, however many they are; a
    description with a value that cannot be looked up is tested on every entry."""
    alike: dict[tuple[tuple[str, ...], tuple[str, ...]], dict[tuple, list[int]]] = {}
    slow = []
    for i in walked:
        want, asked = wanted[i], wanted[i].get("details") or {}
        names = tuple(n for n in _NAMED if n in want)
        try:
            keys = tuple(sorted(asked))
            values = alike.setdefault((names, keys), {})
            values.setdefault((*(want[n] for n in names), *(asked[k] for k in keys)), []).append(i)
        except TypeError:  # a list or a mapping as a value, or keys that do not sort
            slow.append(i)
    for entry in chain:
        details = entry.get("details") or {}
        for (names, keys), values in alike.items():
            held = (*(entry.get(n) for n in names), *(details.get(k) for k in keys))
            try:
                found = values.get(held)
            except TypeError:  # this entry holds a list or a mapping there: no value asked for
                found = None
            for i in found or ():
                out[i] = entry
        for i in slow:
            if entry_has(entry, wanted[i]):
                out[i] = entry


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


def place_ready(missing: str | None, said: str | None = None) -> bool:
    """`deleted_ready`'s answer (storage.md §3.8): where a piece of the place for deleted bytes is
    missing or defined otherwise, one log line names it by kind, never by a value, unless `said`,
    the backend's latest answer, named the same piece: once an open, however often it is read."""
    if missing is not None and missing != said:
        log.warning("the place for deleted bytes is not ready: %s", missing)
    return missing is None


class PlaceSaid:
    """What one backend's `deleted_ready` has said (storage.md §3.8; #475): the piece its latest
    answer found missing, and whether a piece was missing, not a read that failed. The first
    ready answer after such a piece says, once for that piece's time away, that the place is
    taken up, so the log never ends on "not ready" while the place is ready; a backend ready from
    the start, or whose only not-ready lines were reads that failed, says nothing more."""

    def __init__(self) -> None:
        self.missing: str | None = None  # the piece the latest answer found missing
        self.waiting = False  # a piece was missing, and the ready line is not yet said

    def answer(self, missing: str | None, *, unread: bool = False) -> bool:
        """`place_ready`'s answer, its warning as before; `unread`: `missing` is a failed read."""
        ready = place_ready(missing, self.missing)
        if missing is not None and not unread:
            self.waiting = True
        elif ready and self.waiting:
            # a warning, as its not-ready line is: a door logs nothing below one (#475)
            log.warning("the place for deleted bytes is ready now: an approved agent's file is "
                        "kept at once")
            self.waiting = False
        self.missing = missing
        return ready


def naming(docs: Iterable[tuple[str]], path: tuple[str, ...], value: str | frozenset[str]
           ) -> list[Any]:
    """The documents among `docs` whose value at `path` is `value`, or one of them, by id. An
    indexed lookup reads each document it found again, since its index reads `?` for one it could
    not read (§2)."""
    found = []
    for (doc,) in docs:
        at = record = json.loads(doc)
        for key in path:
            at = at.get(key) if isinstance(at, dict) else None
        if at == value if isinstance(value, str) else isinstance(at, str) and at in value:
            found.append(record)
    return sorted(found, key=lambda d: d["id"])


#: One record per address (storage.md §3.8): a second write replaces the first in place, since
#: no record is ever deleted, and its marks are columns beside it for the partial indexes.
PUT_DELETED = ("INSERT INTO deleted_blobs (sha256, purge_after, settled, purged, doc)"
               " VALUES (%s, %s, %s, %s, %s) ON CONFLICT (sha256) DO UPDATE SET"
               " purge_after = excluded.purge_after, settled = excluded.settled,"
               " purged = excluded.purged, doc = excluded.doc")
#: `PUT_DELETED` for several records in one statement, one array per column, on Postgres.
PUT_DELETED_ALL = ("INSERT INTO deleted_blobs (sha256, purge_after, settled, purged, doc)"
                   " SELECT * FROM unnest(%s::text[], %s::text[], %s::boolean[], %s::boolean[],"
                   " %s::text[]) ON CONFLICT (sha256) DO UPDATE SET"
                   " purge_after = excluded.purge_after, settled = excluded.settled,"
                   " purged = excluded.purged, doc = excluded.doc")
#: The order the records due are read in, their time then their address, and the columns of the
#: index that serves it (storage.md §3.8), so that records due in the same second come back in one
#: fixed order, which a read need not sort.
DUE_ORDER = "purge_after, sha256"


#: A record's address is a digest and its time UTC, as the chain's `ts` is written, so that the
#: text order the due index compares is the order of the times.
_DIGEST = re.compile("[0-9a-f]{64}")
_UTC = re.compile("[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z")


def utc(now: Any) -> str:
    """`now` as the records' times are compared with it, or ValueError for any other form."""
    refuse_nul(now)
    if not (isinstance(now, str) and _UTC.fullmatch(now)):
        raise ValueError("a time is UTC, written as the chain's ts is")
    return now


def deleted_row(record: Any) -> tuple[str, str, bool, bool, str]:
    """A record's columns and its document, as `PUT_DELETED` writes them: all eight fields, a
    digest, a time as `utc` takes it, and the marks booleans, so that a column never reads
    otherwise than its document."""
    if any(key not in record for key in DeletedRecord.__required_keys__):
        raise ValueError("a record holds all eight of its fields")
    refuse_nul(record["sha256"], record["purge_after"])
    utc(record["purge_after"])
    if not (isinstance(record["sha256"], str) and _DIGEST.fullmatch(record["sha256"])):
        raise ValueError("a record's address is a sha256 digest in lowercase hex")
    if not (type(record["settled"]) is bool and type(record["purged"]) is bool):
        raise ValueError("a record's marks are true or false")
    return (record["sha256"], record["purge_after"], record["settled"], record["purged"],
            json.dumps(record))


def run_queued(queued: Iterable[Callable[[], object]]) -> None:
    """What waited for a COMMIT that went through (storage.md §3.6), in the order queued. The act
    it followed is committed, so a failure here is never that act's: one that raises is logged by
    the kind of its failure alone, never its text, and the next still runs. Only `Exception` is
    taken so: a stop of the process still stops."""
    for fn in queued:
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - whatever it is, the act before it has committed
            log.warning("work queued for after a commit failed (%s)", type(e).__name__)


def live_node(doc: dict[str, Any]) -> Node | None:
    """The node a stored document holds, or None where it is marked removed (storage.md §3): a
    removal is a `put_node` with `removed_at` set, and `get_node`, `list_nodes` and `find_root`
    never return a removed node."""
    return None if doc.get("removed_at") else Node.from_dict(doc)


def mutated(lifecycle: dict[str, Any], now: str) -> dict[str, Any]:
    """`lifecycle` after one mutation of its item (context-item.md §6): `version` up by one and
    `updated_at` at `now`. A move, a quarantine and a tombstone each take it once, in the write
    that changes the item."""
    return {**lifecycle, "updated_at": now, "version": int(lifecycle.get("version", 1)) + 1}


def tombstoned(item: ContextItem, now: str) -> ContextItem:
    """`item` as its tombstone writes it: `tombstoned` set, one mutation (`mutated`). Every store
    writes a tombstone through this, one item or many, so the change cannot differ between them."""
    return dataclasses.replace(item, lifecycle={**mutated(item.lifecycle, now), "tombstoned": True})


#: The entries that make what they are about (rest.md §4.8): `copy_entry(..., made=True)` answers
#: a subject's earliest entry where it is one of these.
MAKING = ("item.copy", "item.add", "node.create")


def first_copy(rows: list[tuple[int, str]], item_id: str, *, made: bool = False) -> Any:
    """`copy_entry`'s answer from the first entry its index found for the subject: that entry,
    where it is about the subject and is its `item.copy`, or with `made` any entry of `MAKING`;
    anything else is None, read as no copy and no maker."""
    if not rows:
        return None
    entry = {**json.loads(rows[0][1]), "seq": rows[0][0]}
    events = MAKING if made else ("item.copy",)
    return entry if entry.get("subject") == item_id and entry.get("event") in events else None


def first_copies(found: dict[str, tuple[int, str]], keys: dict[str, str], *, made: bool = False
                 ) -> dict[str, Any]:
    """`copy_entries`' answer: for each item id in `keys`, `first_copy` of the first entry the
    index found for its lookup key (`found`, by key), the ids it answers None for left out."""
    copies = {}
    for item_id, key in keys.items():
        entry = first_copy([found[key]], item_id, made=made) if key in found else None
        if entry is not None:
            copies[item_id] = entry
    return copies


def newest_tombstones(found: dict[str, tuple[int, str]], keys: dict[str, str]
                      ) -> dict[str, Any]:
    """`tombstone_entries`' answer: for each item id in `keys`, the entry its index found for its
    lookup key (`found`, by key), read again, where it is about that item and is an
    `item.tombstone`; any other id is left out."""
    entries = {}
    for item_id, key in keys.items():
        if key not in found:
            continue
        seq, doc = found[key]
        entry = {**json.loads(doc), "seq": seq}
        if entry.get("subject") == item_id and entry.get("event") == "item.tombstone":
            entries[item_id] = entry
    return entries


def item_row(item: ContextItem) -> tuple[Any, ...]:
    """An item's columns and its document, as `put` and `put_items` write them."""
    created_at = item.lifecycle.get("created_at", "")
    refuse_nul(item.id, item.kind, item.scope, item.key, item.status, created_at)
    return (item.id, item.kind, item.scope, item.key, item.status,
            bool(item.lifecycle.get("tombstoned")), created_at, json.dumps(item.to_dict()))


def node_row(node: Node) -> tuple[Any, ...]:
    """A node's columns and its document, as `put_node` and `put_nodes` write them."""
    refuse_nul(node.id, node.type, node.name, node.parent)
    return (node.id, node.type, node.name, node.parent, json.dumps(node.to_dict()))


def last_of_each(rows: Iterable[tuple[Any, ...]]) -> list[tuple[Any, ...]]:
    """`rows` as writing them one by one leaves them: one per key (the first column), the last
    written, at the place of its last write."""
    kept: dict[Any, tuple[Any, ...]] = {}
    for row in rows:
        kept.pop(row[0], None)
        kept[row[0]] = row
    return list(kept.values())


class Backend(Protocol):
    # A human-only act's writes (moves, the proposal's status, the chain) land together or not at
    # all: a failure mid-act leaves nothing half-done for "Nothing changed" to misreport.
    def atomic(self) -> AbstractContextManager[None]: ...
    # The connection let go on purpose: a block still open is rolled back, never committed.
    def close(self) -> None: ...

    # nodes
    def put_node(self, node: Node) -> None: ...
    def get_node(self, node_id: str) -> Node | None: ...
    def list_nodes(self, parent: str | None = None, type: str | None = None) -> list[Node]: ...
    def find_root(self, type: str) -> Node | None: ...
    def put_nodes(self, nodes: Iterable[Node]) -> None: ...

    # items
    def put(self, item: ContextItem) -> None: ...
    def put_items(self, items: Iterable[ContextItem]) -> None: ...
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
    def items_naming_any(self, sha256s: Iterable[str]) -> list[ContextItem]: ...

    # audit (append-only; the ledger computes the chain, the backend only appends). A second
    # append after the same `prev_hash` raises ChainConflict, so the chain cannot fork.
    def audit_append(self, entry: dict[str, Any]) -> dict[str, Any]: ...
    def audit_append_all(self, entries: list[dict[str, Any]]) -> list[dict[str, Any]]: ...
    def audit_last(self) -> dict[str, Any] | None: ...
    def audit_at(self, seq: int) -> dict[str, Any] | None: ...
    def audit_iter(self) -> Iterator[dict[str, Any]]: ...
    def audit_tail(self, n: int) -> list[dict[str, Any]]: ...
    def audit_newest_each(
        self, wanted: Iterable[Mapping[str, Any]]
    ) -> list[dict[str, Any] | None]: ...

    # tokens
    def put_token(self, token: Token) -> None: ...
    def get_token(self, token_id: str) -> Token | None: ...
    def list_tokens(self) -> list[Token]: ...

    # pending proposals (cross-audience moves, staged artifacts)
    def put_proposal(self, proposal: dict[str, Any]) -> None: ...
    def get_proposal(self, proposal_id: str) -> dict[str, Any] | None: ...
    def list_proposals(self, status: str | None = None) -> list[dict[str, Any]]: ...
