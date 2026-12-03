# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
The container — the user's home (v0.4 §1). One process-local assembly of backend, ledger, nodes,
store, blobs and auth rooted at EGZOS_HOME (default ~/.egzos). The container is the availability
boundary (v0.4 §16): nothing else can serve what it can't.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import threading
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import Any

from egzos._types import CONTAINER_CONFIG_DEFAULTS, CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY
from egzos.auth import Auth, home_secret, replace_home_secret
from egzos.binding import HomeBinding, HomeBindingError
from egzos.confirm import Confirm
from egzos.identity import (
    SETTABLE_KEYS,
    ConfigError,
    GrantToken,
    Identity,
    node_ancestors,
    validate,
)
from egzos.ledger import Ledger
from egzos.model import Token
from egzos.resolver import Resolver
from egzos.serving import readable
from egzos.store import NodeService, Store, deleted
from egzos.store.blobs import _is_digest
from egzos.store.find import shown
from egzos.store.uploads import Uploads
from egzos.trust import GRANT_KEY_BYTES, GRANT_KEY_FILE, TrustEngine

OWNER = "self"
log = logging.getLogger(__name__)
#: storage.md §4: while a door runs, the pass for deleted bytes runs this often, so at least daily.
PASS_EVERY_SECONDS = 12 * 60 * 60
#: and wakes this often to read the wall clock, which counts the time a machine sleeps.
PASS_LOOKS_EVERY_SECONDS = 10 * 60
#: The longest the pass rests between two records: after each it hands the loop back for as long
#: as the record held it, up to this, so the door's own requests take at least half the loop.
PASS_REST_SECONDS = 1.0

__all__ = ["OWNER", "Container", "HomeBindingError", "default_home", "passing"]


def _step_up_window(c: Container) -> int:
    from egzos.authz.presence import window_seconds

    return window_seconds(c)


def default_home() -> Path:
    return Path(os.environ.get("EGZOS_HOME", Path.home() / ".egzos"))


class Container:
    def __init__(self, home: Path | None = None):
        self.home = Path(home or default_home())
        # The database holds the chain, every item and the token hashes: the owner's only. Created
        # 0700 (no window at the umask's mode), then pinned 0700 if it already existed.
        self.home.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.home, 0o700)
        # storage.md §3.7: the database EGZOS_DATABASE_URL names, else the home's own egzos.db,
        # and the object store the EGZOS_BLOBS_S3_* variables name, else the home's blobs/ (§4).
        # The home's binding is checked here, before anything is built that could serve.
        self.binding = HomeBinding(self.home)
        self.backend, self.blobs = self.binding.open()
        self._closed = False
        self.ledger = Ledger(self.backend)
        self.nodes = NodeService(self.backend, self.ledger)
        self.store = Store(self.backend, self.ledger, self.nodes, self.blobs)
        self.auth = Auth(self.home, self.backend, self.ledger)
        self.trust = TrustEngine(self.backend, self.ledger, self.nodes)
        self.resolver = Resolver(self.backend, self.ledger, self.nodes, self.trust)
        self.store.covers = self.trust.covers
        self.store.covered = self.trust.covered
        self.store.shown = lambda token, item, node: shown(self, token, item, node)
        self.nodes.covers = self.trust.covers
        self.nodes.covered = self.trust.covered
        self.store.covers_now = self.nodes.covers_now = self.trust.covers_now
        self.identity = Identity(
            self.backend,
            self.ledger,
            self.config_value,
            ancestors=node_ancestors(self.backend.get_node, self.nodes.ancestors),
            atomic=self.backend.atomic,
        )
        self.trust.principals = self.identity.audience_tokens
        self.trust.refresh = self._refresh
        self.trust.promote_blob = lambda sha: _is_digest(sha) and self.blobs.promote(sha)
        self.trust.blob_exists = self.blobs.exists
        # rest.md §6: the grant key, made at first need in the home, never a config key or a row;
        # whom a grant names, as they stand now, an id no record holds any more as a revoked
        # stand-in, so a refusal is still attributed to it; and what is shown.
        self.trust.grant_key = lambda: home_secret(self.home / GRANT_KEY_FILE, GRANT_KEY_BYTES)
        self.trust.new_grant_key = lambda: replace_home_secret(
            self.home / GRANT_KEY_FILE, GRANT_KEY_BYTES)
        self.trust.named = lambda tid: (
            self.identity.named(tid) or self.backend.get_token(tid)
            or Token(id=tid, principal="client", owner=tid, client="", capabilities=[],
                     scopes=[], revoked=True))
        self.trust.shown = self.store.shown
        self.uploads = Uploads(self.backend, self.ledger, self.blobs, self.store)
        # rest.md §4.4: a file's name is held against the files its writer is shown.
        self.store.read = lambda token, item, node: readable(self, token, item, node)
        self.store.held, self.store.replaced = self.uploads.held, self.uploads.replaced
        # v0.7 §AV: a move's and a copy's name held to the same rule, in the engine.
        self.trust.held, self.trust.replaced = self.uploads.held, self.uploads.replaced
        self.trust.numbered = self.store.numbered
        self.trust.kept = self.uploads._place  # one gate for keep, at the save and in Trust
        self.store.staged = lambda item: self.trust.kept() and self.trust._staged(item)
        # storage.md §3.6: a staged delete waits for its act's COMMIT, then re-checks the address.
        self.blobs.defer = lambda sha: self.backend.after_commit(lambda: self.uploads.release(sha))
        self.confirm = Confirm(
            self.backend, self.ledger, self.config_value,
            window_seconds=lambda: _step_up_window(self), salt=self._salt,
        )
        self._passing = threading.Lock()  # one pass for deleted bytes at a time here
        self._waker: Callable[[], None] | None = None  # set while a door's `passing` runs
        self._sweep()
        self._deleted()

    def _sweep(self) -> None:
        """storage.md §3.6, §4: at open, under the lock, staged bytes nothing holds are deleted
        (`Uploads.sweep`), with the transfers' own copies and unfinished uploads no transfer can
        record any more. How many is the operator's log's, never the chain's; a sweep that cannot
        run, the lock busy or the store unreachable, leaves them to the next open."""
        try:
            log.debug("the open-time sweep cleared %d (staged addresses nothing holds, transfers' "
                      "own copies, unfinished uploads it ended)", self.uploads.sweep())
        except Exception as e:
            log.warning("the open-time sweep did not run (%s)", type(e).__name__)

    def _deleted(self) -> None:
        """storage.md §4: at open, after the sweep, the pass for deleted bytes, whole."""
        for _ in self.passes():
            pass

    def passes(self) -> Iterator[None]:
        """The pass for deleted bytes (`deleted.steps`), under the lock a record at a time, at open
        and on a door's turn (`passing`). One container runs one pass at a time: a pass asked
        while another runs here does nothing. One that cannot run, its lists unread, or that
        raises, is logged by its kind and leaves its records to the next pass."""
        if not self._passing.acquire(blocking=False):
            return
        try:
            yield from deleted.steps(self.backend, self.blobs, self.ledger)
        except Exception as e:
            log.warning("the pass for deleted bytes did not run (%s)", type(e).__name__)
        finally:
            self._passing.release()

    def wake(self) -> None:
        """Ask the door's pass for deleted bytes to run now (`passing`), as a removal does once it
        has committed files for the pass to copy (storage.md §4). Where no door's pass runs here
        it does nothing, and the pass at the next open does the work."""
        if self._waker is not None:
            with contextlib.suppress(RuntimeError):  # a door that is ending has no loop to wake
                self._waker()

    def _salt(self) -> str:
        """Per container and fixed for its life: the personal root's id. With no root there is
        no salt, and no handle is handed out (a1r on #290)."""
        root = self.nodes.user_root()
        if root is None:
            raise RuntimeError("this container is not initialised")
        return root.id

    def _refresh(self, token: Token) -> Token | None:
        """The caller as it stands now: a minted token re-read, a grant re-derived (§4)."""
        if isinstance(token, GrantToken):
            return self.identity.refresh(token)
        return self.backend.get_token(token.id)

    # -- the container-config object (container.md §8) ------------------------------------------
    def config_value(self, key: str, stored: dict[str, Any] | None = None) -> Any:
        """The value of a wire key as set, or its default. Absence is tested by absence, never by
        truthiness (`CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY`): an empty string set is a value.
        `stored` is a read of the config already made (`settings`); without it the store is read."""
        stored = self.backend.get_config() if stored is None else stored
        if key in stored:
            return stored[key]
        return CONTAINER_CONFIG_DEFAULTS[CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY[key]]  # type: ignore[literal-required]

    def settings(self) -> Callable[[str], Any]:
        """`config_value` over one read of the config, made at the first key asked: what one
        request's door reads (rest.md §2), held by it alone and never past that request, so a
        setting changed since is read by the next request."""
        held: list[dict[str, Any]] = []

        def value(key: str) -> Any:
            if not held:
                held.append(self.backend.get_config())
            return self.config_value(key, held[0])
        return value

    def set_config(self, key: str, value: Any, *, token: Token) -> Any:
        """Set a key: an `admin` act over the whole container, from a person (§8), recorded by
        `config.set` with the value as it then stands. Only the keys code here reads are settable;
        the rest are still the constants they always were, and setting one would be a lie."""
        if token.principal != "interactive" or not token.has("admin") or "*" not in token.scopes:
            raise PermissionError("changing the container's config is an admin's act")
        if key not in SETTABLE_KEYS:
            raise ConfigError(f"{key}: not a key this container sets")
        value = validate(key, value)
        with self.backend.atomic():
            self.backend.put_config(key, value)
            self.ledger.append(
                "config.set", actor=token.owner, principal=token.principal, key=key, value=value
            )
        return value

    @property
    def initialized(self) -> bool:
        return self.backend.find_root("user") is not None

    def init(self) -> Token:
        """Create the roots and the owner's interactive token; put it in the keychain stand-in.
        It is the only step that mints the owner's token; people sign in through the container's
        identity provider instead (identity.md §3).

        The check and the creation are one transaction (#136): BEGIN IMMEDIATE takes the write
        lock first, so a second `init` racing this one waits, then finds the container
        initialized, and never mints a second owner or a second set of roots.

        On a named database this block is the home's make (storage.md §3.7): it finds the chain
        empty and appends its first entry, or stops, and the binding is written once it commits."""
        with self.backend.atomic():
            making = self.binding.making(self.backend)
            token = self._init_locked()
        if making:
            self.binding.made(self.backend)
        return token

    def close(self) -> None:
        """A clean close: a bound home records the newest entry it has seen (storage.md §3.7),
        and the connection is let go. A second call does nothing."""
        if self._closed:
            return
        self._closed = True
        self.binding.record(self.backend)
        self.backend.close()

    def _init_locked(self) -> Token:
        if self.initialized:
            token = self.auth.interactive_token()
            if token and token.principal == "interactive":
                return token
            if token:
                raise PermissionError(
                    "this container is already initialized and the token presented is a client "
                    "principal's; init answers only for the owner"
                )
            # Never mint a second owner, and never overwrite the keychain, because a token did
            # not resolve: that is exactly what a wrong or revoked EGZOS_TOKEN looks like.
            raise PermissionError(
                "this container is already initialized and the token presented does not resolve; "
                "unset EGZOS_TOKEN or restore the keychain — init will not mint a new owner"
            )
        self.ledger.append(
            "container.init", actor=OWNER, principal="interactive", home=str(self.home)
        )
        self.nodes.ensure_roots(actor=OWNER, principal="interactive")
        token = self.auth.mint(
            principal="interactive",
            owner=OWNER,
            client="cli",
            role="admin",
            scopes=["*"],
            actor=OWNER,
            by_principal="interactive",
        )
        # Inside the lock, so a racing init that waits on it finds the keychain already written.
        self.auth.keychain_store(token)
        return token

    def require_token(self) -> Token:
        token = self.auth.interactive_token()
        if not token:
            raise PermissionError(
                "no token — run `egzoscore init`"
            )
        return token


@contextlib.asynccontextmanager
async def passing(c: Container, *, sleep: Callable[[float], Awaitable[Any]] | None = None,
                  clock: Callable[[], float] | None = None) -> AsyncIterator[None]:
    """storage.md §4: while a door runs, the pass for deleted bytes once `PASS_EVERY_SECONDS` have
    gone by on the wall clock since the door began or its last pass, a machine's sleep counted, and
    at once when the container is woken (`Container.wake`), on the door's own event loop and so on
    its one backend connection, as a task apart from any other the door runs. It hands the loop back
    after each record's blocks, never inside one, so a pass holds the door's other work up for one
    record at most, and rests as long as that record took, up to `PASS_REST_SECONDS`, before the
    next; a wake while a pass runs runs another after it; a pass that fails is logged and
    runs again at the next turn. When the door ends the task is cancelled there, between records."""
    nap, now = sleep or asyncio.sleep, clock or time.time
    woken = asyncio.Event()

    async def wait() -> None:
        napping = asyncio.ensure_future(nap(min(PASS_LOOKS_EVERY_SECONDS, PASS_EVERY_SECONDS)))
        waking = asyncio.ensure_future(woken.wait())
        try:
            await asyncio.wait({napping, waking}, return_when=asyncio.FIRST_COMPLETED)
        finally:
            napping.cancel()
            waking.cancel()

    async def turns() -> None:
        last = now()
        while True:
            if not woken.is_set():
                await wait()
            if woken.is_set():
                woken.clear()  # before the pass reads its lists, so a later wake runs another
            elif 0 <= now() - last < PASS_EVERY_SECONDS:  # a clock set back past `last` runs now
                continue
            else:
                last = now()
            records = c.passes()
            try:
                began = time.perf_counter()
                for _ in records:
                    # as long again as the record took, so the door's other work runs between
                    took = time.perf_counter() - began
                    await asyncio.sleep(min(max(took, 0.0), PASS_REST_SECONDS))
                    began = time.perf_counter()
            finally:
                records.close()

    loop = asyncio.get_running_loop()
    c._waker = lambda: loop.call_soon_threadsafe(woken.set)  # from any thread the door runs on
    task = asyncio.create_task(turns())
    try:
        yield
    finally:
        c._waker = None
        task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await task
