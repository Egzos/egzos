# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The count before v0.7 §AW's code lands (storage.md §4): how many removed files, and how many of
their bytes, the first run would record, and what each of the owner's words would change, read
from the database alone. It opens no container and writes nothing: sqlite is opened read-only by
its file's own mode, and Postgres in a session whose transactions are read-only. Its answer is the
one `first_run_decision` gives each address, the decision the first run takes."""

from __future__ import annotations

import json
import os
import re
import sqlite3
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from egzos import binding
from egzos.backends import sqlite as lite
from egzos.backends.base import first_copies, first_copy, naming, newest_tombstones
from egzos.model import ContextItem, now_iso
from egzos.store.deleted import (
    MARK,
    agent_file,
    first_run_decision,
    kept_why,
    latest,
    old_files,
    purge_after,
    staged_chain,
)

#: Removed files read a page at a time by id, and addresses decided this many at a time.
PAGE = 500
_DIGEST = re.compile(r"[0-9a-f]{64}")
_COPY = ("run it while the door is up, or on a copy made with"
         " `sqlite3 egzos.db '.backup /path/copy.db'`")
#: The objects the reads need, as the place for deleted bytes makes them (storage.md §3.8).
_PLACE = ("deleted_blobs", "items_sha256", "audit_subject", "uploads_item")


class Refused(Exception):
    """The count could not be taken: its one line says why by kind, never a path or a message."""


class _Sqlite:
    """The reads the count asks, each the sqlite backend's own statement, on a connection opened
    read-only: nothing here can write the file."""

    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def _all(self, query: str, *args: Any) -> list[Any]:
        return self.db.execute(query, args).fetchall()

    def deleted_ready(self) -> bool:
        found = {n for (n,) in self._all("SELECT name FROM sqlite_master WHERE name IN"
                                         " (?, ?, ?, ?)", *_PLACE)}
        return found == set(_PLACE)

    def get_deleted(self, sha256: str) -> dict[str, Any] | None:
        rows = self._all("SELECT doc FROM deleted_blobs WHERE sha256 = ?", sha256)
        return json.loads(rows[0][0]) if rows else None

    def list_uploads(self) -> list[dict[str, Any]]:
        return [json.loads(doc) for (doc,) in self._all("SELECT doc FROM uploads ORDER BY rowid")]

    def upload_of(self, item_id: str) -> dict[str, Any] | None:
        found = naming(self._all(lite.UPLOAD_OF, item_id), ("item",), item_id)
        return found[0] if found else None

    def removed_files(self, after: str, limit: int) -> list[tuple[str, str]]:
        return [(i, doc) for i, doc in self._all(lite.REMOVED_FILES, after, limit)]

    def items_naming_any(self, sha256s: Iterable[str]) -> list[ContextItem]:
        shas = frozenset(sha256s)
        rows = self._all(lite.ITEMS_NAMING_ANY, json.dumps([*sorted(shas), "?"]))
        return [ContextItem.from_dict(d) for d in naming(rows, ("content", "sha256"), shas)]

    def copy_entry(self, item_id: str, *, made: bool = False) -> dict[str, Any] | None:
        return first_copy(self._all(lite.COPY_ENTRY, item_id), item_id, made=made)

    def copy_entries(self, item_ids: Iterable[str], *, made: bool = False) -> dict[str, Any]:
        keys = {i: i for i in item_ids}
        rows = self._all(lite.COPY_ENTRIES, json.dumps(list(keys))) if keys else []
        return first_copies({k: (seq, doc) for k, seq, doc in rows}, keys, made=made)

    def tombstone_entries(self, item_ids: Iterable[str]) -> dict[str, Any]:
        keys = {i: i for i in item_ids}
        rows = self._all(lite.TOMBSTONE_ENTRIES, json.dumps(list(keys))) if keys else []
        return newest_tombstones({k: (seq, doc) for k, seq, doc in rows}, keys)

    def close(self) -> None:
        self.db.close()


#: The startup option the count opens Postgres with, and the session's own word for it.
_READ_ONLY = "-c default_transaction_read_only=on"


def _named(home: Path) -> tuple[Any, str | None]:
    """The database `EGZOS_DATABASE_URL` names, for the count: opened only where the container at
    `home` would open it (`HomeBinding.reading`: every stop of storage.md §3.7, the binding never
    written), read-only. That is asked for at the start and read back, since a pooler may drop
    the option and the variable's own may swallow it. Answers the backend, or the words of what
    stopped it, and raises nothing: no driver's error is left behind an error of the count's."""
    backend = None
    try:
        backend = binding.HomeBinding(home).reading(_READ_ONLY)
        if backend.db.execute("SHOW transaction_read_only").fetchone() == ("on",):
            return backend, None
        said = "the database did not open read-only"
    except binding.HomeBindingError as stop:
        said = str(stop)
    except Exception as e:
        said = f"the database could not be read ({type(e).__name__})"
    if backend is not None:
        backend.close()
    return None, said


def _open(home: Path) -> Any:
    """The database the container at `home` reads, opened read-only: the one `EGZOS_DATABASE_URL`
    names (`_named`); else the home's own `egzos.db`, by its file's read-only mode. Never a
    container. A home bound to a database (its binding file is there) is refused where the
    variable is unset, as the container refuses it and in its words: it never reads the home's
    own `egzos.db` in its place."""
    bound = binding.HomeBinding(Path(home))
    if bound.named:
        reader, stop = _named(Path(home))
        if stop is not None:
            raise Refused(stop)
        return reader
    if bound.path.exists():
        raise Refused(str(binding.HomeBindingError("unset")))
    path = Path(home) / "egzos.db"
    if not path.is_file():
        raise Refused("no container here")
    try:
        db = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        db.execute("SELECT count(*) FROM sqlite_master").fetchone()
    except sqlite3.Error as e:
        said = f"the database could not be opened read-only ({type(e).__name__}): {_COPY}"
    else:
        return _Sqlite(db)
    raise Refused(said)


def _size(items: Iterable[ContextItem]) -> int:
    sizes = [s for i in items if isinstance(s := i.content.get("size"), int)
             and not isinstance(s, bool) and s >= 0]
    return max(sizes, default=0)


def _tally() -> dict[str, int]:
    return {"files": 0, "bytes": 0}


def count(home: Path, now: str | None = None) -> dict[str, Any]:
    """The count (storage.md §4, v0.7 §AW) for the container at `home`, at `now` (the clock's
    time unless named). Raises `Refused`, by kind."""
    reader = _open(home)
    try:
        if reader.deleted_ready():
            return _count(reader, now or now_iso())
        said = "the place for deleted bytes is not there"
    except Exception as e:  # by kind alone: a message can name a path or a document
        said = f"the database could not be read ({type(e).__name__})"
    finally:
        reader.close()
    raise Refused(said)  # after the `except`: no driver's error is left behind it


def _count(r: Any, now: str) -> dict[str, Any]:
    mark = r.get_deleted(MARK)
    since = mark["purge_after"] if mark else now  # a run under way decides from its own time
    mark_delete = mark.get("delete") if mark else None
    first_run = "not run" if mark is None else (
        "done" if mark.get("first_run") == "done" else "running")
    records = {u["item"]: u for u in r.list_uploads() if u.get("item")}
    kept = {why: _tally() for why in ("someone_else", "approved", "unread")}
    answer: dict[str, Any] = {"files": 0, "addresses": 0, "bytes": 0}
    at_once, approved, n = _tally(), _tally(), {"agent_only": 0, "held": 0, "waiting": 0}
    shas: dict[str, None] = {}
    after = ""
    while True:
        rows = r.removed_files(after, PAGE)
        for _, doc in rows:
            try:
                sha = ContextItem.from_dict(json.loads(doc)).content.get("sha256")
            except Exception:  # noqa: BLE001 - one row that cannot be read fails alone
                kept["unread"]["files"] += 1
                continue
            if isinstance(sha, str) and _DIGEST.fullmatch(sha):
                shas[sha] = None
        if len(rows) < PAGE:
            break
        after = rows[-1][0]
    addresses = list(shas)
    for start in range(0, len(addresses), PAGE):
        chunk = addresses[start:start + PAGE]
        found: dict[str, dict[str, ContextItem]] = {s: {} for s in chunk}
        for item in r.items_naming_any(chunk):
            found[item.content["sha256"]][item.id] = item
        gone = [i for named in found.values() for i in named.values()
                if i.kind == "artifact" and i.lifecycle.get("tombstoned")]
        made = r.copy_entries([i.id for i in gone], made=True)
        tombs = r.tombstone_entries([i.id for i in gone])
        for sha in chunk:
            named = found[sha]
            removed = [i for i in gone if i.content.get("sha256") == sha]
            size = _size(named.values())
            try:
                every = {i.id: i for i in named.values() if i.kind == "artifact"}
                chains = {i.id: staged_chain(i, every, records) for i in removed}
                if None in chains.values():
                    raise ValueError("a chain of sources comes back on itself")
                staged = {i for i, s in chains.items() if s}
                uploads = {i: records.get(i) for i in named}
                agent = {i.id for i in removed if i.id not in staged
                         and agent_file(r, i, named, uploads)}
                old = old_files(named, staged, agent)
                why = {i.id: w for i in old
                       if (w := kept_why(i, named, made.get(i.id), tombs.get(i.id)))}
                strict = {i.id: w for i in old if (w := kept_why(
                    i, named, made.get(i.id), tombs.get(i.id), keep_approved=True))}
                record = r.get_deleted(sha)
                outcome = first_run_decision(named, staged, agent, why, record, mark_delete,
                                             since, tombs)
                narrow = first_run_decision(named, staged, agent, strict, record, mark_delete,
                                            since, tombs)
            except Exception:  # noqa: BLE001 - an address that cannot be decided keeps its bytes
                kept["unread"]["files"] += len(removed)
                kept["unread"]["bytes"] += size
                continue
            if outcome in ("record", "unsettle"):
                answer["files"] += len(old)
                answer["addresses"] += 1
                answer["bytes"] += size
                ts = tombs[latest(old).id].get("ts")
                if outcome == "record" and isinstance(ts, str) and purge_after(ts) <= now:
                    at_once["files"] += len(old)
                    at_once["bytes"] += size
                if narrow not in ("record", "unsettle"):
                    approved["files"] += len(old)
                    approved["bytes"] += size
            elif outcome.startswith("kept:"):
                kept[outcome[5:]]["files"] += len(old)
                kept[outcome[5:]]["bytes"] += size
            else:
                n[outcome] += 1
    return {**answer, "erased_at_once_if_counted_back": at_once, "kept": kept,
            "approved_also_erased": approved, "agent_only": n["agent_only"],
            "kept_live_holder": n["held"], "already_waiting": n["waiting"],
            "first_run": first_run}


def lines(answer: dict[str, Any]) -> str:
    """The count for a person to read, one fact a line."""
    k, a = answer["kept"], answer["erased_at_once_if_counted_back"]
    return "\n".join([
        f"the first run would record {answer['files']} removed files at "
        f"{answer['addresses']} addresses, {answer['bytes']} bytes at most",
        f"  of them, {answer['approved_also_erased']['files']} files "
        f"({answer['approved_also_erased']['bytes']} bytes) a person approved: "
        "\"keep approved ones\" would keep them",
        f"  of them, {a['files']} files ({a['bytes']} bytes) were removed over 30 days ago: "
        "\"erase the old ones now\" would erase them at the first run",
        "kept, every removed file at each such address: "
        f"{k['someone_else']['files']} files ({k['someone_else']['bytes']} bytes) where one was "
        "saved under another name than the one that removed it (\"erase others' files too\" "
        f"would add them), {k['unread']['files']} files ({k['unread']['bytes']} bytes) where one "
        f"could not be decided, {k['approved']['files']} where one was approved",
        f"left as they are: {answer['agent_only']} addresses of agents' files on their own 30 "
        f"days, {answer['kept_live_holder']} a live item names, {answer['already_waiting']} "
        "already waiting",
        f"first run: {answer['first_run']}",
    ])
