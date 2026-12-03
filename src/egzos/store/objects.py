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
- A blob at an address is written as whole bytes in one `write`, never through `open(..., "wb")`,
  whose exit commits what was written so far. Only a transfer's own copy under `staging/<name>`,
  which no reader reaches, is taken a piece at a time (`_receive`) and sent a part at a time; it
  is whole at its name only once closed, and one that is not kept is closed, then deleted. On a
  directory, an `fs_operator` writes to a temporary name on the root's own filesystem and renames
  it into place, so no blob is ever seen part-written.
- `put` dedups by a create-only write where the service reports one, else asks whether the key
  is there first; an operator layered with
  `CapabilityOverrideLayer("write_with_if_not_exists=false")` takes the second way. `discard`
  asks whether the key is there first: `delete` is silent on a missing key.
- Whether a key is there, and how long it is, are asked in one way (`_length`): the operator's
  `stat`, and, only where a service answers a HEAD of an empty object with no length (#473), a
  read of at most one byte, so a file of 0 bytes takes every step a longer one takes. Such a
  service refuses a copy of an empty object too, so 0 bytes are written where they would be
  copied (`_copy`).
- The open-time sweep's two calls OpenDAL does not offer, a listing of the unfinished multipart
  uploads in staging and the end of one (`_own_uploads`, `_end_upload`), go to the S3 service
  itself (`_multipart`), where the binding names one; elsewhere there are none.
- `get` re-hashes what it read, so a store can lose bytes but never substitute them; `promote`
  does not: promoted bytes are checked at `get` (§4), as reading every staged object before
  moving it would undo the server-side copy.

Like the directory store it issues nothing: a URL is `grant_url`'s rendering of Trust's grant.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

from egzos._ids import ulid
from egzos.store._multipart import Calls, S3Place, Unanswered
from egzos.store.blobs import (
    GRANT_QUERY,
    PIECE,
    BlobStore,
    _check,
    _check_own,
    _Copy,
    _hashed,
    _is_digest,
    _is_own,
    grant_url,
)

if TYPE_CHECKING:
    import opendal

__all__ = ["GRANT_QUERY", "ObjectBlobStore", "fs_operator", "grant_url"]

log = logging.getLogger(__name__)

#: The part a transfer's own copy is sent to the service in: S3's smallest multipart part.
STAGE_PART = 5 << 20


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
    failed one leaves a truncated blob. A failed write may leave its temporary file in `.tmp`,
    which no key resolves and nothing sweeps. No binding builds this operator (a home's store is
    the directory store, a hosted one's an S3 service); one that does must sweep `.tmp` (#340)."""
    root = Path(root).absolute()
    return _opendal().Operator("fs", root=str(root), atomic_write_dir=str(root / ".tmp"))


class ObjectBlobStore:
    """`BlobStore` (storage.md §4) on an opendal `Operator`, whose root is the blob root."""

    digest = staticmethod(BlobStore.digest)  # one definition of a content address

    def __init__(self, op: opendal.Operator, s3: S3Place | None = None):
        opendal = _opendal()
        if not isinstance(op, opendal.Operator):  # an AsyncOperator answers with coroutines
            raise TypeError("ObjectBlobStore takes a synchronous opendal.Operator")
        self.op = op
        self._calls = None if s3 is None else Calls(s3)
        self._under = f"{s3.prefix}/staging/" if s3 is not None and s3.prefix else "staging/"
        self._missing = opendal.exceptions.NotFound
        self._taken = opendal.exceptions.ConditionNotMatch
        self._unanswered = opendal.exceptions.Unexpected
        self._unmet = opendal.exceptions.RangeNotSatisfied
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
        elif self._length(key) is None:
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
        size = self._length(src)
        if size is None:
            raise FileNotFoundError("nothing is staged under that name")
        if self._length(dst) == size:
            self.op.delete(src)
        elif self.settles_by == "rename":
            self.op.rename(src, dst)
        else:
            if self.settles_by == "copy+delete":
                self._copy(src, dst, size)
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
        elif (size := self._length(src)) is None:
            return False
        elif self.promotes_by == "copy+rename+delete":
            tmp = f"staging/{ulid()}"  # the sweep's, if a crash leaves it (§4)
            self._copy(src, tmp, size)
            self.op.rename(tmp, dst)
        else:
            self._copy(src, dst, size)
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
        return _is_digest(sha) and self._length(f"sha256/{sha}") is not None

    def _length(self, key: str) -> int | None:
        """How many bytes are at `key`, None where it is not there: what every step asks of a key.
        The operator's `stat`; where that raises its `Unexpected` error, as a service whose answer
        to a HEAD of an empty object carries no length raises it (#473), and only then, a read of
        at most one byte: none, or a range from 0 the key cannot meet, is a key there with 0
        bytes; a key not there is not there; a key with bytes raises the stat's own error. The read
        follows any `Unexpected` error of the stat, so a passing failure of the service of that kind
        costs one more read, of at most one byte, before the stat's own error is raised."""
        try:
            return self.op.stat(key).content_length
        except self._missing:
            return None
        except self._unanswered:
            try:
                if self.op.read(key, offset=0, size=1) == b"":
                    return 0
            except self._missing:
                return None
            except self._unmet:
                return 0
            except Exception:  # noqa: BLE001 — the stat's error is the one raised
                pass
            raise

    def pieces(self, sha: str) -> contextlib.AbstractContextManager[Callable[[], bytes] | None]:
        """storage.md §4: the promoted bytes a piece at a time, unjudged (`_pieces`)."""
        return self._pieces(sha)

    @contextlib.contextmanager
    def _pieces(self, sha: str) -> Iterator[Callable[[], bytes] | None]:
        """The directory store's `_pieces`, through the operator's reader, whose first piece is
        read here, as a service may say a key is not there only once it is read; None where it is
        not there."""
        if not _is_digest(sha):
            yield None  # never a key built from a value that is not a digest
            return
        key, f, first = f"sha256/{sha}", None, None
        try:
            f = self.op.open(key, "rb")
            first = [f.read(PIECE)]
        except Exception as e:
            if f is not None:
                f.close()
            if not self._gone(key, e):
                raise
        if first is None:
            yield None
            return
        with f:
            yield lambda: first.pop() if first else f.read(PIECE)

    def _copy(self, src: str, dst: str, size: int) -> None:
        """The service's copy of `src`, of `size` bytes, to `dst`; 0 bytes are written, not copied,
        as a service that answers a HEAD of an empty object with no length refuses that copy."""
        if size == 0:
            self.op.write(dst, b"")
        else:
            self.op.copy(src, dst)

    def _gone(self, key: str, error: Exception) -> bool:
        """Whether a read of `key` failed as one of a key that is not there: as the operator says
        it, or as a file does, the reader's own error, where the key is in fact not there."""
        return isinstance(error, self._missing) or (
            isinstance(error, OSError) and self._length(key) is None)

    def _intact(self, sha: str) -> bool:
        """The directory store's `_intact`, through `_pieces`. A key that is not there is False,
        as `get` answers it; a read that fails on a key that is there raises."""
        try:
            with self._pieces(sha) as found:
                return found is not None and _hashed(found) == sha
        except Exception as e:
            if self._gone(f"sha256/{sha}", e):
                return False
            raise

    def _receive(self, name: str, size: int) -> _Copy:
        """The directory store's `_receive`, through the operator's writer, which sends the copy
        a `STAGE_PART` at a time, holding a few parts whatever the copy's size (`size` is the most
        it takes): the copy is whole at its name only once `close` commits it; `drop` closes it,
        which commits what was written, as the writer has no abort, then deletes the key. A copy
        already at the name is replaced, where the directory store refuses it; each transfer's
        name is its own. For one thread at a time."""
        _check_own(name)
        key = f"staging/{name}"
        return _Copy(self.op.open(key, "wb", chunk=STAGE_PART), size,
                     lambda f: f.close(), lambda: self.op.delete(key))

    def discard(self, sha: str) -> bool:
        """Delete STAGED bytes, never promoted ones ([0.3 · 44]); True if there were any. The
        delete waits for the act's COMMIT (`defer`)."""
        _check(sha)
        if self._length(f"staging/{sha}") is None:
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
        size = self._length(src)
        if size is None:
            return False
        try:
            if self.promotes_by == "copy+rename+delete":
                tmp = f"staging/{ulid()}"  # the sweep's, if a crash leaves it (§4)
                self._copy(src, tmp, size)
                self.op.rename(tmp, dst)
            else:
                self._copy(src, dst, size)
        except self._missing:
            return False
        return True

    def purge(self, sha: str) -> bool:
        """The directory store's `purge`: `deleted/<sha>` deleted now, True if there was a copy."""
        _check(sha)
        key = f"deleted/{sha}"
        if self._length(key) is None:  # `delete` is silent on a missing key
            return False
        self.op.delete(key)
        return True

    def _deleted_has(self, sha: str) -> bool:
        """The directory store's `_deleted_has`: whether `deleted/<sha>` holds a copy."""
        _check(sha)
        return self._length(f"deleted/{sha}") is not None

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
        if self._length(key) is None:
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

    def _own_uploads(self, until: float | None = None) -> list[tuple[str, str]]:
        """Every unfinished multipart upload of a transfer's own copy in staging, as (name, upload
        id), for the open-time sweep alone: what a writer that never closed left on an S3 service,
        which the store's listing does not show. Only a key that is the staging prefix followed by
        a transfer's own name counts, and the listing is done by `until`, a `time.monotonic` value,
        where one is given. Nothing where the store names no S3 service, or where the service does
        not answer as expected, which is logged once, by the error's kind alone."""
        if self._calls is None:
            return []
        try:
            listed = self._calls.uploads(self._under, keep=lambda key: key.startswith(
                self._under) and _is_own(key[len(self._under):]), until=until)
        except Unanswered as e:
            log.warning("unfinished uploads were not listed (%s); the next open lists them again",
                        type(e).__name__)
            return []
        names = ((key[len(self._under):], upload_id) for key, upload_id in listed
                 if key.startswith(self._under))
        return sorted((name, upload_id) for name, upload_id in names if _is_own(name))

    def _end_upload(self, name: str, upload_id: str, until: float | None = None) -> bool:
        """Abort the unfinished upload `upload_id` of a transfer's own copy `name`, its parts with
        it, by `until` where one is given; True where the service took it. Never raises for the
        service's answer."""
        _check_own(name)
        if self._calls is None:
            return False
        try:
            self._calls.end(f"{self._under}{name}", upload_id, until)
        except Unanswered as e:
            log.warning("an unfinished upload was not ended (%s); the next open ends it",
                        type(e).__name__)
            return False
        return True
