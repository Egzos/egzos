# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Principals and tokens, skeleton edition (v0.4 §5, v0.3 §5). Bearer tokens cannot prove a human;
tokens carry `principal: interactive | client`. Human-only acts demand the interactive principal
AND the step-up tap (`egzos.authz.presence`): the token says who may act, the tap that a person
is present and decided.

The OS keychain is stood in for by a mode-0600 file under the container home. Machine clients
never touch it; they receive their own client tokens.
"""

from __future__ import annotations

import contextlib
import json
import os
import secrets
from pathlib import Path

from egzos._ids import ulid
from egzos.authz.values import digest as _hash
from egzos.authz.values import same
from egzos.backends.base import Backend
from egzos.ledger import Ledger
from egzos.model import ROLE_BUNDLES, TOKEN_PRINCIPALS, Token, now_iso


class AuthError(Exception):
    pass


PREFIX = "egz_"


def new_secret(token_id: str) -> str:
    """The bearer value: `egz_<id>_<256 random bits>`. The id half finds the record; only the
    sha256 of the whole value is stored, so the database and the audit chain never hold it."""
    return f"{PREFIX}{token_id}_{secrets.token_urlsafe(32)}"


def token_id_of(value: str) -> str | None:
    """The public id inside a bearer value, or None when the value is not one."""
    if not value.startswith(PREFIX) or "\0" in value:  # no id holds U+0000 (storage.md §3.7)
        return None
    rest = value[len(PREFIX):]
    tid, sep, _ = rest.partition("_")
    return tid if sep and len(tid) == 26 else None


def home_secret(path: Path, size: int = 32) -> bytes:
    """A per-container secret in the home (the throttle's, the grant key): what the file holds,
    created at first need as `size` bytes from `secrets`, 0600. It is written whole to a private
    file and linked into place, first writer wins, so no reader ever sees half a key."""
    try:
        return path.read_bytes()
    except FileNotFoundError:
        pass
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(secrets.token_bytes(size))
            fh.flush()
            os.fsync(fh.fileno())
        with contextlib.suppress(FileExistsError):
            os.link(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
    return path.read_bytes()


def replace_home_secret(path: Path, size: int = 32) -> None:
    """A new per-container secret in the place of the home's one (rest.md §6, the grant key's
    rotation): `size` bytes from `secrets`, 0600, written whole to a private file and renamed over
    the old one, so a reader holds the old key or the new one and never half of either. The
    home's own record of the name is flushed before this returns, so what the caller writes next
    is never ahead of the key on the disk."""
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(8)}")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as fh:
            fh.write(secrets.token_bytes(size))
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    finally:
        with contextlib.suppress(FileNotFoundError):
            os.unlink(tmp)
    home = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(home)
    finally:
        os.close(home)


class Auth:
    def __init__(self, home: Path, backend: Backend, ledger: Ledger):
        self.home = Path(home)
        self.backend = backend
        self.ledger = ledger
        self.keychain = self.home / "keychain.json"

    def mint(
        self,
        *,
        principal: str,
        owner: str,
        client: str,
        role: str,
        scopes: list[str],
        actor: str,
        by_principal: str,
    ) -> Token:
        if by_principal != "interactive":
            # Minting is the owner's act: a client principal never widens itself (or anyone).
            raise AuthError("minting a token is the owner's act")
        if role not in ROLE_BUNDLES:
            raise AuthError(f"unknown role {role!r}")
        if principal not in TOKEN_PRINCIPALS:
            # `none` is an audit-only principal (events.md §2): no token is ever minted for it.
            raise AuthError(f"unknown token principal {principal!r}")
        token = Token(
            id=ulid(),
            principal=principal,
            owner=owner,
            client=client,
            capabilities=sorted(ROLE_BUNDLES[role]),
            scopes=scopes,
        )
        secret = new_secret(token.id)
        token.secret_hash = _hash(secret)
        with self.backend.atomic():  # the token and its entry, together (GHSA-2478-6jv5-83ff)
            self.backend.put_token(token)
            self.ledger.append(
                "token.mint",
                actor=actor,
                principal=by_principal,
                subject=token.id,
                token_principal=principal,
                client=client,
                role=role,
                scopes=scopes,
            )
        token.secret = secret
        return token

    def revoke(self, token_id: str, *, actor: str, principal: str) -> bool:
        """`token rm`. `True` when the token is revoked, whether by this call or before it; an
        already-revoked token is not revoked twice and gets no second `token.revoke`
        (authorization-server.md §9.2, as `authz.revoke`). The event carries no `family_id`:
        `Backend` has no family read yet (#242). The read, the check, the write and the entry are
        one `atomic()` block, which holds the write lock from before the read (storage.md §3.6;
        GHSA-m955-fr24-frwq)."""
        with self.backend.atomic():
            token = self.backend.get_token(token_id)
            if not token:
                return False
            if token.revoked:
                return True
            token.revoked = True
            self.backend.put_token(token)
            self.ledger.append("token.revoke", actor=actor, principal=principal, subject=token.id)
        return True

    # -- keychain stand-in -------------------------------------------------------------
    def keychain_store(self, token: Token) -> None:
        if not token.secret:
            raise AuthError("only a freshly minted token can be stored; its value is not kept")
        fd = os.open(self.keychain, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as fh:
            fh.write(json.dumps({"token": token.secret, "stored_at": now_iso()}))
        os.chmod(self.keychain, 0o600)

    def interactive_token(self) -> Token | None:
        """The owner's interactive token: `EGZOS_TOKEN` when set, else the keychain `init` wrote."""
        env = os.environ.get("EGZOS_TOKEN")
        if env:
            return self.use(env)
        if not self.keychain.exists():
            return None
        return self.use(json.loads(self.keychain.read_text())["token"])

    def use(self, value: str) -> Token | None:
        """The token a bearer value proves, or None. Every failure looks the same to the caller.
        The read, the check and the `last_used` write are one `atomic()` block, which holds the
        write lock from before the read (storage.md §3.6; GHSA-m955-fr24-frwq)."""
        tid = token_id_of(value or "")
        if not tid:
            return None
        with self.backend.atomic():
            token = self.backend.get_token(tid)
            if not token or not token.live or not token.secret_hash:
                return None
            if not same(_hash(value), token.secret_hash):
                return None
            token.last_used = now_iso()
            self.backend.put_token(token)
        return token
