# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Blob store — content-addressed (sha256), with a staging prefix invisible to resolution (v0.3 §5).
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
from collections.abc import Callable
from pathlib import Path
from urllib.parse import quote, urlencode

from egzos._types import BlobGrant, UploadAddress


class BlobStore:
    def __init__(self, root: Path):
        self.root = Path(root)
        (self.root / "sha256").mkdir(parents=True, exist_ok=True)
        (self.root / "staging").mkdir(parents=True, exist_ok=True)
        # What a staged delete waits for (storage.md §3.6): the container hands it to its backend's
        # after-commit work, which re-checks that nothing holds the address; unwired, it runs now.
        self.defer: Callable[[str], object] = self._unstage

    @staticmethod
    def digest(data: bytes) -> str:
        return hashlib.sha256(data).hexdigest()

    def put(self, data: bytes) -> str:
        sha = self.digest(data)
        path = self.root / "sha256" / sha
        if not path.exists():  # dedup by construction
            path.write_bytes(data)
        return sha

    def stage(self, data: bytes) -> str:
        sha = self.digest(data)
        (self.root / "staging" / sha).write_bytes(data)
        return sha

    def stage_as(self, name: str, data: bytes | bytearray) -> None:
        """Write `data` to `staging/<name>`, a transfer's own name that no address takes, before
        the write lock (rest.md §4.4 item 2a); one cut short leaves a copy its caller deletes."""
        _check_own(name)
        (self.root / "staging" / name).write_bytes(data)

    def settle(self, name: str, sha: str) -> None:
        """Move `staging/<name>` to its address `staging/<sha>` by a rename, so no reader and no
        `promote` sees it part-written, or delete it where bytes are staged there. A missing copy
        raises, and the step records nothing."""
        _check_own(name)
        _check(sha)
        src, dst = self.root / "staging" / name, self.root / "staging" / sha
        if dst.exists():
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
        # A copy, never a rename: a block that rolls back keeps the staged one (storage.md §3.6).
        (self.root / "sha256" / sha).write_bytes(src.read_bytes())
        self.defer(sha)
        return True

    def get(self, sha: str) -> bytes | None:
        if not _is_digest(sha):
            return None  # never a path built from a value that is not a digest
        path = self.root / "sha256" / sha
        return path.read_bytes() if path.exists() else None

    def exists(self, sha: str) -> bool:
        if not _is_digest(sha):
            return False
        return (self.root / "sha256" / sha).exists()

    def discard(self, sha: str) -> bool:
        """Delete STAGED bytes, never promoted ones ([0.3 · 44]): an orphan's discard or a staged
        item's tombstone (rest.md §4.4). True if there were staged bytes to delete; the delete
        itself waits for the act's COMMIT (`defer`, storage.md §3.6)."""
        _check(sha)
        if not (self.root / "staging" / sha).exists():
            return False
        self.defer(sha)
        return True

    def _unstage(self, sha: str) -> bool:
        """Delete the bytes staged at `sha` now, True if there were any: what `defer` runs."""
        _check(sha)
        path = self.root / "staging" / sha
        if not path.exists():
            return False
        path.unlink(missing_ok=True)
        return True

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


def _is_digest(sha: object) -> bool:
    """A blob name is a lowercase sha256 hex digest and nothing else, so no caller-supplied value
    can become a path component (`..`, `/`, a drive) under the store's root."""
    return isinstance(sha, str) and _DIGEST.fullmatch(sha) is not None


def _check(sha: object) -> None:
    if not _is_digest(sha):
        raise ValueError("not a sha256 digest")


#: A transfer's own name in staging: a ULID, Crockford base32 in capitals, which no lowercase hex
#: digest can be, so no address takes it (rest.md §4.4 item 2a).
_OWN = re.compile(r"[0-9A-HJKMNP-TV-Z]{26}")


def _is_own(name: object) -> bool:
    return isinstance(name, str) and _OWN.fullmatch(name) is not None


def _check_own(name: object) -> None:
    if not _is_own(name):
        raise ValueError("not a transfer's own name")
