# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The place for deleted bytes (storage.md §4, v0.7 §AN): `agent_kept` is the one reading of
condition (a), "kept from an upload an agent's `Token` opened, the upload's record saying so", for
the move and the pass, and the uploads' own `person_of` reads the opener the same way;
`agent_copy` is the one reading of "a copy an agent made", from the copy's own `item.copy` entry
(`copy_entry`); `agent_file` walks a removed item's chain for (a) and (b), `held` answers (c), and
`deletable` is what a decision that would delete bytes asks, every failure of it reading as held;
`move` sets a removed file's bytes aside, with their record and `blob.delete`; `settle`, after
the COMMIT, deletes the promoted copy, asking `held` itself so that a failure leaves its record
not settled, for the pass to ask again; and `run` is the pass at open, which copies what a place's
removal recorded and settles what is not settled, then purges each record due with `blob.purge`
and deletes its copy after the COMMIT."""

from __future__ import annotations

import calendar
import json
import logging
import time
from collections import Counter
from collections.abc import Callable, Iterator, Mapping
from typing import Any, TypeVar

from egzos._types import DeletedRecord, StorageBusy
from egzos.identity import owned_principal, principal_of
from egzos.ledger import attributed
from egzos.model import TS_FORMAT, ContextItem, now_iso

log = logging.getLogger(__name__)
T = TypeVar("T")
#: storage.md §4: bytes stay in the place for deleted bytes this long after their latest removal.
PURGE_DAYS = 30


class Unread(Exception):
    """A lookup of what holds an address failed, by the kind of error named (storage.md §4): the
    address is held, since bytes are never deleted on a record that could not be read."""


def kept_by_agent_id(record: Mapping[str, Any]) -> bool:
    """`promoted` true and `principal` (the opener's `Token.id`) an agent's id in either spelling
    `principal_id` writes, whatever owner is recorded beside it: the wider reading, which the
    schema step's undo refuses on, so that no record which may be an agent's kept file is passed
    over there."""
    return record.get("promoted") is True and (
        principal_of(record.get("principal") or "") or ("",))[0] == "agent"


def agent_kept(record: Mapping[str, Any]) -> bool:
    """Whether an upload record says its item's bytes were kept and an agent opened it:
    `kept_by_agent_id`, and the recorded `actor` that agent's own `agent:<client_id>`, as
    `person_of` reads whom an upload answers to. A person's, a terminal's and a container
    `Token`'s id are not; nor is any record that was not kept."""
    return kept_by_agent_id(record) and owned_principal(
        record["principal"], record.get("actor") or "") is not None


def agent_copy(entry: Mapping[str, Any] | None) -> bool:
    """Whether a copy's `item.copy` entry says an agent made it: `principal` `client`, an `actor`
    of the form an agent's grant gives its token's owner (`agent:<client_id>`), and the person it
    acted for (`details.for`), which the door stamps for an agent's grant alone. A person's copy, a
    copy a person approved or confirmed, and a client container `Token`'s, whatever owner it was
    minted with, are not; nor is no entry, which reads as a person's copy."""
    if not entry or entry.get("event") != "item.copy" or entry.get("principal") != "client":
        return False
    details, actor = entry.get("details"), entry.get("actor")
    return (isinstance(actor, str) and actor.startswith("agent:") and isinstance(details, dict)
            and isinstance(details.get("for"), str) and details["for"] != "")


def _lookup(read: Callable[[str], T], key: str) -> T:
    """One of the place's lookups, its failure raised as `Unread` naming the kind of error."""
    try:
        return read(key)
    except Exception as e:
        raise Unread(type(e).__name__) from None


def _kind(e: BaseException) -> str:
    """How a failure is logged: the kind of error alone, never a message, address or document."""
    return e.args[0] if isinstance(e, Unread) else type(e).__name__


def agent_file(backend: Any, item: ContextItem, naming: Mapping[str, ContextItem],
               uploads: dict[str, Any] | None = None) -> bool:
    """(a) and (b) of storage.md §4 for `item`, among `naming`, the items `items_naming` found for
    its address: a copy must be an agent's by its own `item.copy` entry; then its chain of sources
    is followed by `derived_from` within `naming`, ended as no agent's file by any `approved_by`
    met, and answered by the first item that has an upload, whose record must say an agent's file
    was kept. Who made the copies in between is not asked. A source outside `naming`, a chain that
    comes back on itself, and an item with no upload at its end are no agent's file. Each item's
    upload is read once into `uploads`, which one decision shares across its walks. Raises
    `Unread`."""
    if item.provenance.get("derived_from") and not agent_copy(
            _lookup(backend.copy_entry, item.id)):
        return False
    seen: set[str] = set()
    uploads = {} if uploads is None else uploads
    at: ContextItem | None = item
    while at is not None and at.id not in seen:
        seen.add(at.id)
        if at.provenance.get("approved_by"):
            return False
        if at.id not in uploads:
            uploads[at.id] = _lookup(backend.upload_of, at.id)
        record = uploads[at.id]
        if record is not None:
            return agent_kept(record)
        at = naming.get(at.provenance.get("derived_from") or "")
    return False


#: The first run's own record (storage.md §3.8, v0.7 §AW), at an address no bytes have.
MARK = "0" * 64
#: The entries a file is made by, its maker read from the earliest (storage.md §4, v0.7 §AW).
MADE = ("item.add", "item.copy")


def ruled(backend: Any) -> str:
    """How far v0.7 §AW's first run has got on this container, from its own record at `MARK`:
    "not run" where there is none, "done" where it says so, else "running". Raises what the read
    raises."""
    record = backend.get_deleted(MARK)
    if record is None:
        return "not run"
    return "done" if record.get("first_run") == "done" else "running"


def made_by(entry: Mapping[str, Any] | None, subject: str) -> str | None:
    """Who saved `subject`, from its making entry (`item.add` or `item.copy`) alone (storage.md
    §4, v0.7 §AW): its `actor` where its principal is `interactive`, the container's own `self`
    included, or, for an agent's entry, the person in its `details.for`. Any other entry, an entry
    about another subject and no entry: None, which is no one."""
    if not isinstance(entry, Mapping) or entry.get("event") not in MADE \
            or entry.get("subject") != subject:
        return None
    actor, details = entry.get("actor"), entry.get("details")
    if entry.get("principal") == "interactive":
        return actor if isinstance(actor, str) and actor else None
    person = details.get("for") if isinstance(details, Mapping) else None
    if (entry.get("principal") == "client" and isinstance(actor, str)
            and actor.startswith("agent:") and isinstance(person, str) and person):
        return person
    return None


def approved_chain(item: ContextItem, naming: Mapping[str, ContextItem]) -> bool:
    """Whether a person approved `item` or an item its chain of sources reaches within `naming`
    (`derived_from`); a chain that comes back on itself reads as approved, so "keep approved
    ones" keeps it."""
    seen: set[str] = set()
    at: ContextItem | None = item
    while at is not None:
        if at.id in seen or at.provenance.get("approved_by"):
            return True
        seen.add(at.id)
        at = naming.get(at.provenance.get("derived_from") or "")
    return False


def kept_why(item: ContextItem, naming: Mapping[str, ContextItem],
             made: Mapping[str, Any] | None, tombstone: Mapping[str, Any] | None, *,
             keep_approved: bool = False, erase_others: bool = False) -> str | None:
    """Why v0.7 §AW's rule does not cover `item`, a removed file that is not an agent's kept file
    (storage.md §4), or None where it covers it: "approved" under "keep approved ones" where a
    person approved it or its chain; "unread" where its making entry (`made`) or its newest
    `item.tombstone` (`tombstone`) is not there; "someone_else" where the remover, that entry's
    actor, is not who saved it (`made_by`). Under "erase others' files too" who saved it is not
    asked."""
    if keep_approved and approved_chain(item, naming):
        return "approved"
    remover = tombstone.get("actor") if isinstance(tombstone, Mapping) else None
    if not isinstance(remover, str) or not remover:
        return "unread"
    if erase_others:
        return None
    if not isinstance(made, Mapping):
        return "unread"
    return None if made_by(made, item.id) == remover else "someone_else"


def staged_chain(item: ContextItem, every: Mapping[str, ContextItem],
                 records: Mapping[str, Mapping[str, Any]]) -> bool | None:
    """Whether `item`'s bytes are staged, as `Uploads._staged_at` walks a live item, a removed
    one included: back along `derived_from` within `every`, False at the first item a person
    promoted (verified, or approved once), else answered by the first item with an upload record
    (`records`, by item id), staged where that record was not promoted; False where the walk ends
    with neither. None where the chain comes back on itself: nothing is decided on it."""
    seen: set[str] = set()
    at: ContextItem | None = item
    while at is not None:
        if at.id in seen:
            return None
        seen.add(at.id)
        if at.status == "verified" or at.provenance.get("approved_by"):
            return False
        if at.id in records:
            return not records[at.id].get("promoted")
        at = every.get(at.provenance.get("derived_from") or "")
    return False


def old_files(naming: Mapping[str, ContextItem], staged: set[str] | frozenset[str],
              agent: set[str] | frozenset[str]) -> list[ContextItem]:
    """The removed files naming an address that the rule before v0.7 §AW kept for ever: removed
    artifacts neither staged nor an agent's kept file, by id."""
    return sorted((i for i in naming.values() if i.kind == "artifact"
                   and i.lifecycle.get("tombstoned") and i.id not in staged
                   and i.id not in agent), key=lambda i: i.id)


def latest(files: list[ContextItem]) -> ContextItem:
    """The latest removed of `files`, by its removal time (`lifecycle.updated_at`), then by id."""
    return max(files, key=lambda i: (str(i.lifecycle.get("updated_at") or ""), i.id))


def first_run_decision(naming: Mapping[str, ContextItem], staged: set[str] | frozenset[str],
                       agent: set[str] | frozenset[str], kept: Mapping[str, str],
                       record: Mapping[str, Any] | None, mark_delete: int | None, since: str,
                       tombstones: Mapping[str, Any]) -> str:
    """What v0.7 §AW's first run does with one address (storage.md §4), the first that applies:
    "held" where a live item names it, or a removed item that is not a file, staged or not, as
    `_holds` has it; "agent_only" where every removed file naming it is staged
    or an agent's kept file, its record left exactly as it is; "kept:<why>" where a removed file
    the old rule kept is not covered (`kept`, by id: `kept_why`); "waiting" where its record was
    written after the first run's own record (`delete` past `mark_delete`); "waiting", or
    "unsettle" where that record is settled and copied, where a record not purged waits at least
    until 30 days after `since` (a settled record that was never copied stays "waiting": unsettled,
    the pass would only close it again); else "record", or "kept:unread" where the latest removal's
    `item.tombstone` is not in `tombstones`. Pure: every input read by its caller."""
    if any(not i.lifecycle.get("tombstoned") for i in naming.values()):
        return "held"
    # A removed item that is not a file is covered by no rule (only an artifact can be): it goes on
    # holding the address whatever its status, as `_holds` has it, which lets go only of an agent's
    # file (`agent`, where no item that is not a file is).
    if any(i.kind != "artifact" and i.id not in agent for i in naming.values()):
        return "held"
    old = old_files(naming, staged, agent)
    if not old:
        return "agent_only"
    why = next((kept[i.id] for i in old if i.id in kept), None)
    if why is not None:
        return f"kept:{why}"
    if record is not None and mark_delete is not None and record.get("delete", -1) > mark_delete:
        return "waiting"
    if record is not None and not record["purged"] and record["purge_after"] >= purge_after(since):
        return "unsettle" if record["settled"] and copied(record) else "waiting"
    return "record" if latest(old).id in tombstones else "kept:unread"


def _naming(backend: Any, sha: str) -> dict[str, ContextItem]:
    return {i.id: i for i in _lookup(backend.items_naming, sha)}


def _holds(backend: Any, naming: Mapping[str, ContextItem], but: str | None,
           uploads: dict[str, Any]) -> bool:
    return any(i.id != but and (not i.lifecycle.get("tombstoned")
                                or not agent_file(backend, i, naming, uploads))
               for i in naming.values())


def held(backend: Any, sha: str, *, but: str | None = None) -> bool:
    """(c) of storage.md §4: whether an item other than `but` holds the address `sha`, read only
    through `items_naming`, `copy_entry` and `upload_of`: one not tombstoned, of whatever kind or
    status, or one tombstoned that is not an agent's file (`agent_file`). Uploads, entries, grants
    and addresses hold nothing. Raises `Unread`."""
    return _holds(backend, _naming(backend, sha), but, {})


def deletable(backend: Any, sha: str, *, removing: ContextItem | None = None,
              naming: Mapping[str, ContextItem] | None = None,
              uploads: dict[str, Any] | None = None) -> bool:
    """Whether bytes at `sha` may go: nothing holds the address and, with `removing`, the artifact
    being removed is an agent's file naming it. Asked under the lock, with the place there. A
    caller that has read in the same block what names the address (`naming`) and the items'
    uploads (`uploads`, by item id) passes them, and they are not read again. Any failure, a
    lookup's or a document the walk cannot read, keeps the bytes: it is logged once, by its kind
    alone, and answered False."""
    try:
        naming = _naming(backend, sha) if naming is None else naming
        uploads = {} if uploads is None else uploads
        if removing is not None and not (
                removing.kind == "artifact" and removing.content.get("sha256") == sha
                and agent_file(backend, removing, naming, uploads)):
            return False
        return not _holds(backend, naming, None if removing is None else removing.id, uploads)
    except Exception as e:
        log.warning("bytes were kept: what holds their address could not be read (%s)", _kind(e))
        return False


def purge_after(ts: str) -> str:
    """`PURGE_DAYS` after `ts`, a time as the chain's `ts` is written, in the same form."""
    return time.strftime(TS_FORMAT, time.gmtime(
        calendar.timegm(time.strptime(ts, TS_FORMAT)) + PURGE_DAYS * 86400))


def copied(record: Mapping[str, Any]) -> bool:
    """Whether a record's bytes are in the place for deleted bytes, as its own document says: a
    record with no `copied` mark was copied in its removal's step."""
    return record.get("copied", True) is not False


def move(backend: Any, blobs: Any, ledger: Any, *, item: ContextItem, sha: str,
         tombstone: Mapping[str, Any], copy: bool = True,
         records: list[Any] | None = None) -> bool:
    """Inside the block of `item`'s removal, after its `item.tombstone` entry (`tombstone`) and
    once `deletable` has said its bytes may go (storage.md §4): copy the bytes at `sha` whole to
    the place for deleted bytes, record the address, and append `blob.delete` as the remover.
    `purge_after` is `PURGE_DAYS` after the removal's own `ts`. A record not purged and copied
    means the copy is there already: only its time and its latest removal change, and it is no
    longer settled. Bytes the promoted store has lost, or that do not hash to `sha`, are missing:
    read a piece at a time through `_intact`, which answers what `get` answers (through `get`
    itself in a store that has none), whatever the store's own copy would answer, so nothing moves
    and nothing is appended, and the removal proceeds; where a record not copied waits for the
    address already, it stays not copied, for the pass.
    Without `copy`, as a place's removal moves its files, no storage request is made and the
    record is not read: it is written not copied (`copied` false in its document), not settled,
    and the pass makes the copy (`steps`), finding a copy already in the place as copied. With
    `records`, the record is added there for the caller to write in the same block.
    Any failure raises `StorageBusy`, so the removal rolls back. True where the address is
    recorded."""
    try:
        record = backend.get_deleted(sha) if copy else None
        waiting = record is not None and not record["purged"]
        done = waiting and copied(record)
        if copy and not done:
            intact = getattr(blobs, "_intact", None)  # a store without it is asked through `get`
            there = intact(sha) if intact is not None else blobs.get(sha) is not None
            if there and blobs.set_aside(sha):
                done = True
            elif not waiting:
                return False
        actor, principal = tombstone["actor"], tombstone["principal"]
        after = purge_after(tombstone["ts"])
        entry = ledger.append("blob.delete", actor=actor, principal=principal, subject=sha,
                              scope=item.scope, item=item.id, tombstone=tombstone["seq"],
                              purge_after=after)
        written: dict[str, Any] = dict(DeletedRecord(
            sha256=sha, purge_after=after, settled=False, purged=False, item=item.id,
            delete=entry["seq"], actor=actor, principal=principal))
        if not done:
            written["copied"] = False
        if records is not None:
            records.append(written)
        else:
            backend.put_deleted(written)
        return True
    except StorageBusy:
        raise
    except Exception as e:
        log.warning("a removal's bytes could not be set aside (%s)", type(e).__name__)
        raise StorageBusy("the bytes could not be set aside") from e


def _copy(backend: Any, blobs: Any, sha: str, now: str) -> bool:
    """The pass's copy of a record not copied, in a block of its own that holds the lock from its
    re-read through the mark: the bytes checked whole (`_intact`) and copied to the place, and the
    record marked copied; a copy already in the place, whole by `set_aside`'s construction, is
    marked copied as it is. Bytes missing or not hashing to `sha` are copied nowhere and the record
    is closed, settled with `found` `missing`; a record past its `purge_after` is copied nowhere
    and settled, for the purge. True where the record is copied now, for `_settle` to follow."""
    with backend.atomic():
        record = backend.get_deleted(sha)
        if record is None or record["settled"] or record["purged"] or copied(record):
            return False
        if record["purge_after"] <= now:
            backend.put_deleted({**record, "settled": True})
            return False
        if blobs._deleted_has(sha):
            backend.put_deleted({**record, "copied": True})
            return True
        intact = getattr(blobs, "_intact", None)
        there = intact(sha) if intact is not None else blobs.get(sha) is not None
        if not (there and blobs.set_aside(sha)):
            backend.put_deleted({**record, "settled": True, "found": "missing"})
            return False
        backend.put_deleted({**record, "copied": True})
        return True


def _settle(backend: Any, blobs: Any, sha: str) -> None:
    with backend.atomic():
        record = backend.get_deleted(sha)
        if record is None or record["settled"] or record["purged"] or not copied(record):
            return  # a record not copied is the pass's to copy first (`_copy`)
        gone = not held(backend, sha) and blobs._deleted_has(sha)
        backend.put_deleted({**record, "settled": True})
        if gone:
            blobs._unpromote(sha)  # last: a failure rolls the mark back


def settle(backend: Any, blobs: Any, sha: str) -> None:
    """After the COMMIT of a removal whose bytes `move` set aside (storage.md §4), in a short block
    that holds the lock from its re-check through the delete: the copy in the promoted store goes
    where nothing holds the address now (`held`) and the deleted copy is there, and the record is
    marked settled whether the copy went or was kept. A record already settled, purged or absent is
    left as it is. Appends nothing. Any failure, the lock not taken in time, a lookup or the store's
    delete, is logged by its kind and leaves the record not settled, for the pass: it never reaches
    the removal, which has committed, nor the work queued after this."""
    try:
        _settle(backend, blobs, sha)
    except Exception as e:
        log.warning("a removal's bytes were not settled (%s); the pass settles them", _kind(e))


def _purge(backend: Any, blobs: Any, ledger: Any, listed: Mapping[str, Any], now: str,
           left: Counter[str]) -> None:
    """One record `deleted_due` listed, in a block of its own: purged with `blob.purge` only where
    the record read again under the lock is the one listed, and its own document says it is due;
    else it is left, under the kind it was left for."""
    sha = listed["sha256"]
    with backend.atomic():
        record = backend.get_deleted(sha)
        if record != listed:  # a removal since the list moved it, or unsettled it
            left["changed since it was listed"] += 1
            return
        if record["purged"] or not record["settled"] or record["purge_after"] > now:
            left["not due by its own document"] += 1
            return
        with attributed(None):  # no request's stamp: the purge is no one's act at its own ts
            ledger.append("blob.purge", actor=record["actor"], principal=record["principal"],
                          subject=sha, scope=None, delete=record["delete"])
        backend.put_deleted({**record, "purged": True})
        if not copied(record) and not held(backend, sha):
            blobs._unpromote(sha)  # bytes that never reached the place: last, as `_settle` does
        backend.after_commit(lambda: _drop(backend, blobs, sha, left))


#: `_drop`'s mark, in the run's counts, that its delete did not take the lock in time.
_BUSY = "busy"


def _drop(backend: Any, blobs: Any, sha: str, left: Counter[str]) -> None:
    """After the purge's COMMIT, in a short block that holds the lock from its re-check that the
    record is still purged through the delete, so a removal in between keeps its copy: the copy at
    `deleted/<sha>` goes, and nothing else. One that fails leaves the copy under a purged record;
    the lock not taken in time is counted under `_BUSY` too, for the pass to end once it returns."""
    try:
        with backend.atomic():
            record = backend.get_deleted(sha)
            if record is not None and record["purged"]:
                blobs.purge(sha)
    except Exception as e:
        left[f"purged, its copy not deleted ({_kind(e)})"] += 1
        if isinstance(e, StorageBusy):
            left[_BUSY] += 1


def run(backend: Any, blobs: Any, ledger: Any, *, now: Callable[[], str] | None = None) -> None:
    """The pass for deleted bytes (storage.md §4), whole and at once, as the open runs it."""
    for _ in steps(backend, blobs, ledger, now=now):
        pass


def steps(backend: Any, blobs: Any, ledger: Any, *,
          now: Callable[[], str] | None = None) -> Iterator[None]:
    """The pass for deleted bytes (storage.md §4), a record at a time: where the place is there,
    read again now, each record not settled is copied first where its document says it is not
    (`_copy`) and settled as `settle` does, then each record due at
    `now` (the chain's clock unless named) is marked purged with `blob.purge`, which carries the
    remover's actor and principal from the record and the latest `blob.delete`'s `seq`, and its
    copy is deleted after the COMMIT (`_drop`). The lists are read outside the lock, each record
    as its document is stored, and each is parsed and taken in a short block of its own, read
    again under the lock there; a record that cannot be settled is never due, so it is never
    purged. A record that fails, one whose document cannot be read included, is left as it is
    for the next pass, neither settled nor purged, and the pass goes on: the records left are
    logged once a run for each kind, never by address or document. The lock not taken in time
    ends the run, logged once, since every other record would wait as long; so does a delete
    after a COMMIT that did not take it, once its record's block has returned. A list whose read
    fails ends it too, raised to its caller to log. It yields after each record's blocks, never
    inside one, so a door lets its other work run in between; closed there, it ends with the
    records after it left for the next pass."""
    if not backend.deleted_ready():  # its own one line says what is missing
        return
    left: Counter[str] = Counter()
    try:
        at = (now or now_iso)()
        for text in backend.deleted_unsettled():
            try:
                record = json.loads(text)  # here, so a document that cannot be read fails alone
                if copied(record) or _copy(backend, blobs, record["sha256"], at):
                    _settle(backend, blobs, record["sha256"])
            except StorageBusy:
                raise
            except Exception as e:
                left[f"not settled ({_kind(e)})"] += 1
            yield
        for text in backend.deleted_due(at):
            try:
                _purge(backend, blobs, ledger, json.loads(text), at, left)
            except StorageBusy:
                raise
            except Exception as e:
                left[f"not purged ({_kind(e)})"] += 1
            if left.pop(_BUSY, 0):  # its delete after the COMMIT waited the lock out
                raise StorageBusy("the lock was not taken in time")
            yield
    except StorageBusy:
        log.warning("the pass for deleted bytes stopped: the lock was not taken in time")
    finally:
        for kind, n in sorted(left.items()):
            log.warning("the pass for deleted bytes left %d records %s", n, kind)
