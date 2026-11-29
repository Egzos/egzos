# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Blob store on an object store, through OpenDAL (v0.7 §S): the directory store's surface and
refusals (storage.md §4) over a synchronous `opendal.Operator`, whose root is the blob root, with
`sha256/<hash>`, `staging/<hash>` and `deleted/<hash>` under it. Using it needs
`pip install "egzoscore[objects]"`; importing this module does not.

What each method relies on is read from `capability()`, never assumed:
- `promote` copies where the service can (an S3-style store: one server-side copy, whole or not
  at all), else reads and writes (memory, a test fake, cannot), and never renames the staged copy,
  so a block that rolls back keeps it. A service that renames as well, a directory, copies to a
  name of its own in staging, of a transfer's own name's form, and renames that into place, as
  its copy is written in place.
  Its delete, as `discard`'s, waits for the act's COMMIT (`defer`, §3.6); a crash before it leaves
  a staged copy a retried `promote` or the next open's sweep removes (§4).
- `set_aside` copies promoted bytes to `deleted/<hash>` by `promote`'s way: a server-side copy,
  through a name of its own in staging where the service renames too, else a `get`, which
  re-hashes, and one write.
- `settle` moves a transfer's copy (`stage_as`) to its address whole: a rename where the service
  has one, else a server-side copy and a delete, else a read, a write and a delete.
- A blob is written as whole bytes in one `write`, never through `open(..., "wb")`, whose exit
  commits what was written so far. On a directory, an `fs_operator` writes to a temporary name on
  the root's own filesystem and renames it into place, so no blob is ever seen part-written.
- `put` dedups by a create-only write where the service reports one, else asks `exists` first;
  an operator layered with `CapabilityOverrideLayer("write_with_if_not_exists=false")` takes the
  second way. `discard` asks `exists` first: `delete` is silent on a missing key.
- `get` re-hashes what it read, so a store can lose bytes but never substitute them; `promote`
  does not yet (§4, a1p), as that would read every staged object before moving it.

Like the directory store it issues nothing: a URL is `grant_url`'s rendering of Trust's grant.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Any

from egzos._ids import ulid
from egzos.store.blobs import (
    GRANT_QUERY,
    BlobStore,
    _check,
    _check_own,
    _hashed,
    _is_digest,
    _is_own,
    grant_url,
)

if TYPE_CHECKING:
    import opendal

__all__ = ["GRANT_QUERY", "ObjectBlobStore", "fs_operator", "grant_url"]


def _opendal() -> Any:
    """OpenDAL, or an ImportError that names the extra installing it."""
    try:
        import opendal
    except ImportError as e:
        raise ImportError('an object store needs OpenDAL: pip install "egzoscore[objects]"') from e
    return opendal


def fs_operator(root: Path) -> opendal.Operator:
    """A directory as an object store. Each write goes to a temporary name in `<root>/.tmp`, so on
    the root's own filesystem, and is renamed into place: without it a write lands in place, and a
    failed one leaves a truncated blob. A failed write may leave its temporary file behind."""
    root = Path(root).absolute()
    return _opendal().Operator("fs", root=str(root), atomic_write_dir=str(root / ".tmp"))


class ObjectBlobStore:
    """`BlobStore` (storage.md §4) on an opendal `Operator`, whose root is the blob root."""

    digest = staticmethod(BlobStore.digest)  # one definition of a content address

    def __init__(self, op: opendal.Operator):
        opendal = _opendal()
        if not isinstance(op, opendal.Operator):  # an AsyncOperator answers with coroutines
            raise TypeError("ObjectBlobStore takes a synchronous opendal.Operator")
        self.op = op
        self._missing = opendal.exceptions.NotFound
        self._taken = opendal.exceptions.ConditionNotMatch
        can = op.capability()
        self.create_only = bool(can.write_with_if_not_exists)
        moves = "copy+delete" if can.copy else "read+write+delete"
        self.promotes_by = "copy+rename+delete" if can.copy and can.rename else moves
        self.settles_by = "rename" if can.rename else moves
        self.defer: Callable[[str], object] = self._unstage  # as the directory store's

    def put(self, data: bytes) -> str:
        sha = self.digest(data)
        key = f"sha256/{sha}"
        if self.create_only:
            with contextlib.suppress(self._taken):  # already there: dedup by construction
                self.op.write(key, data, if_not_exists=True)
        elif not self.op.exists(key):
            self.op.write(key, data)
        return sha

    def stage(self, data: bytes) -> str:
        sha = self.digest(data)
        self.op.write(f"staging/{sha}", data)  # never deduped against promoted bytes [0.3 · 41]
        return sha

    def stage_as(self, name: str, data: bytes | bytearray) -> None:
        """The directory store's `stage_as`: one whole write under the transfer's own name."""
        _check_own(name)
        self.op.write(f"staging/{name}", data)

    def settle(self, name: str, sha: str) -> None:
        """The directory store's `settle`, by the way `settles_by` names: bytes of another size at
        the address are replaced."""
        _check_own(name)
        _check(sha)
        src, dst = f"staging/{name}", f"staging/{sha}"
        if not self.op.exists(src):
            raise FileNotFoundError("nothing is staged under that name")
        if self.op.exists(dst) and (
                self.op.stat(dst).content_length == self.op.stat(src).content_length):
            self.op.delete(src)
        elif self.settles_by == "rename":
            self.op.rename(src, dst)
        else:
            if self.settles_by == "copy+delete":
                self.op.copy(src, dst)
            else:
                self.op.write(dst, self.op.read(src))
            self.op.delete(src)

    def promote(self, sha: str) -> bool:
        """The directory store's `promote` ([0.3 · 43]), decided by the staged bytes alone: any
        promoted copy is replaced, and `False` means nothing was staged at that address."""
        _check(sha)
        src, dst = f"staging/{sha}", f"sha256/{sha}"
        if self.promotes_by == "read+write+delete":
            try:
                data = self.op.read(src)
            except self._missing:
                return False
            self.op.write(dst, data)
        elif not self.op.exists(src):
            return False
        elif self.promotes_by == "copy+rename+delete":
            tmp = f"staging/{ulid()}"  # the sweep's, if a crash leaves it (§4)
            self.op.copy(src, tmp)
            self.op.rename(tmp, dst)
        else:
            self.op.copy(src, dst)
        self.defer(sha)  # after the COMMIT, a re-check, then the delete
        return True

    def get(self, sha: str) -> bytes | None:
        if not _is_digest(sha):
            return None  # never a key built from a value that is not a digest
        try:
            data = self.op.read(f"sha256/{sha}")
        except self._missing:
            return None
        return data if self.digest(data) == sha else None  # lost, never substituted (§4)

    def exists(self, sha: str) -> bool:
        return _is_digest(sha) and self.op.exists(f"sha256/{sha}")

    def _intact(self, sha: str) -> tuple[Any, ...] | None:
        """The directory store's `_intact`, through the operator's reader, a `PIECE` at a time, the
        key's `_mark` the same before and after the read."""
        if not _is_digest(sha):
            return None
        try:
            seen = self._mark(sha)
            if seen is None:
                return None  # no mark, so its block reads the bytes itself
            with self.op.open(f"sha256/{sha}", "rb") as f:
                ok = _hashed(f) == sha
            return seen if ok and self._mark(sha) == seen else None
        except Exception:  # a missing key fails at its first read
            return None

    def _mark(self, sha: str) -> tuple[Any, ...] | None:
        """The key at `sha256/<sha>` as the operator states it: its etag, size and time, where it
        gives an etag or a time; else None, so a removal's block reads the bytes itself."""
        try:
            meta = self.op.stat(f"sha256/{sha}") if _is_digest(sha) else None
        except Exception:
            return None
        if meta is None or (meta.etag is None and meta.last_modified is None):
            return None
        return meta.etag, meta.content_length, meta.last_modified

    def discard(self, sha: str) -> bool:
        """Delete STAGED bytes, never promoted ones ([0.3 · 44]); True if there were any. The
        delete waits for the act's COMMIT (`defer`)."""
        _check(sha)
        if not self.op.exists(f"staging/{sha}"):
            return False
        self.defer(sha)
        return True

    def set_aside(self, sha: str) -> bool:
        """The directory store's `set_aside` (storage.md §4), by the way `promotes_by` names: the
        promoted bytes at `sha` copied whole to `deleted/<sha>`; False where there are none."""
        _check(sha)
        src, dst = f"sha256/{sha}", f"deleted/{sha}"
        if self.promotes_by == "read+write+delete":
            data = self.get(sha)
            if data is None:
                return False
            self.op.write(dst, data)
            return True
        if not self.op.exists(src):
            return False
        try:
            if self.promotes_by == "copy+rename+delete":
                tmp = f"staging/{ulid()}"  # the sweep's, if a crash leaves it (§4)
                self.op.copy(src, tmp)
                self.op.rename(tmp, dst)
            else:
                self.op.copy(src, dst)
        except self._missing:
            return False
        return True

    def purge(self, sha: str) -> bool:
        """The directory store's `purge`: `deleted/<sha>` deleted now, True if there was a copy."""
        _check(sha)
        key = f"deleted/{sha}"
        if not self.op.exists(key):  # `delete` is silent on a missing key
            return False
        self.op.delete(key)
        return True

    def _deleted_has(self, sha: str) -> bool:
        """The directory store's `_deleted_has`: whether `deleted/<sha>` holds a copy."""
        _check(sha)
        return self.op.exists(f"deleted/{sha}")

    def _deleted_names(self) -> list[str]:
        """Every address in `deleted/`, for the place's pass alone: the store's own listing."""
        names = (entry.path.rpartition("/")[2] for entry in self.op.list("deleted/"))
        return sorted(name for name in names if _is_digest(name))

    def _restore(self, sha: str) -> bool:
        """The directory store's `_restore`: the copy at `deleted/<sha>` written back whole, only
        where it hashes to `sha`, over whatever at the address does not; True only where `get`
        now answers with it."""
        _check(sha)
        try:
            data = self.op.read(f"deleted/{sha}")
        except self._missing:
            return False
        if self.digest(data) != sha:
            return False
        if self.get(sha) is None:
            self.op.write(f"sha256/{sha}", data)  # one whole write, never create-only
        return self.get(sha) is not None

    def _unstage(self, sha: str) -> bool:
        """Delete the bytes staged at `sha` now, True if there were any: what `defer` runs."""
        _check(sha)
        key = f"staging/{sha}"
        if not self.op.exists(key):
            return False
        self.op.delete(key)
        return True

    def _unpromote(self, sha: str) -> None:
        """The directory store's `_unpromote`: the copy at the promoted address, deleted now."""
        _check(sha)
        self.op.delete(f"sha256/{sha}")  # silent on a missing key

    def _staged_names(self) -> list[str]:
        """Every address staged here, for the open-time sweep alone (storage.md §4): the store's
        own listing, no `BlobStore` method and no reader's."""
        names = (entry.path.rpartition("/")[2] for entry in self.op.list("staging/"))
        return sorted(name for name in names if _is_digest(name))

    def _drop(self, name: str) -> None:
        """Delete a transfer's own copy now, if there is one; never an address."""
        _check_own(name)
        self.op.delete(f"staging/{name}")

    def _own_names(self) -> list[str]:
        """Every transfer's own name in staging, for the open-time sweep alone."""
        names = (entry.path.rpartition("/")[2] for entry in self.op.list("staging/"))
        return sorted(name for name in names if _is_own(name))
