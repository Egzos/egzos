# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Artifact upload (spec/contracts/rest.md §4.4): open, bytes, item, and the discard of an orphan.

An upload is bound to the principal that opened it (`Token.id`) and is live for an hour. Its bytes
are staged, never `put`, so staging never answers whether the content already exists; its item is
written `unverified` like every write. A person's bytes are promoted with the item, an agent's stay
staged unless `keeps` holds. The bytes and the item are two spends of one id, each an atomic
check-and-mark. Nothing staged is deleted on a timer (v0.7 §Z): an upload that expired with its
bytes staged is an orphan, listed to its opener, an agent's to the person it serves, and to an admin
until one of them discards it. What a person holds is capped once for them and every agent serving
them (v0.7 §AC); an agent's opens with no bytes yet are its own to count, and hold no slot until
its bytes arrive, which its person's cap may refuse (v0.7 §AL). A person's tombstone of the item
is the other decision: it frees the slot, and deletes the staged bytes no other upload or staged
item, a copy included, still holds (rest.md §4).
"""

from __future__ import annotations

import calendar
import contextlib
import dataclasses
import logging
import math
import re
import threading
import time
from collections.abc import Callable, Iterable, Iterator
from typing import TYPE_CHECKING, Any, NamedTuple

from egzos._ids import ulid, ulid_ms
from egzos._types import NotIndexed, StorageBusy, UploadRecord
from egzos.backends.base import Backend, tombstoned
from egzos.identity import owned_principal, principal_id
from egzos.ledger import Ledger
from egzos.model import ContextItem, Node, Token, now_iso
from egzos.store.blobs import _HASH, BlobStore, _Copy, _is_own, put_url
from egzos.store.deleted import PURGE_DAYS, deletable, move, settle
from egzos.store.items import FileNameTaken, Store, StoreError
from egzos.store.nodes import valid_filename

if TYPE_CHECKING:
    from egzos.container import Container

#: §4.4 item 2: an upload's id is live for an hour after it is opened.
UPLOAD_TTL_SECONDS = 3600
#: §4.4 item 1: uploads a person may hold open, orphaned, or written but still staged, counting
#: every agent serving them; a container `Token` is a person of its own.
MAX_HELD = 16
#: §4.4 item 1: uploads a `client` principal may hold open with no bytes arrived; these hold no
#: slot of its person's `MAX_HELD` (v0.7 §AL).
AGENT_BYTELESS_MAX = 4
#: rest.md §4.7: the largest file `egzos_add_file` carries in the call's own arguments.
FILE_CALL_MAX_BYTES = 131072
#: §4.4 item 2: bodies read at once, counting the one admitted: by one opener, by one person (as
#: `MAX_HELD` counts), and by the `client` principals serving that person between them.
OPENER_READS, PERSON_READS, AGENT_READS = 1, 2, 1
#: §4.4 item 2: a bearer transfer's mark lapses this long after its admission, and is cut off.
TRANSFER_CUTOFF_SECONDS = 1800
#: §4.4 item 2a: an address's transfer is cut off this long after the address's `expires_at`.
ADDRESS_CUTOFF_SECONDS = 900
#: §4.4 item 2a: how long past its mark's time the open-time sweep leaves a transfer's own copy,
#: so a door whose clock runs a little ahead takes none from a transfer still writing it.
SWEEP_GRACE_SECONDS = 60
#: storage.md §3.6: the most unfinished uploads one open-time sweep ends, and the seconds it gives
#: their listing and their ends together; what is left waits for the next open.
SWEEP_ENDS_MOST = 32
SWEEP_ENDS_SECONDS = 20
#: §4.4 item 2: how far ahead a door writes a mark's lease, which it moves forward while the
#: transfer is its own, never past the mark's cut-off.
LEASE_SECONDS = 60
#: §4.4 item 2: how long before its lease a door that could not move it forward stops reading.
LEASE_MARGIN_SECONDS = 2
MIME_MAX = 127
#: A `type/subtype` token (RFC 6838's restricted names), no parameters.
_MIME = re.compile(r"[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*/[A-Za-z0-9][A-Za-z0-9!#$&^_.+-]*")
_DIGEST = re.compile(r"[0-9a-f]{64}")
_ISO = "%Y-%m-%dT%H:%M:%SZ"
log = logging.getLogger(__name__)


class Staged(NamedTuple):
    """A transfer's bytes hashed before the lock, and their name in staging (None: unwritten)."""

    name: str | None
    sha256: str
    size: int


class Read(NamedTuple):
    """What a removal of several items read once in its block, under the lock (rest.md §4.8):
    every upload record, every item naming each address its artifacts name, by address, kept
    as the block writes it (an item it tombstones is held here tombstoned), and each such item's
    upload or None, as `upload_of` answers it."""
    uploads: list[UploadRecord]
    naming: dict[str, dict[str, ContextItem]]
    upload_of: dict[str, UploadRecord | None]


class Admission(NamedTuple):
    """A transfer admitted (§4.4 item 2): the record, its own name (its mark's and its copy's),
    and when its mark lapses, on `clock`."""

    record: UploadRecord
    name: str
    until: float


class Promoted(Exception):
    """A tombstone that refuses promoted items found one, under the lock (rest.md §4: the terminal
    never tombstones what a person promoted)."""


class TooManyUploads(Exception):
    """§4.4 item 1: the caller's person already holds `MAX_HELD` uploads, or a `client` caller
    already holds `AGENT_BYTELESS_MAX` with no bytes. A fact about their own."""


class TooManyBytes(Exception):
    """§4.4 item 1's bound: what the uploads the caller opened keep, with this one, would pass
    `blobs.agent_kept_max_bytes`. A fact about its own."""


class Receiving:
    """A transfer's body hashed, counted and written a piece at a time under its own name
    (`Uploads.receiving`), before the write lock, answering as `Uploads.stage` does for the same
    bytes whole. `take` adds a piece, or answers False, writing none of it, where the piece would
    take the body past the record's `size`; after that, every piece is refused. A record already
    staged is hashed and counted, never written. `done` keeps the copy, an empty one for 0 bytes,
    only where the body is the record's length and sha256, and answers `Staged` with its name;
    at every other end it deletes what was written and answers with no name and the length that
    arrived. `drop` deletes what was written, kept or not, and refuses every later piece; a
    `drop` again, after `done`, or before any piece is safe. It reads and writes no record and
    takes no write lock. Each of the three holds the object's own lock throughout, so calls from
    several threads run one after another and a `drop` waits for the write in flight; the order
    of pieces is the callers'. One `Receiving` per name: two would share one copy."""

    def __init__(self, blobs: BlobStore, record: UploadRecord, name: str):
        self._blobs, self._name = blobs, name
        self._size, self._sha, self._write = record["size"], record["sha256"], not record["staged"]
        self._hash, self._count, self._arrived = _HASH(), 0, 0
        self._copy: _Copy | None = None
        self._over = self._ended = self._kept = False
        self._lock = threading.RLock()

    def take(self, piece: bytes | bytearray) -> bool:
        with self._lock:
            if self._ended:
                return False
            if self._over or self._count + len(piece) > self._size:
                self._over, self._arrived = True, self._arrived + len(piece)
                return False
            if piece and self._write:
                try:
                    if self._copy is None:
                        self._copy = self._blobs._receive(self._name, self._size)
                    self._copy.write(bytes(piece))  # an object store's writer takes bytes alone
                except BaseException:
                    self.drop()
                    raise
            self._hash.update(piece)
            self._count += len(piece)
            self._arrived += len(piece)
            return True

    def done(self) -> Staged:
        with self._lock:
            digest = self._hash.hexdigest()
            if self._kept:
                return Staged(self._name, digest, self._count)
            if not self._ended and self._write and not self._over and (
                    self._count, digest) == (self._size, self._sha):
                self._ended = True
                try:
                    if self._copy is None:  # 0 bytes: `settle` moves a copy that is there
                        self._copy = self._blobs._receive(self._name, self._size)
                    self._copy.close()
                except BaseException:
                    self.drop()
                    raise
                self._kept = True
                return Staged(self._name, digest, self._count)
            self.drop()
            return Staged(None, digest, self._arrived)

    def drop(self) -> None:
        with self._lock:
            self._ended, self._kept = True, False
            copy, self._copy = self._copy, None
            if copy is None:
                return
            try:
                copy.drop()
            except Exception as e:
                log.warning("a transfer's own copy was not deleted (%s); the next open's sweep"
                            " does", type(e).__name__)


def person_of(principal: str, actor: str) -> str | None:
    """Whose upload it is (§4.4, v0.7 §AC), from the opener's `Token.id` and `owner`, both recorded
    at open. A container `Token`'s id is a ULID, which holds no `:`: its own person, whatever owner
    it names. A provider principal's id names one `(client_id, sub)` pair of one kind
    (`principal_of`); a person's, recorded beside `user:<sub>`, is that person; a terminal's,
    recorded beside `user:<sub>` too, is the person at that terminal; and an agent's, recorded
    beside `agent:<client_id>`, serves the person whose id is `principal_id(None, sub)`. What is
    counted per person stays per person (rest.md §6). An id that reads as no pair, or that was
    recorded beside an owner other than its own, is nobody's: None, which answers to an admin
    alone."""
    if ":" not in principal:
        return principal
    read = owned_principal(principal, actor)  # as `agent_kept` reads an agent's upload
    return None if read is None else principal_id(None, read[2])


def valid_open(name: Any, mime: Any, size: Any, sha256: Any, *, limit: int) -> bool:
    """§4.4 item 1's shape, checked before any lookup: the same answer for every container. The
    name's character rule is the one a place's name keeps (`valid_filename`)."""
    return (
        valid_filename(name)
        and isinstance(mime, str) and len(mime) <= MIME_MAX and _MIME.fullmatch(mime) is not None
        and isinstance(size, int) and not isinstance(size, bool) and 0 <= size <= limit
        and isinstance(sha256, str) and _DIGEST.fullmatch(sha256) is not None
    )


def addressable(c: Container, origin: str | None) -> bool:
    """§4.4 item 2a: whether an address can be given at all, with no upload in view: a public
    origin is named and the container's key signs. `egzos_upload_open` asks before it opens."""
    return bool(origin) and c.trust.signs()


def issue(c: Container, token: Token, record: UploadRecord | None, origin: str | None
          ) -> dict[str, str] | None:
    """§4.4 item 2a: a fresh address for the bytes of `record`, as `put_url` on `origin`, the
    container's public origin, and `put_expires_at`; None where none is given: no record, no
    origin (stdio, where the container names none), or Trust gives none (not the caller's own,
    not live with 900 seconds left, its bytes arrived, `remember` lost on its scope, or a key that
    signs nothing). The open's answer and `POST /v1/uploads/{id}/address` both ask here, and only
    for the caller's own answer. It keeps no state and logs nothing."""
    if record is None or not addressable(c, origin) or not Uploads.opened(token, record):
        return None
    address = c.trust.address(record, token)
    if address is None:
        return None
    return {"put_url": put_url(origin, address), "put_expires_at": address["expires_at"]}


class Uploads:
    def __init__(
        self,
        backend: Backend,
        ledger: Ledger,
        blobs: BlobStore,
        store: Store,
        *,
        clock: Callable[[], float] = time.time,
    ):
        self.backend = backend
        self.ledger = ledger
        self.blobs = blobs
        self.store = store
        self.clock = clock
        self._ended: set[tuple[str, str]] = set()  # transfers ended here whose marks still stand
        #: Whether the place for deleted bytes is there (storage.md §3.8), read at a removal that
        #: could move bytes until it is, then kept for this open: until then none moves, as before.
        self.place: bool | None = None
        self._unread: set[str] = set()  # the kinds of failed read `kept_bytes` has logged here
        #: Reading transfers whose upload a discard took (item 2a), each with its mark's `until`.
        self.dropped: dict[str, float] = {}
        #: How far ahead a mark's lease is written (`LEASE_SECONDS` at the door); None, no lease.
        self.lease_seconds: float | None = None
        #: Marks set here and not yet cleared: their upload, the lease last written, and `until`.
        self._leased: dict[str, tuple[str, float, float]] = {}
        #: rest.md §4.4: whether an agent's save, and a save through a tool, may replace a file of
        #: its name. Off: the one removal a save makes is a person's, at the door or at
        #: `egzoscore add`, until the Chief's word.
        self.agents_replace = False

    def _iso(self, at: float) -> str:
        return time.strftime(_ISO, time.gmtime(at))

    def expired(self, record: UploadRecord) -> bool:
        return calendar.timegm(time.strptime(record["expires_at"], _ISO)) <= self.clock()

    def _staged_item(self, record: UploadRecord) -> ContextItem | None:
        """The item written from `record` while its bytes are still staged: an agent's artifact
        nobody has promoted or tombstoned yet."""
        if record["item"] is None or record["promoted"]:
            return None
        item = self.backend.get(record["item"])  # a tombstoned item reads as absent
        return item if item is not None and not self.promoted(item) else None

    def holds(self, record: UploadRecord) -> bool:
        """Whether `record` takes one of its person's `MAX_HELD` slots: open, orphaned, or written
        as an artifact whose bytes are still staged. A person's decision frees a slot. A `client`
        principal's upload whose bytes have not arrived holds none (`byteless`); a record with no
        `client` field was opened before that rule and counts as it always did."""
        if record["discarded"]:
            return False
        if record["item"] is None:
            if record.get("client") and not record["staged"]:
                return False
            return record["staged"] or not self.expired(record)
        return self._staged_item(record) is not None

    def byteless(self, record: UploadRecord) -> bool:
        """Whether `record` is one of its `client` opener's `AGENT_BYTELESS_MAX`: live, not
        discarded, and no bytes arrived."""
        return (bool(record.get("client")) and not record["discarded"] and not record["staged"]
                and not self.expired(record))

    def _person_full(self, record: UploadRecord) -> bool:
        """Whether the person `record`'s opener serves already holds `MAX_HELD` uploads."""
        mine = person_of(record["principal"], record["actor"])
        held = [r for r in self.backend.list_uploads()
                if person_of(r["principal"], r["actor"]) == mine and self.holds(r)]
        return len(held) >= MAX_HELD

    def orphan(self, record: UploadRecord) -> bool:
        return (not record["discarded"] and record["staged"] and record["item"] is None
                and self.expired(record))

    @staticmethod
    def opened(token: Token, record: UploadRecord) -> bool:
        """Whether `token` opened `record`: the `Token.id` and `owner` recorded at open."""
        return record["principal"] == token.id and record["actor"] == token.owner

    def answers_to(self, token: Token, record: UploadRecord) -> bool:
        """Whether `record` is listed to and discarded by `token` short of admin: its opener, and
        once it is an orphan, the person an agent or a terminal opener serves (§4.4: an open
        upload is its opener's). Never another agent or terminal of that person (rest.md §6)."""
        return self.opened(token, record) or (
            self.orphan(record) and token.id == person_of(record["principal"], record["actor"]))

    def kept_bytes(self, token: Token) -> int:
        """§4.4 item 1's bound: the declared sizes of the uploads `token` opened (`opened`, its
        `Token.id`, which every registration of one agent for one person shares) that still count:
        open or orphaned, or written and its item, or a live copy of it, an artifact not
        tombstoned, not quarantined and not promoted by a person. A fixed number of reads: its
        records by `uploads_principal`, and the items naming their addresses in one read of the
        place's index, or where that index is not there, one read of every artifact. Where a
        stored item's document cannot be read there, every upload it wrote counts as held, and
        the kind of the failure is logged once. A person's uploads count toward no agent's bound,
        and the bound counts none for a person: 0."""
        if token.principal != "client":
            return 0
        records = [r for r in self.backend.list_uploads(principal=token.id)
                   if self.opened(token, r) and not r["discarded"]]
        kept = sum(r["size"] for r in records if r["item"] is None
                   and (r["staged"] or not self.expired(r)))
        # rest.md §4.4: what its own save replaced counts while its bytes wait to be deleted.
        kept += sum(r["size"] for r in records if self._waiting(r))
        written = {r["item"]: r for r in records if r["item"] is not None}
        if not written:
            return kept
        shas = frozenset(r["sha256"] for r in written.values())
        try:
            try:
                naming = self.backend.items_naming_any(shas)
            except NotIndexed:
                naming = [i for i in self.backend.query(
                    [n.id for n in self.backend.list_nodes()], kinds=["artifact"],
                    include_tombstoned=True) if isinstance(at := i.content.get("sha256"), str)
                    and at in shas]
        except (ValueError, KeyError, TypeError, AttributeError) as e:
            # A stored item whose document cannot be read: nothing is decided on a guess, so
            # every upload it wrote counts as held, never less than the true count. Only a
            # document's own failures, unlike `_staged_at`: there a failed read keeps bytes,
            # here it could refuse an open, so a store that did not answer stays that failure.
            if (kind := type(e).__name__) not in self._unread:
                self._unread.add(kind)
                log.warning("an agent's bound counted every file it wrote: what names their "
                            "addresses could not be read (%s)", kind)
            return kept + sum(r["size"] for r in written.values())
        by_id = {i.id: i for i in naming if i.kind == "artifact"}
        reach: dict[str, str | None] = {}  # an item's id: the written item its walk ends at
        def end(at: ContextItem | None) -> str | None:
            # Back along `derived_from` to the item an upload wrote, as `agent_file` walks, a
            # person's approval on the way ending it: a copy adds nothing of its own. Every item
            # on a walk remembers where it ended, so each is walked once however long the chain.
            path: dict[str, None] = {}
            found = None
            while at is not None and at.id not in path:
                if at.id in reach:
                    found = reach[at.id]
                    break
                path[at.id] = None
                if at.provenance.get("approved_by"):
                    break
                if at.id in written:
                    found = at.id
                    break
                at = by_id.get(at.provenance.get("derived_from") or "")
            reach.update(dict.fromkeys(path, found))
            return found
        counted = {e for item in by_id.values() if not item.lifecycle.get("tombstoned")
                   and item.status != "quarantined" and (e := end(item)) is not None}
        return kept + sum(written[i]["size"] for i in counted)

    def _waiting(self, record: UploadRecord) -> bool:
        """Whether `record` wrote a file whose bytes its opener's own save sent to the place for
        deleted bytes less than `PURGE_DAYS` ago: the days they wait there (storage.md §4)."""
        at = record.get("replaced_at")
        return isinstance(at, str) and self.clock() - calendar.timegm(
            time.strptime(at, _ISO)) < PURGE_DAYS * 86400

    def _bounded(self, token: Token, size: int, most: int | None) -> None:
        """Under the caller's lock: raises `TooManyBytes` where `size` more would pass `most`."""
        if most is not None and token.principal == "client" and (  # a person's: upload_max alone
                self.kept_bytes(token) + size > most):
            raise TooManyBytes

    # -- 1 · open -------------------------------------------------------------------------------
    def open(self, token: Token, *, scope: Node, name: str, mime: str, size: int,
             sha256: str, kept_max: int | None = None, replace: str | None = None,
             own: bool = False) -> UploadRecord:
        """A new upload of the caller's. Appends nothing: no bytes have moved. A `client`
        caller's is refused past its 4, then past `kept_max` (`kept_bytes`). Then its name is
        held against the files its caller is shown there (`held`), so that no bytes travel for
        a taken name: `FileNameTaken`, unless `replace` names the file a save would replace.
        Raises `StoreError` where its place is gone, or its caller, its grant read again, does
        not cover it under the lock, and records nothing."""
        now = self.clock()
        record: UploadRecord = {
            "id": ulid(),
            "principal": token.id,
            "actor": token.owner,
            "scope": scope.id,
            "name": name,
            "mime": mime,
            "size": size,
            "sha256": sha256,
            "opened_at": self._iso(now),
            "expires_at": self._iso(now + UPLOAD_TTL_SECONDS),
            "staged": False,
            "item": None,
            "promoted": False,
            "discarded": False,
            "client": token.principal == "client",
        }
        with self.backend.atomic():
            # The place as it stands under this lock, never as the caller found it before it
            # (rest.md §4.4 item 1, §4.8): gone, or out of its caller's reach, it records nothing.
            current = self.backend.get_node(scope.id)
            covers_now = self.store.covers_now or self.store.covers
            if current is None or covers_now is None or not covers_now(token, current):
                raise StoreError("scope not found")
            # Counted and written under one lock: two concurrent opens never both take slot 16,
            # whichever of that person's principals make them, nor a `client` caller's 4th. A
            # `client` caller's open takes no slot, so it counts its own uploads alone.
            if record["client"]:
                mine = [r for r in self.backend.list_uploads(principal=token.id)
                        if self.byteless(r)]
                if len(mine) >= AGENT_BYTELESS_MAX:
                    raise TooManyUploads
                self._bounded(token, size, kept_max)
            elif self._person_full(record):
                raise TooManyUploads
            self.held(token, current, name, replace, own)
            self.backend.put_upload(record)
        return record

    def live(self, token: Token, upload_id: str) -> UploadRecord | None:
        """The caller's own upload, unexpired and not discarded; None for every other case."""
        record = self.backend.get_upload(upload_id)
        if (record is None or not self.opened(token, record) or record["discarded"]
                or self.expired(record)):
            return None
        return record

    def _found(self, upload_id: str) -> UploadRecord | None:
        """The upload, unless it is gone or discarded: an address's transfer, after its check 5,
        checks no more than this (item 2a), its upload's own hour included."""
        record = self.backend.get_upload(upload_id)
        return None if record is None or record["discarded"] else record

    # -- 2 · bytes ------------------------------------------------------------------------------
    @staticmethod
    def _mark(record: UploadRecord | None, now: float, *, admitted: bool = False) -> str | None:
        """The transfer whose mark on `record` has not lapsed (with `admitted`, holds a read): at
        its `until`, or at its `lease` where one is written, whichever comes first."""
        mark = (record or {}).get("receiving") or {}
        if (mark.get("until", 0) > now and mark.get("lease", math.inf) > now
                and (mark.get("admitted") or not admitted)):
            return mark["by"]
        return None

    def _census(self, record: UploadRecord, now: float) -> tuple[int, int, int, int]:
        """What `record`'s person holds (`holds`, for a `client` opener's byteless upload alone,
        over every upload record) and reads, by its opener, in all, and by their agents, over the
        records the backend finds marked."""
        mine = person_of(record["principal"], record["actor"])
        held = opener = person = agents = 0
        if record.get("client") and not record["staged"]:
            held = sum(person_of(r["principal"], r["actor"]) == mine and self.holds(r)
                       for r in self.backend.list_uploads())
        for r in self.backend.list_uploads(receiving=True):
            if (person_of(r["principal"], r["actor"]) == mine
                    and self._mark(r, now, admitted=True) is not None):
                person += 1
                opener += (r["principal"], r["actor"]) == (record["principal"], record["actor"])
                agents += bool(r.get("client"))
        return held, opener, person, agents

    def mark(self, token: Token, upload_id: str, size: int, sha256: str, until: float
             ) -> Admission | None:
        """§4.4 item 2a's check 5, in one step: `token`'s live upload of this `size` and `sha256`,
        its bytes not arrived and no transfer to it running by either route, marked as receiving
        until `until`, its address's cut-off; None, appending nothing, for any other. The mark is
        no read until `admit` takes one."""
        with self.backend.atomic():
            self._cleared()
            record, now = self.live(token, upload_id), self.clock()
            if (record is None or (record["size"], record["sha256"]) != (size, sha256)
                    or record["staged"] or self._mark(record, now) is not None):
                return None
            taken = Admission(record, ulid(int(now * 1000)), until)
            self.backend.put_upload({**record, "receiving": self._leasing(
                upload_id, {"by": taken.name, "until": until, "admitted": False}, now)})
        return taken

    def admit(self, token: Token, upload_id: str, marked: Admission | None = None
              ) -> Admission | str | None:
        """§4.4 item 2, in one step before the body is read: the caller's live upload is refused
        (`receiving`, `too_many_uploads`, `too_many_transfers`, each with `upload.put`), or marked
        as receiving for `TRANSFER_CUTOFF_SECONDS`; None, appending nothing, if it is not one.
        With `marked`, an address's transfer past its check 6: its mark, still its own on an upload
        not discarded, takes its read, or is cleared with the refusal; None if it is not there."""
        with self.backend.atomic():
            self._cleared()
            record = self.live(token, upload_id) if marked is None else self._found(upload_id)
            now, reason = self.clock(), None
            if record is not None and marked is not None and self._mark(record, now) != marked.name:
                record = None
            if record is None:
                if marked is not None:
                    self._unmark(upload_id, marked.name)
                return None
            if marked is None and self._mark(record, now) is not None:
                reason = "receiving"
            else:
                held, opener, person, agents = self._census(record, now)
                if record.get("client") and not record["staged"] and held >= MAX_HELD:
                    reason = "too_many_uploads"
                elif (opener >= OPENER_READS or person >= PERSON_READS
                      or (record.get("client") and agents >= AGENT_READS)):
                    reason = "too_many_transfers"
            if reason is not None:
                if marked is not None:
                    self._unmark(upload_id, marked.name)
                self._put_entry(token, record, {"outcome": "refused", "reason": reason})
                return reason
            # Made from the clock its upload's hour is kept by (`sweep`), after it was found live.
            taken = marked or Admission(
                record, ulid(int(now * 1000)), now + TRANSFER_CUTOFF_SECONDS)
            self.backend.put_upload({**record, "receiving": self._leasing(
                upload_id, {"by": taken.name, "until": taken.until, "admitted": True}, now)})
        return taken

    def _leasing(self, upload_id: str, mark: dict[str, Any], now: float) -> dict[str, Any]:
        """Under the caller's lock: `mark` with its lease, where this process writes one, and its
        name remembered for `renew` once the block commits."""
        if self.lease_seconds is None:
            return mark
        name, until = mark["by"], mark["until"]
        lease = min(now + self.lease_seconds, until)
        entry = (upload_id, lease, until)
        self.backend.after_commit(lambda: self._leased.__setitem__(name, entry))
        return {**mark, "lease": lease}

    def renew(self) -> None:
        """In one locked block, the lease of every mark this process set and has not cleared moved
        `lease_seconds` ahead of now, never past its `until`. A mark found cleared or another's is
        forgotten; one already lapsed, or of a transfer ended here whose clear waits, is left as it
        is, so `leased` stops its read and the lease lapses."""
        if not self._leased:
            return
        moved: dict[str, tuple[str, float, float]] = {}
        gone: list[str] = []
        ended = {name for _, name in self._ended}
        with self.backend.atomic():
            now = self.clock()
            for name, (upload_id, _, _) in list(self._leased.items()):
                if name in ended:
                    continue
                record = self.backend.get_upload(upload_id)
                mark = (record or {}).get("receiving") or {}
                if mark.get("by") != name:
                    gone.append(name)
                elif self._mark(record, now) == name:
                    assert record is not None and self.lease_seconds is not None
                    lease = min(now + self.lease_seconds, mark["until"])
                    self.backend.put_upload({**record, "receiving": {**mark, "lease": lease}})
                    moved[name] = (upload_id, lease, mark["until"])
            self.backend.after_commit(lambda: self._renewed(moved, gone))

    def _renewed(self, moved: dict[str, tuple[str, float, float]], gone: list[str]) -> None:
        """Once `renew`'s block commits: the leases it wrote kept, the names found gone dropped."""
        for name in gone:
            self._leased.pop(name, None)
        for name, entry in moved.items():
            if name in self._leased:  # not cleared meanwhile
                self._leased[name] = entry

    def leased(self, name: str) -> bool:
        """Whether transfer `name` may still be read: False once the lease this process last wrote
        for it is within `LEASE_MARGIN_SECONDS` of now. A name with no lease here, or whose lease
        reached its `until`, is ended by its cut-off alone."""
        entry = self._leased.get(name)
        if entry is None or entry[1] >= entry[2]:
            return True
        return entry[1] - self.clock() > LEASE_MARGIN_SECONDS

    def _unmark(self, upload_id: str, name: str) -> UploadRecord | None:
        """Under the caller's lock: the record with `name`'s mark cleared, if it is there."""
        self.dropped.pop(name, None)
        self._leased.pop(name, None)
        record = self.backend.get_upload(upload_id)
        if record is not None and (record.get("receiving") or {}).get("by") == name:
            record = record.copy()
            del record["receiving"]
            self.backend.put_upload(record)
        return record

    def _cleared(self) -> None:
        """Under the caller's lock: marks of transfers ended here cleared, forgotten on commit."""
        ended = set(self._ended)
        for upload_id, name in ended:
            self._unmark(upload_id, name)
        self.backend.after_commit(lambda: self._ended.difference_update(ended))

    def unmark(self, upload_id: str | None = None, name: str = "") -> None:
        """A transfer ended short of its locked step frees its read, appending nothing. A clear
        that fails is made in this process's next locked step, or its next bare `unmark()`. Each
        call also forgets the names in `dropped` whose marks have lapsed, wherever they were read:
        no transfer runs under a lapsed mark."""
        now = self.clock()
        for lapsed in [n for n, until in self.dropped.items() if until <= now]:
            del self.dropped[lapsed]
        if upload_id is not None:
            self._ended.add((upload_id, name))
        if not self._ended:
            return
        try:
            with self.backend.atomic():
                self._cleared()
        except Exception as e:
            log.warning("a transfer's mark was not cleared (%s); it lapses", type(e).__name__)

    def cut(self, token: Token, upload_id: str, name: str, *, address: bool = False) -> bool:
        """§4.4 item 2's cut-off: the read freed and `upload.put` (`refused`, `stalled`) appended;
        False, appending nothing, where the id is no longer the caller's live upload (with
        `address`, gone or discarded)."""
        with self.backend.atomic():
            self._cleared()
            self._unmark(upload_id, name)
            record = self._found(upload_id) if address else self.live(token, upload_id)
            if record is not None:
                self._put_entry(token, record, {"outcome": "refused", "reason": "stalled"})
        return record is not None

    def _put_entry(self, token: Token, record: UploadRecord, details: dict[str, Any]) -> None:
        self.ledger.append("upload.put", actor=token.owner, principal=token.principal,
                           subject=record["id"], scope=record["scope"], size=record["size"],
                           sha256=record["sha256"], **details)

    def put(self, token: Token, upload_id: str, data: bytes | None) -> str | None:
        """Stage the bytes of a live upload of the caller's; `data` is None when what arrived was
        not `size` bytes. Returns `staged` or the refusal's reason (`admit`'s, `already`,
        `too_many_uploads`, `length`, `hash`), each recorded by `upload.put`; None, and nothing
        appended, if the id is not the caller's live upload."""
        taken = self.admit(token, upload_id)
        if not isinstance(taken, Admission):
            return taken
        staged = None if data is None else self.stage(data, taken.record, taken.name)
        return self.commit_bytes(token, upload_id, staged, taken.name)

    def stage(self, data: bytes | bytearray, record: UploadRecord, name: str | None = None
              ) -> Staged:
        """`put`'s half before the write lock, on any thread, reading no state: `data` hashed, and
        where `record` awaits bytes of that size and sha256, written under a name of this transfer's
        own (`stage_as`; rest.md §4.4 item 2a). A failure part-way deletes what it wrote."""
        digest = BlobStore.digest(data)
        if record["staged"] or len(data) != record["size"] or digest != record["sha256"]:
            return Staged(None, digest, len(data))
        staged = Staged(name or ulid(int(self.clock() * 1000)), digest, len(data))
        try:
            self.blobs.stage_as(staged.name, data)
        except BaseException:
            self.abandon(staged)
            raise
        return staged

    def receiving(self, record: UploadRecord, name: str) -> Receiving:
        """`stage`'s way for a body that arrives a piece at a time (`Receiving`), under transfer
        `name`'s own name. Opens nothing until a piece is written."""
        return Receiving(self.blobs, record, name)

    def commit_bytes(self, token: Token, upload_id: str, staged: Staged | None,
                     name: str | None = None, address: bool = False) -> str | None:
        """`put`'s half under the write lock, answering as `put` does, which moves the copy to its
        address (`BlobStore.settle`) last. Short of the move, any end deletes that copy alone;
        after it, a failed COMMIT leaves the address's bytes to the sweep. Transfer `name`'s mark
        is cleared at any end, and found lapsed or another's, it is `stalled`. With `address`
        (item 2a), the upload need only be there and not discarded, and a mark not this
        transfer's at all is None, as a lapsed one of its own is `stalled`."""
        with self._abandoning(staged), self._unmarking(upload_id, name), self.backend.atomic():
            self._cleared()
            found = self.backend.get_upload(upload_id)
            running = name is None or self._mark(found, self.clock()) == name
            ours = ((found or {}).get("receiving") or {}).get("by") == name
            if name is not None:
                self._unmark(upload_id, name)
            record = self._found(upload_id) if address else self.live(token, upload_id)
            if record is None or (address and not ours):
                return None
            reason = None
            if not running:
                reason = "stalled"
            elif record["staged"]:
                reason = "already"
            elif (address or record.get("client")) and not self.holds(record) and (
                    self._person_full(record)):
                # §4.4 item 1: its person's 16, counted again here where it held no slot before
                # its bytes: a `client` opener's, or (item 2a) one whose hour passed byteless.
                reason = "too_many_uploads"
            elif staged is None or staged.size != record["size"]:
                reason = "length"
            elif staged.sha256 != record["sha256"] or staged.name is None:
                reason = "hash"
            elif not self.backend.spend_upload(upload_id, "bytes"):
                reason = "already"
            self._put_entry(token, record, {"outcome": "staged"} if reason is None else {
                "outcome": "refused", "reason": reason})
            if reason is None:
                self.backend.put_upload({**record, "staged": True})
                assert staged is not None and staged.name is not None
                self.blobs.settle(staged.name, staged.sha256)  # last: a failure rolls back
        return reason or "staged"

    @contextlib.contextmanager
    def _unmarking(self, upload_id: str, name: str | None) -> Iterator[None]:
        """If the block inside fails, its writes are rolled back: `name`'s mark is cleared apart."""
        try:
            yield
        except BaseException:
            if name is not None:
                self.unmark(upload_id, name)
            raise

    @contextlib.contextmanager
    def _abandoning(self, staged: Staged | None) -> Iterator[None]:
        """Once the block inside has ended, however: the transfer's copy, moved or not, is gone."""
        try:
            yield
        finally:
            self.abandon(staged)

    def abandon(self, staged: Staged | None) -> None:
        """Delete the copy a transfer staged under its own name, and nothing else: never bytes at
        an address, which another upload may hold. One that fails is the open-time sweep's."""
        if staged is None or staged.name is None:
            return
        try:
            self.blobs._drop(staged.name)
        except Exception as e:
            log.warning("a transfer's own copy was not deleted (%s); the next open's sweep does",
                        type(e).__name__)

    # -- 3 · item -------------------------------------------------------------------------------
    def item(self, token: Token, upload_id: str, *, scope: Node | None, key: str | None,
             tags: list[str], replace: str | None = None, name: str | None = None,
             own: bool = False) -> ContextItem | None:
        """Write the artifact item from a staged upload of the caller's, once. None when the id is
        not the caller's live, staged, unwritten upload, or `scope` is not the upload's. A token
        that may not write there raises `StoreError`, and a name that is taken there
        `FileNameTaken` (`Store.add`), and nothing is spent: the upload stays staged. With
        `replace`, the file it names goes in this block, where it has the name and is its
        caller's to replace. With `name`, the item is written under it and the record keeps it,
        beside the name the upload was opened with (`opened_as`)."""
        with self.backend.atomic():
            record = self.live(token, upload_id)
            if (record is None or not record["staged"] or record["item"] is not None
                    or (scope is not None and scope.id != record["scope"])):
                return None
            node = self.backend.get_node(record["scope"])
            if node is None or not self.backend.spend_upload(upload_id, "item"):
                return None
            if name is not None and name != record["name"]:
                record = {**record, "name": name, "opened_as": record["name"]}
            # After every check this step makes, and before the write promotes a byte: a refusal
            # leaves none, and its raise undoes the spend with the block.
            self.held(token, node, record["name"], replace, own)
            keep = self.keeps(token)
            written = self.store.add(upload=record, promote=keep, kind="artifact", scope=node,
                                     key=key, tags=tags, replace=replace, own=own, token=token,
                                     actor=token.owner, principal=token.principal)
            self.backend.put_upload({**record, "item": written.id, "promoted": keep})
        return written

    def written(self, token: Token, upload_id: str, *,
                scope: Node | None) -> tuple[UploadRecord, Node] | None:
        """The caller's own live upload whose item was written, and the place it was opened for,
        under the checks `item` took: `remember`, `scope` where given being that place, and the
        token covering it. None for every other case, a place that is gone included. Reads the
        record alone, never the item, so nothing done to the file since changes the answer."""
        record = self.live(token, upload_id)
        if (record is None or record["item"] is None or not token.has("remember")
                or (scope is not None and scope.id != record["scope"])):
            return None
        node = self.backend.get_node(record["scope"])
        covers = self.store.covers
        if node is None or covers is None or not covers(token, node):
            return None
        return record, node

    # -- open, bytes and item as one step (rest.md §4.7's `egzos_add_file`) ------------------------
    def add_file(self, token: Token, *, scope: Node, name: str, mime: str, data: bytes,
                 key: str | None, tags: list[str], kept_max: int | None = None,
                 replace: str | None = None, own: bool = False) -> ContextItem:
        """Open, stage and write the item for bytes that arrived whole, in one block, kept in it
        where `keeps` holds: the open's caps and, the bytes being here, a `client`'s person's 16. A
        failure leaves no upload, item or entry; what it staged or promoted goes after the block
        (`release`, `_unpromoted`). Raises `TooManyUploads`, `TooManyBytes`, `StoreError`, or
        `FileNameTaken` for a name that is taken, before anything is staged; with `replace`, as
        `item` replaces."""
        keep = self.keeps(token)
        sha = BlobStore.digest(data)
        now = self.clock()
        record: UploadRecord = {
            "id": ulid(), "principal": token.id, "actor": token.owner, "scope": scope.id,
            "name": name, "mime": mime, "size": len(data), "sha256": sha,
            "opened_at": self._iso(now), "expires_at": self._iso(now + UPLOAD_TTL_SECONDS),
            "staged": True, "item": None, "promoted": False, "discarded": False,
            "client": token.principal == "client",
        }
        staged = copied = False
        try:
            with self.backend.atomic():
                node = self.backend.get_node(scope.id)
                if node is None:
                    raise StoreError("scope not found")
                if record["client"] and len([r for r in self.backend.list_uploads(
                        principal=token.id) if self.byteless(r)]) >= AGENT_BYTELESS_MAX:
                    raise TooManyUploads  # as the route's open counts it
                self._bounded(token, len(data), kept_max)
                if self._person_full(record):
                    raise TooManyUploads  # the bytes are here, so the 16 count at once
                self.held(token, node, name, replace, own)  # before a byte is staged
                self.backend.put_upload(record)
                self.backend.spend_upload(record["id"], "bytes")
                self.backend.spend_upload(record["id"], "item")
                self._put_entry(token, record, {"outcome": "staged"})
                staged = True
                self.blobs.stage(data)
                copied = keep and not self.blobs.exists(sha)  # a copy there before stays
                written = self.store.add(upload=record, promote=keep, kind="artifact",
                                         scope=node, key=key, tags=tags, replace=replace,
                                         own=own, token=token, actor=token.owner,
                                         principal=token.principal)
                self.backend.put_upload({**record, "item": written.id, "promoted": keep})
        except BaseException:
            if staged:
                self.release(sha)
            if copied:
                self._unpromoted(sha)
            raise
        return written

    def _unpromoted(self, sha: str) -> None:
        """rest.md §4.7: a copy a failed `add_file` left in the promoted store, never served, goes
        in a short block of its own unless an item holds the address by now (storage.md §4): one
        naming it, live, or tombstoned but not an agent's file no person promoted. Where the place
        for deleted bytes is there, that is `deletable`'s one reading from its indexes, any doubt
        keeping the copy; elsewhere, as before the place, a read of every item."""
        try:
            with self.backend.atomic():
                if self.backend.deleted_ready():
                    gone = deletable(self.backend, sha)
                else:
                    every = self.backend.query([n.id for n in self.backend.list_nodes()],
                                               include_tombstoned=True)
                    gone = not any(i.content.get("sha256") == sha and (
                        not i.lifecycle.get("tombstoned") or self.promoted(i)
                        or i.provenance.get("principal") != "client") for i in every)
                if gone:
                    self.blobs._unpromote(sha)
        except Exception as e:
            log.warning("a copy a failed write left was not deleted (%s)", type(e).__name__)

    # -- the orphan's discard -------------------------------------------------------------------
    def discard(self, token: Token, upload_id: str, *, admin: bool) -> bool:
        """Discard an upload no item was written from — the caller's own, an orphan an agent or a
        terminal serving the caller opened (`answers_to`), or as an admin anyone's — with its staged
        bytes, unless another upload or staged item still holds them (`_shared`). A transfer reading
        its bytes here is named in `dropped`, so it ends its read. False is §3's refusal."""
        with self.backend.atomic():
            record = self.backend.get_upload(upload_id)
            if (record is None or record["discarded"] or record["item"] is not None
                    or not (admin or self.answers_to(token, record))):
                return False
            delete = record["staged"] and not self._shared(record["sha256"], upload=record["id"])
            self.backend.put_upload({**record, "discarded": True})
            reading = self._mark(record, self.clock(), admitted=True)
            if reading is not None:  # its mark stays, holding the read, until the transfer ends
                until = record["receiving"]["until"]
                self.backend.after_commit(lambda: self.dropped.update({reading: until}))
            self.ledger.append("upload.discard", actor=token.owner, principal=token.principal,
                               subject=upload_id, scope=record["scope"], size=record["size"],
                               sha256=record["sha256"], opener=record["actor"],
                               bytes_deleted=delete)
            if delete:  # the delete waits for this block's COMMIT, then re-checks (`release`)
                self.blobs.discard(record["sha256"])
        return True

    def _shared(self, sha: str, *, upload: str | None = None, item: str | None = None,
                read: Read | None = None) -> bool:
        """Whether anything but `upload` and `item` still needs the staged bytes at `sha`: an
        upload staged and not yet written, or an item whose bytes are staged there (`_staged_at`).
        Staging is content-addressed, so all of them share one staged copy. With `read`, what the
        block has read already is not read again."""
        records = self.backend.list_uploads() if read is None else read.uploads
        return any(r["id"] != upload and r["sha256"] == sha and r["staged"] and not r["discarded"]
                   and r["item"] is None for r in records
                   ) or (held := self._staged_at(sha, read)) is None or bool(held - {item})

    # -- the staged deletes that wait for a COMMIT (storage.md §3.6, §4) ---------------------------
    def release(self, sha: str) -> None:
        """A staged delete a committed act queued, in a short block of its own: the bytes at `sha`
        go only if no live upload or staged item holds them now (`_shared`), so a stage of the
        same bytes committed since keeps them. One that fails leaves them to the next open's sweep,
        and never reaches the caller whose act has committed."""
        try:
            with self.backend.atomic():
                if not self._shared(sha):
                    self.blobs._unstage(sha)
        except Exception as e:
            log.warning("a staged delete did not run (%s); the next open's sweep deletes it",
                        type(e).__name__)

    def sweep(self) -> int:
        """The open-time sweep (§3.6, §4): under the lock, every address the store's own listing
        has in staging that no live upload or staged item holds is deleted, and how many is
        returned. The lock is taken only where the store lists a staged address or a transfer's
        own copy, or an unfinished upload looks stale: an open that finds none waits for no
        writer. Nothing is ended on marks read with no lock: they are read again under it, which
        waits for a renewal still being written. The uploads and what names the staged addresses
        are read once for all of them. The rule is broader than its reason, a
        crash between a COMMIT and its delete: it also takes bytes staged by an act whose block
        rolled back, which nothing recorded either, so deleting them completes that rollback. No
        purge, since nothing is timed, and nothing is appended: each such delete finishes an act
        the chain already holds, or one it never did.
        A transfer's own copy goes too, and is counted (rest.md §4.4 item 2a), once its mark's time
        and `SWEEP_GRACE_SECONDS` have passed; one no mark names at all, only once an upload's hour
        has passed since its name was made. An unfinished upload of such a copy, which a writer that
        never closed leaves on an object store, is ended by the same rule, its name's, and counted
        (`_own_uploads`); a store with none lists none. Those calls are the store's own and are made
        past the block, on what was read under the lock, which still holds: a name is never made
        twice, and a mark whose time has passed is never renewed. The listing is bounded in what
        it reads and keeps (`_multipart`); one open ends at most `SWEEP_ENDS_MOST` of them, and
        the listing and the ends share one time, `SWEEP_ENDS_SECONDS` from before the listing,
        past which no request of theirs starts; the rest wait for the next."""
        gone: list[str] = []
        own: list[str] = []
        locked = False  # whether the marks were read under the lock
        # The store's two listings first, with no lock: where both are empty nothing is deleted
        # under it, so an open does not wait for a writer. Where either has a name, the block is
        # as it was, on its own listings.
        if self.blobs._staged_names() or self.blobs._own_names():
            with self.backend.atomic():
                staged = self.blobs._staged_names()
                read = self._read(staged)  # the uploads and what names each address, once for all
                gone = [sha for sha in staged if not self._shared(sha, read=read)]
                for sha in gone:
                    self.blobs._unstage(sha)
                live, named, before = self._marks()
                own = [name for name in self.blobs._own_names() if name not in live
                       and (name in named or ulid_ms(name) <= before)]
                for name in own:
                    self.blobs._drop(name)
            locked = True
        else:
            live, named, before = self._marks()  # a first look, with no lock
        until = time.monotonic() + SWEEP_ENDS_SECONDS
        listed = [(name, upload_id) for name, upload_id in self.blobs._own_uploads(until)
                  if _is_own(name)]
        stale = [(name, upload_id) for name, upload_id in listed
                 if name not in live and (name in named or ulid_ms(name) <= before)]
        if stale and not locked:
            # Nothing is ended on marks read with no lock: a renewal that began in time may not
            # have committed yet. The lock waits for it, and the marks are read again under it.
            try:
                with self.backend.atomic():
                    live, named, before = self._marks()
            except StorageBusy:  # a writer holds it past its bound: nothing is ended this open
                listed = []
            stale = [(name, upload_id) for name, upload_id in listed
                     if name not in live and (name in named or ulid_ms(name) <= before)]
        ended = 0
        for name, upload_id in stale[:SWEEP_ENDS_MOST]:
            if time.monotonic() > until:
                break
            ended += self.blobs._end_upload(name, upload_id, until)
        return len(gone) + len(own) + ended

    def _marks(self) -> tuple[set[str], set[str], float]:
        """The sweep's reading of the transfers' marks: the names whose mark's time, with
        `SWEEP_GRACE_SECONDS`, has not passed; every name a mark holds; and the time, in a name's
        own milliseconds, an upload's hour before now."""
        now, marks = self.clock(), [r["receiving"] for r in self.backend.list_uploads(
            receiving=True) if r.get("receiving")]
        live = {m["by"] for m in marks if m["until"] + SWEEP_GRACE_SECONDS > now}
        return live, {m["by"] for m in marks}, (now - UPLOAD_TTL_SECONDS) * 1000

    def _read(self, shas: Iterable[str]) -> Read | None:
        """Every upload record, and every item naming one of `shas` by address, read once for a
        block that asks about many (`Read`, its `upload_of` left to the caller). None where what
        names them could not be read at once: each address then reads its own."""
        shas = set(shas)
        read = Read(self.backend.list_uploads(), {s: {} for s in shas}, {})
        try:
            for named in self.backend.items_naming_any(shas) if shas else []:
                if named.content.get("sha256") in read.naming:
                    read.naming[named.content["sha256"]][named.id] = named
        except Exception:  # noqa: BLE001 - not read at once: each address reads its own
            return None
        return read

    def _staged_at(self, sha: str, read: Read | None = None) -> set[str] | None:
        """The live items whose bytes are staged at `sha`: an artifact written from an upload that
        was never promoted, and every copy of one (a copy names its source's address,
        `trust._do_copy`), until it, or an item it was copied through, is promoted: a move that
        lowers a promoted item's status never puts its bytes back in staging. `None` where what
        names the address could not be read, or a chain of sources comes back on itself: nothing
        is decided on a guess, and a caller keeps the bytes. Each item's chain is walked once,
        however long. With `read`, what the block has read already is not read again."""
        records = {r["item"]: r for r in (self.backend.list_uploads() if read is None
                                          else read.uploads) if r["item"] is not None}
        try:  # every item naming the address, tombstoned ones and those in a removed place included
            try:
                every = {i.id: i for i in (self.backend.items_naming(sha) if read is None
                                           else read.naming[sha].values()) if i.kind == "artifact"}
            except NotIndexed:  # a store with no index holds no removed place's items: every item
                every = {i.id: i for i in self.backend.query(
                    [n.id for n in self.backend.list_nodes()], kinds=["artifact"],
                    include_tombstoned=True)}
        except Exception:  # noqa: BLE001 - not read, by the index or without it
            return None

        ends: dict[str, bool] = {}  # an item's id: whether its walk ended at staged bytes
        looped = False

        def staged(item: ContextItem | None) -> bool:
            # Back along `derived_from` to the item an upload wrote or a person promoted. Every
            # item on a walk remembers how it ended, so each is walked once however long the
            # chain, as `kept_bytes` walks.
            nonlocal looped
            path: dict[str, None] = {}
            found = False  # promoted on the way, or written from a file: promoted bytes
            while item is not None:
                if item.id in path:  # a chain that comes back on itself names no end
                    looped = True
                    break
                if item.id in ends:
                    found = ends[item.id]
                    break
                path[item.id] = None
                if self.promoted(item):
                    break
                if item.id in records:
                    found = not records[item.id]["promoted"]
                    break
                item = every.get(item.provenance.get("derived_from") or "")
            ends.update(dict.fromkeys(path, found))
            return found

        held = {i.id for i in every.values() if i.content.get("sha256") == sha
                and not i.lifecycle.get("tombstoned") and staged(i)}
        return None if looped else held  # such a chain is not read: nothing is decided on it

    # -- a person's tombstone (rest.md §4) -------------------------------------------------------
    @staticmethod
    def promoted(item: ContextItem) -> bool:
        """Whether a person promoted `item`: verified now, or approved once whatever its status is
        now, since a move can lower the status but never the approval. Its tombstone takes the
        confirm at the door, and the terminal never tombstones it (rest.md §4)."""
        return item.status == "verified" or bool(item.provenance.get("approved_by"))

    def keeps(self, token: Token) -> bool:
        """rest.md §4.4 item 3: whether `token`'s write promotes its file with its item: a
        person's always, a `client` principal's (an agent's, a client container `Token`'s) only
        where the place for deleted bytes is there, so a person's removal can send them there."""
        return token.principal == "interactive" or (token.principal == "client" and self._place())

    def _place(self) -> bool:
        if not self.place:
            self.place = self.backend.deleted_ready()
        return self.place

    # -- two files of one name (rest.md §4.4) ----------------------------------------------------
    def held(self, token: Token, node: Node, name: str, replace: str | None = None,
             own: bool = False, *, but: str | None = None, offer: bool = True,
             never: str | None = None, writer: bool = True) -> ContextItem | None:
        """Under the caller's lock: what a save by `token` of a file named `name` meets in
        `node`. None where no file its caller is shown there has the name (`Store.named`),
        whatever `replace` says. The one file that has it, where `replace` is its id and it is
        its caller's to replace (`replaces`). Else `FileNameTaken`, carrying that file's id where
        a save naming it would replace it: never where two or more have the name. A caller that
        may not write there, its grant read again, meets nothing: the write's refusal answers.
        For a move or a copy (rest.md §4.4, v0.7 §AV): `writer` False holds a caller without
        `remember` too; `but`, the item moved, is not counted; with `offer` False, and where the
        one file is `never` (a copy's own source), nothing is offered and `replace` counts not."""
        covers = self.store.covers_now or self.store.covers
        if ((writer and not token.has("remember"))
                or covers is None or not covers(token, node)):
            return None
        named = self.store.named(token, node, name, but)
        if not named:
            return None
        one = named[0] if (offer and len(named) == 1 and named[0].id != never
                           and self.replaces(token, named[0], node, own)) else None
        if one is None or replace != one.id:
            raise FileNameTaken(None if one is None else one.id)
        return one

    def replaces(self, token: Token, item: ContextItem, node: Node, own: bool = False) -> bool:
        """Whether a save by `token` may replace `item`, a file it is shown in `node`, which no
        person has promoted. A person: a file they could tombstone at once (`tombstonable`).
        A `client` principal, and with `own` any caller (a tool's save): only where
        `agents_replace` is on, and then only a file its own upload wrote (`opened`),
        unverified. A record that cannot be read is no one's."""
        if self.promoted(item):
            return False
        if token.principal == "interactive" and not own:
            return self.tombstonable(token, item, node)
        if not self.agents_replace:
            return False
        try:
            record = self.backend.upload_of(item.id)
        except NotIndexed:
            return False
        return (item.status == "unverified" and record is not None
                and self.opened(token, record))

    def replaced(self, token: Token, old: ContextItem, new: ContextItem) -> None:
        """Under the caller's lock, in the block that wrote `new`: `old`, the file that had its
        name, goes as a tombstone removes one (`_tombstone`), its entry naming `new`. Where a
        `client` principal's save sent its bytes to the place for deleted bytes, its upload's
        record is marked with the time, so that they go on counting toward its bound while they
        wait there (`kept_bytes`); bytes `new` or another item holds wait nowhere."""
        if self._tombstone(token, old, replaced_by=new.id) and token.principal == "client":
            record = self.backend.upload_of(old.id)
            if record is not None:
                self.backend.put_upload({**record, "replaced_at": self._iso(self.clock())})

    def tombstonable(self, token: Token, item: ContextItem | None,
                     node: Node | None = None, covered: bool | None = None) -> bool:
        """Whether `token` may tombstone `item`: a person, never an agent, holding `organize`
        where the item sits, and an item live and not quarantined. Anything else is §3's refusal.
        `node`, the item's place as read in the same block, is not read again, nor its coverage
        where `covered` gives it (`TrustEngine.covered`, read in that block)."""
        if (item is None or item.status == "quarantined" or token.principal != "interactive"
                or not token.has("organize")):
            return False
        if node is None or node.id != item.scope:
            node = self.backend.get_node(item.scope)
        if node is None or self.store.covers is None:
            return False
        return self.store.covers(token, node) if covered is None else covered

    def tombstone(self, token: Token, item_id: str, *,
                  unpromoted_only: bool = False) -> ContextItem | None:
        """Tombstone the item as it stands under the lock, with its `item.tombstone`, in one step;
        None, and nothing written, where `token` may not. An artifact whose bytes are still staged
        releases them, deleted unless another upload or staged item holds them (`_shared`), and
        `staged_deleted` records only bytes there were to delete: another item's promotion may
        have moved them already. The delete waits for the COMMIT, and a stage of the same bytes
        committed before it keeps them (`release`). Promoted bytes are never deleted ([0.3 · 44]),
        but for an agent's kept file no person promoted, whose bytes go to the place for deleted
        bytes in this step (`move`), the item's entry the same either way; a copy there that fails
        raises `StorageBusy`, and nothing is written. Its promoted copy goes after the COMMIT
        (`settle`), which never fails the caller. Its upload then frees its slot (`holds`).
        The confirm a promoted item needs is the caller's; with `unpromoted_only`, a promoted item
        raises `Promoted` under the lock and nothing is written.
        """
        with self.backend.atomic():
            item = self.backend.get(item_id)  # a tombstoned item reads as absent
            if item is None or not self.tombstonable(token, item):
                return None
            if unpromoted_only and self.promoted(item):
                raise Promoted
            self._tombstone(token, item)
        return item

    def tombstone_all(self, token: Token, items: list[ContextItem],
                      nodes: dict[str, Node]) -> bool:
        """Tombstone each of `items`, as read in the caller's block with their places `nodes`, as
        `tombstone` tombstones one (`_tombstone`), in that block: every upload record and what
        names each address is read once for all of them. An agent's kept file is recorded for the
        place for deleted bytes with no storage request, its copy left to the pass (`move` without
        `copy`). False, at the first item `token` may not tombstone, and the caller's block rolls
        back what was written."""
        with self.backend.atomic():
            shas = {i.content["sha256"] for i in items
                    if i.kind == "artifact" and isinstance(i.content.get("sha256"), str)}
            read = self._read(shas)  # None where not read at once: each item reads its own
            if read is not None:
                records = {r["item"]: r for r in read.uploads if r["item"] is not None}
                read.upload_of.update({i: records.get(i) for held in read.naming.values()
                                       for i in held})
            writes: list[ContextItem] | None = None if read is None else []
            records: list[Any] = []
            many = self.store.covered
            covered = many(token, nodes.values()) if many is not None and items else None
            for item in items:
                known = covered is not None and item.scope in nodes
                if not self.tombstonable(token, item, nodes.get(item.scope),
                                         item.scope in covered if known else None):
                    return False
                self._tombstone(token, item, read, writes, later=records)
            if writes:
                self.backend.put_items(writes)
            if records:
                self.backend.put_deleted_all(records)
        return True

    def _tombstone(self, token: Token, item: ContextItem, read: Read | None = None,
                   writes: list[ContextItem] | None = None, *,
                   later: list[Any] | None = None, replaced_by: str | None = None) -> bool:
        """The one tombstone of `item`, as read under the lock in the caller's block, with its
        entry, its staged bytes' release and an agent's kept file set aside (`tombstone`). With
        `read`, what the block read is used and kept as it writes. With `writes`, the record its
        tombstone writes (`tombstoned`) is added there for the caller to write, in the same block,
        and the block's decisions read it from `read`. With `later`, an agent's kept file is not
        copied: its record is added to `later` for the caller to write, and the pass copies it
        after the COMMIT (`move`). With `replaced_by`, the entry names the item a save wrote in
        its place (rest.md §4.4). True where its bytes went to the place for deleted bytes."""
        sha = item.content.get("sha256") if item.kind == "artifact" else None
        held = self._staged_at(sha, read) if isinstance(sha, str) else set()
        staged = held is not None and item.id in held
        # storage.md §4: an agent's kept file no person promoted, its address held by nothing
        # else, sends its bytes to the place for deleted bytes, where the place is there.
        aside = (not staged and isinstance(sha, str) and _DIGEST.fullmatch(sha) is not None
                 and self._place() and deletable(
                     self.backend, sha, removing=item,
                     naming=None if read is None else read.naming[sha],
                     uploads=None if read is None else read.upload_of))
        if not (staged and not self._shared(sha, item=item.id, read=read)):
            sha = None
        if writes is None:
            self.backend.tombstone(item.id)
        else:
            writes.append(tombstoned(item, now_iso()))
        if read is not None and item.content.get("sha256") in read.naming:
            read.naming[item.content["sha256"]][item.id] = dataclasses.replace(
                item, lifecycle={**item.lifecycle, "tombstoned": True})
        # Before the entry, inside the lock, so the entry claims only bytes there were; their
        # delete waits for the COMMIT, and a failure from here on rolls the tombstone back.
        released = sha is not None and self.blobs.discard(sha)
        details: dict[str, Any] = {"kind": item.kind, "status": item.status}
        if released:
            details["staged_deleted"] = sha
        if replaced_by is not None:
            details["replaced_by"] = replaced_by
        entry = self.ledger.append("item.tombstone", actor=token.owner,
                                   principal=token.principal, subject=item.id,
                                   scope=item.scope, **details)
        at = item.content.get("sha256")
        aside = aside and move(self.backend, self.blobs, self.ledger, item=item, sha=at,
                               tombstone=entry, copy=later is None, records=later)
        if aside and later is None:
            self.backend.after_commit(lambda: settle(self.backend, self.blobs, at))
        return bool(aside)

    # -- what `GET /v1/pending` lists ------------------------------------------------------------
    def orphans(self, token: Token, *, admin: bool) -> list[UploadRecord]:
        """The orphans the caller may see: its own and, for a person's own sign-in, its agents'
        and its terminals' (`answers_to`), or as an admin every principal's."""
        return [r for r in self.backend.list_uploads()
                if self.orphan(r) and (admin or self.answers_to(token, r))]

    def staged_items(self) -> set[str]:
        """The ids of artifact items whose bytes are still staged."""
        return {r["item"] for r in self.backend.list_uploads()
                if r["item"] is not None and self._staged_item(r) is not None}
