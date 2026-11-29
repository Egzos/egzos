# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Blob store — content-addressed (sha256), with a staging prefix invisible to resolution (v0.3 §5)
and a place for deleted bytes that nothing reads (storage.md §4, v0.7 §AN).
Lives inside the store module on the Store/Vault seam (v0.5 §D, R5): no back-references into
nodes, resolver or items, so it moves to Vault whole at Phase 5.

Signed URLs are NOT minted here. Artifact download IS fetch: issuance passes Trust's capability
check (a3-store charter). Store only renders the `BlobGrant` Trust minted into its URL
(`grant_url`), and decides nothing (F5, storage.md §4).
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO
from urllib.parse import quote, urlencode

from egzos._ids import ulid
from egzos._types import BlobGrant, UploadAddress


class BlobStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        (self.root / "sha256").mkdir(parents=True, exist_ok=True)
        (self.root / "staging").mkdir(parents=True, exist_ok=True)
        (self.root / "deleted").mkdir(parents=True, exist_ok=True)
        # What a staged delete waits for (storage.md §3.6): the container hands it to its backend's
        # after-commit work, which re-checks that nothing holds the address; unwired, it runs now.
        self.defer: Callable[[str], object] = self._unstage

    @staticmethod
    def digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def put(self, data: bytes) -> str:
        sha = self.digest(data)
        path = self.root / "sha256" / sha
        # Dedup by construction; a file of another size at the address is no copy of these bytes.
        if not path.exists() or path.stat().st_size != len(data):
            self._whole(path, lambda tmp: tmp.write_bytes(data))
        return sha

    def stage(self, data: bytes) -> str:
        sha = self.digest(data)
        self._whole(self.root / "staging" / sha, lambda tmp: tmp.write_bytes(data))
        return sha

    def _whole(self, dst: Path, write: Callable[[Path], object]) -> None:
        """Write to a name of the write's own in staging, then rename it to `dst`, on the blob
        root's one filesystem: no reader, `promote` or `settle` meets a part-written file at an
        address, and bytes already there stay whole until the rename replaces them (storage.md
        §4). The copy reaches the disk before the rename, and the rename before the act goes on,
        so a power loss too leaves the address as it was or whole. A copy a crash leaves has a
        transfer's own name's form, which the open-time sweep deletes once it is an upload's hour
        old."""
        tmp = self.root / "staging" / ulid()
        try:
            write(tmp)
            _sync(tmp)
            os.replace(tmp, dst)
        except BaseException:
            tmp.unlink(missing_ok=True)
            raise
        _sync(dst.parent)

    def stage_as(self, name: str, data: bytes | bytearray) -> None:
        """Write `data` to `staging/<name>`, a transfer's own name that no address takes, before
        the write lock (rest.md §4.4 item 2a); one cut short leaves a copy its caller deletes."""
        _check_own(name)
        (self.root / "staging" / name).write_bytes(data)

    def settle(self, name: str, sha: str) -> None:
        """Move `staging/<name>` to its address `staging/<sha>` by a rename, so no reader and no
        `promote` sees it part-written, or delete it where bytes of its size are staged there: a
        file of another size is no copy of these bytes, and is replaced. A missing copy raises, and
        the step records nothing."""
        _check_own(name)
        _check(sha)
        src, dst = self.root / "staging" / name, self.root / "staging" / sha
        if dst.exists() and dst.stat().st_size == src.stat().st_size:
            src.unlink()
        else:
            os.replace(src, dst)

    def promote(self, sha: str) -> bool:
        """approve → the staged bytes are copied to the real store (v0.3 §5), and the staged copy
        deleted once the act commits (`defer`). True if staged bytes moved; False if nothing was
        staged there, missing and already promoted alike ([0.3 · 43]): the internal caller's to
        know, never an external surface's."""
        _check(sha)
        src = self.root / "staging" / sha
        if not src.exists():
            return False
        # A copy, never a rename of the staged file: a block that rolls back keeps it (§3.6).
        self._whole(self.root / "sha256" / sha, lambda tmp: shutil.copyfile(src, tmp))
        self.defer(sha)
        return True

    def get(self, sha: str) -> bytes | None:
        if not _is_digest(sha):
            return None  # never a path built from a value that is not a digest
        path = self.root / "sha256" / sha
        if not path.exists():
            return None
        data = path.read_bytes()
        return data if self.digest(data) == sha else None  # lost, never substituted (§4)

    def exists(self, sha: str) -> bool:
        if not _is_digest(sha):
            return False
        return (self.root / "sha256" / sha).exists()

    def _intact(self, sha: str) -> tuple[int, ...] | None:
        """What `get` answers about the promoted bytes at `sha`, there and hashing to it, read in
        pieces and kept by no one, as the file's `_mark` taken on the handle it read and unchanged
        through the read: for a removal's check before its block (storage.md §4) alone, never a
        reader's. None where they are not, or on any failure."""
        if not _is_digest(sha):
            return None  # never a path built from a value that is not a digest
        try:
            with open(self.root / "sha256" / sha, "rb") as f:
                seen = _marked(os.fstat(f.fileno()))
                return seen if _hashed(f) == sha and _marked(os.fstat(f.fileno())) == seen else None
        except Exception:
            return None

    def _mark(self, sha: str) -> tuple[int, ...] | None:
        """The file at `sha256/<sha>` as `_intact` marks it, so a removal's block sees that the
        bytes it checked before are the ones it copies; None where there is none."""
        try:
            return _marked(os.stat(self.root / "sha256" / sha)) if _is_digest(sha) else None
        except OSError:
            return None

    def discard(self, sha: str) -> bool:
        """Delete STAGED bytes, never promoted ones ([0.3 · 44]): an orphan's discard or a staged
        item's tombstone (rest.md §4.4). True if there were staged bytes to delete; the delete
        itself waits for the act's COMMIT (`defer`, storage.md §3.6)."""
        _check(sha)
        if not (self.root / "staging" / sha).exists():
            return False
        self.defer(sha)
        return True

    def set_aside(self, sha: str) -> bool:
        """Copy the promoted bytes at `sha` whole to `deleted/<sha>`, the place for deleted bytes,
        which `get` and `exists` never address (storage.md §4). A hard link where the root's
        filesystem has one, its integrity the store's; else a read that re-hashes, so bytes that
        do not hash count as missing. False where there are none, and nothing is written."""
        _check(sha)
        dst, tmp = self.root / "deleted" / sha, self.root / "staging" / ulid()
        try:
            os.link(self.root / "sha256" / sha, tmp)
        except OSError:
            data = self.get(sha)
            if data is None:
                return False
            self._whole(dst, lambda tmp: tmp.write_bytes(data))
            return True
        try:
            os.replace(tmp, dst)
        finally:
            tmp.unlink(missing_ok=True)  # a rename onto a link of the same file leaves its source
        _sync(dst.parent)
        return True

    def purge(self, sha: str) -> bool:
        """Delete `deleted/<sha>` now, True if there was a copy; never `sha256/` or `staging/`."""
        _check(sha)
        path = self.root / "deleted" / sha
        if not path.exists():
            return False
        path.unlink(missing_ok=True)
        return True

    def _deleted_has(self, sha: str) -> bool:
        """Whether `deleted/<sha>` holds a copy, whole by `set_aside`'s construction: for the
        place's own code alone, never a reader's."""
        _check(sha)
        return (self.root / "deleted" / sha).exists()

    def _deleted_names(self) -> list[str]:
        """Every address in `deleted/`, for the place's pass alone (storage.md §4): the store's own
        listing, no `BlobStore` method and no reader's."""
        return sorted(p.name for p in (self.root / "deleted").iterdir() if _is_digest(p.name))

    def _restore(self, sha: str) -> bool:
        """Put the copy at `deleted/<sha>` back at its promoted address whole, only where it hashes
        to `sha`, replacing whatever there does not: repair, never the return of a removed file
        (storage.md §4). True only where `get` now answers with those bytes."""
        _check(sha)
        path = self.root / "deleted" / sha
        data = path.read_bytes() if path.exists() else None
        if data is None or self.digest(data) != sha:
            return False
        if self.get(sha) is None:
            self._whole(self.root / "sha256" / sha, lambda tmp: tmp.write_bytes(data))
        return self.get(sha) is not None

    def _unstage(self, sha: str) -> bool:
        """Delete the bytes staged at `sha` now, True if there were any: what `defer` runs."""
        _check(sha)
        path = self.root / "staging" / sha
        if not path.exists():
            return False
        path.unlink(missing_ok=True)
        return True

    def _unpromote(self, sha: str) -> None:
        """Delete the copy at the promoted address `sha` now: only for one a failed write left
        there that no item names (rest.md §4.7), or one whose bytes a removal set aside and that
        nothing holds (storage.md §4), never a `BlobStore` method."""
        _check(sha)
        (self.root / "sha256" / sha).unlink(missing_ok=True)

    def _staged_names(self) -> list[str]:
        """Every address staged here, for the open-time sweep alone (storage.md §4): the store's
        own listing, no `BlobStore` method and no reader's."""
        return sorted(p.name for p in (self.root / "staging").iterdir() if _is_digest(p.name))

    def _drop(self, name: str) -> None:
        """Delete a transfer's own copy now, if there is one; never an address."""
        _check_own(name)
        (self.root / "staging" / name).unlink(missing_ok=True)

    def _own_names(self) -> list[str]:
        """Every transfer's own name in staging, for the open-time sweep alone."""
        return sorted(p.name for p in (self.root / "staging").iterdir() if _is_own(p.name))


#: rest.md §6: a grant's fields in its URL's query, in this order; `sha256` is the path's.
GRANT_QUERY = ("item", "token", "expires_at", "sig")


def grant_url(grant: BlobGrant) -> str:
    """rest.md §6's URL for a grant, its four other fields in the query, each value encoded."""
    query = urlencode([(k, grant[k]) for k in GRANT_QUERY], safe=":")
    return f"/v1/blobs/{grant['sha256']}?{query}"


#: rest.md §4.4 item 2a: an upload address's fields in its URL's query, in this order; `upload` is
#: the path's, and `use` is signed and never written.
ADDRESS_QUERY = ("opener", "size", "sha256", "expires_at", "sig")


def put_url(origin: str, address: UploadAddress) -> str:
    """Item 2a's `put_url` on the container's public origin, its other fields in the query, each
    value encoded."""
    query = urlencode([(k, address[k]) for k in ADDRESS_QUERY], safe=":")
    return f"{origin.rstrip('/')}/v1/uploads/{quote(address['upload'], safe='')}?{query}"


_DIGEST = re.compile(r"[0-9a-f]{64}")
#: How much of a file `_hashed` holds at once.
PIECE = 1 << 20


def _marked(st: os.stat_result) -> tuple[int, ...]:
    """A file as it stands: which one it is, its size, when its bytes last changed and when the
    file last changed, which no one can set back."""
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _hashed(f: BinaryIO) -> str:
    """The sha256 of what `f` reads, a `PIECE` at a time."""
    h = hashlib.sha256()
    while piece := f.read(PIECE):
        h.update(piece)
    return h.hexdigest()


def _sync(path: Path) -> None:
    """Flush a file's bytes, or a directory's names, to the disk."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _is_digest(sha: object) -> bool:
    """A blob name is a lowercase sha256 hex digest and nothing else, so no caller-supplied value
    can become a path component (`..`, `/`, a drive) under the store's root."""
    return isinstance(sha, str) and _DIGEST.fullmatch(sha) is not None


def _check(sha: object) -> None:
    if not _is_digest(sha):
        raise ValueError("not a sha256 digest")


#: A transfer's own name in staging: a ULID, Crockford base32 in capitals, which no lowercase hex
#: digest can be, so no address takes it (rest.md §4.4 item 2a); its first character is 0 to 7, as
#: a 48-bit time's is.
_OWN = re.compile(r"[0-7][0-9A-HJKMNP-TV-Z]{25}")


def _is_own(name: object) -> bool:
    return isinstance(name, str) and _OWN.fullmatch(name) is not None


def _check_own(name: object) -> None:
    if not _is_own(name):
        raise ValueError("not a transfer's own name")
