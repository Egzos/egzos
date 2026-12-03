# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
The REST door's routes (spec/contracts/rest.md §1–§4.1): who may call, the one refusal, CORS for
the browser origins, and the reads and writes that need no confirm.

Every request passes the door in one order: CORS preflight, the throttle (§2 item 7), the credential
(a container `Token` or a provider token, `identity.md` §3), then the route. Every answer is JSON
under the same three headers, and every refusal that turns on what exists or what the token may do
is §3's one `404`, byte for byte. Nothing here renders an item: a body is a JSON string, and data.

The acts the confirm gates (§4.2) — a move or copy that widens an audience, and approve, deny and
promote — answer in two legs on one route: the first issues a challenge and says who would newly
see the item, the second spends it with a proof, and the act lands in the same transaction. An
artifact arrives through an upload (§4.4): open, bytes, item, and leaves through a `BlobGrant`
(§6): `GET /v1/fetch` and `GET /v1/items/{id}` carry one beside an artifact whose bytes do not ride
inline, and `GET /v1/blobs/{sha256}` redeems it, by the descriptor alone, never a bearer. A `PUT`
to an upload with no `Authorization` header and an address's parameters is an address (§4.4 item
2a), read with no bearer; its checks run, and its bytes are then read as a bearer's are. An admin
lists the grants, grants access with the confirm, and ends one (§4.3), with the confirm where it is
someone else's. A person lists the agents serving them, registers one with the confirm, ends one,
and reads what one did for them (§4.3): an admin ends one serving someone else with the confirm.
A person registers a terminal of theirs with the confirm, lists their terminals, live or ended,
ends one and reads what was done through it, as for an agent (§4.3); each family of routes reads
its own kind only. A terminal's token is its person, but it gives no one access and concludes no
confirm: the routes that give access refuse it before any leg (§4.3).

MCP over Streamable HTTP (identity.md §7) is `POST /mcp`, past the same credential and throttle:
its `401` alone names the protected-resource metadata, which is served to anyone, unthrottled.

A person tombstones an item (§4): at once, or with the confirm where a person promoted it; never an
agent.
"""

from __future__ import annotations

import asyncio
import calendar
import contextlib
import json
import logging
import re
import time
import traceback
from collections.abc import AsyncIterator, Awaitable, Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from fastapi import FastAPI, Request
from starlette.responses import Response, StreamingResponse

from egzos._ids import is_ulid
from egzos._term import REF_MAX, traced
from egzos._types import StorageAway, StorageBusy
from egzos.api import addresses
from egzos.api.blobs import PULL_HEADERS, Granted, Unsent, pulled, redeeming
from egzos.api.throttle import Throttle, throttle_key
from egzos.backends.base import malformed
from egzos.confirm import (
    CREDENTIAL_NAME_MAX,
    REMOVE_REASONS,
    item_binding,
    person_of,
    terminal_of,
)
from egzos.container import Container, passing
from egzos.identity import (
    GrantToken,
    LastAdmin,
    TooManyAgents,
    TooManyTerminals,
    admin_over_all,
    display_name,
    principal_id,
    provider_id,
)
from egzos.ledger import attributed
from egzos.mcp.http import StreamableHttp
from egzos.model import CONTAINER_TYPES, KINDS, ContextItem, Node, Token
from egzos.places import REMOVABLE, Unremoved, children, place, remove_all, survey, tree
from egzos.places import move as move_thread
from egzos.places import remove as remove_node
from egzos.places import rename as rename_node
from egzos.renames import rename as rename_one
from egzos.serving import FEATURES as FEATURES  # the words §4.6 names, read here too
from egzos.serving import limits as limits_of
from egzos.serving import readable, without_lossy_inline
from egzos.store.blobs import _HASH, ADDRESS_QUERY, PIECE, grant_url
from egzos.store.find import QueryError, find, parse
from egzos.store.items import BODY_KINDS, FileNameTaken, StoreError
from egzos.store.nodes import (
    AmbiguousRef,
    NameTaken,
    StructureError,
    valid_filename,
    valid_name,
)
from egzos.store.uploads import (
    LEASE_SECONDS,
    Admission,
    Receiving,
    Staged,
    TooManyBytes,
    TooManyUploads,
    issue,
    valid_open,
)
from egzos.store.uploads import person_of as opener_of
from egzos.trust import ApproveNameTaken, HumanOnly, TrustError

log = logging.getLogger(__name__)

#: §3: the four lines every answer of this door carries (Content-Type is the response's own).
HEADERS = {"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"}
METHODS = "GET, POST, PUT, PATCH, DELETE"
#: identity.md §6: the same CORS headers on every answer to an allowed origin, whatever it is.
CORS_ALLOW_HEADERS = "Authorization, Content-Type"
#: A request body larger than this is not one this door reads (the upload route has its own).
BODY_MAX_BYTES = 256 * 1024
#: How often the door closes throttle windows (§2 item 7's release and tally).
CLOSE_EVERY_SECONDS = 15
#: §4.4 item 2: the longest one receive of an upload's body waits before its cut-off is checked.
RECEIVE_WAIT_SECONDS = 1.0
#: §4.4 item 2a: the door's own workers that hash and write upload bodies before the lock.
STAGE_WORKERS = 2

_CREATABLE = tuple(t for t in CONTAINER_TYPES if t not in ("inbox", "global", "uxo"))
#: §4.4: what `GET /v1/pending` says of an orphaned upload, beside its id.
ORPHAN_KEYS = ("name", "size", "sha256", "scope", "opened_at")
#: identity.md §7: MCP's endpoint, and where its protected-resource metadata (RFC 9728) lives.
MCP_PATH = "/mcp"
METADATA_PATH = "/.well-known/oauth-protected-resource"
#: rest.md §6: a route no bearer is read on, for GET only.
PULL_PATH = re.compile(r"/v1/blobs/[^/]+")
#: §4.4 item 2a: the path an upload's address names, read with no bearer on a PUT that carries no
#: `Authorization` header and any of the address's parameters.
ADDRESS_PATH = re.compile(r"/v1/uploads/[^/]+")


def pending_body(c: Container, token: Token) -> dict[str, list[dict[str, Any]]]:
    """`GET /v1/pending`'s body for `token` (§4.1 item 9), which `egzoscore trust pending` shows
    too: the unverified items in places it covers, the proposals it decides over, the orphaned
    uploads it may see, and the files staged past retention; the rest is absent, with no count."""
    queue = c.trust.pending()
    # §4.4: an artifact still staged past the retention days is asked about under `staged`,
    # instead of under `items`, until a person promotes or tombstones it.
    days = c.config_value("blobs.staging_retention_days")
    cutoff = c.uploads.clock() - days * 86400
    waiting = c.uploads.staged_items()
    items, staged = [], []
    for i in queue["items"]:
        n = c.backend.get_node(i.scope)
        if n is not None and i.status == "unverified" and c.trust.covers(token, n):
            created = calendar.timegm(time.strptime(i.lifecycle["created_at"],
                                                    "%Y-%m-%dT%H:%M:%SZ"))
            old = i.id in waiting and created <= cutoff
            (staged if old else items).append(without_lossy_inline(i.to_dict()))
    proposals = [p for p in queue["proposals"] if c.trust.decides_over(token, p)]
    # §4.5: each proposal's paths as its ids stand now, never the ones it was parked with.
    wire = [{("from" if k == "from_" else k): v for k, v in c.trust.proposal_now(p).items()}
            for p in proposals]
    orphans = c.uploads.orphans(token, admin=token.has("admin") and "*" in token.scopes)
    uploads = [{"upload": r["id"], **{k: r[k] for k in ORPHAN_KEYS}} for r in orphans]
    return {"items": items, "proposals": wire, "uploads": uploads, "staged": staged}


def pending_read(body: dict[str, list[dict[str, Any]]]) -> dict[str, list[str]]:
    """What a read of `pending_body` names on the chain: the id of each thing it showed."""
    return {"items": [i["id"] for i in body["items"]],
            "staged": [i["id"] for i in body["staged"]],
            "uploads": [u["upload"] for u in body["uploads"]],
            "proposals": [p["id"] for p in body["proposals"]]}


def _json(status: int, payload: Any, extra: dict[str, str] | None = None) -> Response:
    body = json.dumps(payload, ensure_ascii=True, separators=(",", ":")).encode()
    return Response(body, status_code=status, media_type="application/json",
                    headers={**HEADERS, **(extra or {})})


def refusal() -> Response:
    """§3's one refusal: absent, uncovered, lacking the capability, unserved, undeclared."""
    return _json(404, {"error": "not_found"})


def unauthorized(metadata: str | None = None) -> Response:
    """§2 item 5: every unauthenticated case, byte-identical. At `/mcp` the challenge names the
    protected-resource metadata (identity.md §7); on `/v1/` it carries no parameter."""
    challenge = f'Bearer resource_metadata="{metadata}"' if metadata else "Bearer"
    return _json(401, {"error": "unauthorized"}, {"WWW-Authenticate": challenge})


def invalid(field: str | None = None) -> Response:
    """§3: a request that fails on a fact identical for every container. `field`, on the one
    route that names it (§4.3's `POST /v1/grants`), is the body field at fault."""
    return _json(400, {"error": "invalid_request"} | ({"field": field} if field else {}))


def busy() -> Response:
    """§3: the store raised `StorageBusy`, so nothing was written; it names nothing requested."""
    return _json(503, {"error": "busy"}, {"Retry-After": "1"})


def ambiguous(paths: list[str]) -> Response:
    return _json(409, {"error": "ambiguous", "matches": sorted(paths)})


class Invalid(Exception):
    """The request's shape is wrong: answered `400` before any lookup."""


class InvalidField(Invalid):
    """`Invalid`, for the value of one named body field (§4.3's `POST /v1/grants`)."""

    def __init__(self, field: str):
        super().__init__(field)
        self.field = field


class Stalled(Exception):
    """An upload's body was still being read when its transfer's mark lapsed (§4.4 item 2)."""


def _only(params: Any, allowed: set[str]) -> None:
    if set(params) - allowed or any(len(params.getlist(k)) > 1 for k in params):
        raise Invalid


async def _bounded(request: Request, limit: int) -> bytes:
    """The request body, read only up to `limit` bytes: a declared or actual length beyond it is
    refused before the rest is read, so no caller makes the door hold a body it will not take."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > limit):
        raise Invalid
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > limit:
            raise Invalid
        chunks.append(chunk)
    return b"".join(chunks)


async def _taken(request: Request, pieces: _Pieces, size: int, until: float,
                 clock: Callable[[], float], stop: Callable[[], bool] = lambda: False
                 ) -> Staged | None:
    """An upload's bytes (rest.md §4.4 item 2), taken a piece at a time: what `Receiving.done`
    answers once exactly `size` of them have arrived, or None. The door reads at most `size`
    bytes, and none at all when the declared length already says otherwise. What arrives gathers
    into a piece of `PIECE` bytes; a full piece, or the last, goes to a stage worker and is
    awaited before the next receive, so one piece fills while none or one is written. A client
    gone away is None; one still sending at `until`, or once `stop` holds (`_received`), is
    `Stalled`."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) != size):
        return None
    piece, count, more = bytearray(), 0, True
    while more:
        message = await _received(request.receive, until, clock, stop)
        if message["type"] != "http.request":
            return None  # http.disconnect
        chunk, more = message.get("body", b""), message.get("more_body", False)
        count += len(chunk)
        if count > size:
            return None
        piece += chunk
        while len(piece) >= PIECE or (piece and not more):
            with memoryview(piece) as view:
                part = bytes(view[:PIECE])
            del piece[:PIECE]
            if not await pieces.run(pieces.receiving.take, part):
                return None
    return await pieces.run(pieces.receiving.done) if count == size else None


async def _received(receive: Callable[[], Awaitable[Any]], until: float,
                    clock: Callable[[], float], stop: Callable[[], bool] = lambda: False) -> Any:
    """The next ASGI message, or `Stalled` once `until` has passed on `clock` or `stop` holds,
    both read again at least every `RECEIVE_WAIT_SECONDS`, so a client that sends nothing holds
    no read past either."""
    pending = asyncio.ensure_future(receive())
    try:
        while (left := until - clock()) > 0 and not stop():
            done, _ = await asyncio.wait({pending}, timeout=min(left, RECEIVE_WAIT_SECONDS))
            if done:
                return pending.result()
        raise Stalled
    finally:
        pending.cancel()


class _Pieces:
    """One transfer's `Receiving`, driven from the loop: each call runs on a stage worker, of the
    door's workers as they are at that call, since they change between runs of the door."""

    def __init__(self, receiving: Receiving, workers: Callable[[], ThreadPoolExecutor]):
        self.receiving, self.workers = receiving, workers
        self.last: asyncio.Future[Any] | None = None

    async def run(self, call: Callable[..., Any], *args: Any) -> Any:
        """`call` on a stage worker. A request cancelled meanwhile leaves the worker running."""
        self.last = asyncio.get_running_loop().run_in_executor(self.workers(), call, *args)
        return await asyncio.shield(self.last)

    def end(self) -> asyncio.Future[None]:
        """`drop` on a stage worker once the call in flight has ended, so a copy is never deleted
        under a worker writing it; done once it has run. Where no call was handed to a worker,
        nothing was written, and it is done at once."""
        loop = asyncio.get_running_loop()
        ended = loop.create_future()
        if self.last is None:
            ended.set_result(None)
            return ended

        def dropped(work: asyncio.Future[Any]) -> None:
            if not work.cancelled():
                work.exception()  # `drop` logs its own failure; the sweep deletes what it left
            if not ended.done():
                ended.set_result(None)

        def drop(work: asyncio.Future[Any]) -> None:
            if not work.cancelled():
                work.exception()  # the request answered it, or was cancelled before it ended
            try:  # never on the loop; workers take no more only as the program ends, and then
                then = loop.run_in_executor(self.workers(), self.receiving.drop)
            except RuntimeError:  # a later open's sweep deletes the copy
                ended.set_result(None)
                return
            then.add_done_callback(dropped)

        self.last.add_done_callback(drop)
        return ended


class _Reading:
    """The bytes at an address read a piece at a time, each read on a worker and never on the
    loop, hashed and counted as they are read (rest.md §6, check 8). `close` waits for the work
    in flight, so the store's reader is never closed under a read."""

    def __init__(self, blobs: Any, sha256: str) -> None:
        self._found = blobs.pieces(sha256)
        self._read: Callable[[], bytes] | None = None
        self._busy: asyncio.Future[Any] | None = None
        self._closing: asyncio.Future[None] | None = None
        self.hash, self.count = _HASH(), 0

    async def _off(self, work: Callable[[], Any]) -> Any:
        self._busy = asyncio.ensure_future(asyncio.to_thread(work))
        self._busy.add_done_callback(lambda f: f.cancelled() or f.exception())
        return await asyncio.shield(self._busy)

    async def start(self) -> bool:
        """Open the store's reader: whether there are bytes at the address at all."""
        self._read = await self._off(self._found.__enter__)
        return self._read is not None

    def _next(self) -> bytes:
        piece = self._read() if self._read is not None else b""
        self.hash.update(piece)
        self.count += len(piece)
        return piece

    async def next(self) -> bytes:
        """The next piece, `b""` at the end."""
        return await self._off(self._next)

    def close(self) -> asyncio.Future[None]:
        """The store's reader closed on a worker once the work in flight has ended: carried to
        its end whether or not its caller is still there to wait for it."""
        if self._closing is None:
            self._closing = asyncio.ensure_future(self._close())
            self._closing.add_done_callback(lambda f: f.cancelled() or f.exception())
        return self._closing

    async def _close(self) -> None:
        if self._busy is not None and not self._busy.done():
            await asyncio.wait([self._busy])
        await asyncio.to_thread(self._found.__exit__, None, None, None)


async def _sending(c: Container, throttle: Throttle, g: Granted, reading: _Reading, size: int,
                   head: list[bytes]) -> AsyncIterator[bytes]:
    """The pieces of a file longer than one (rest.md §6), `head` read already: each goes out once
    the next is read, the last only once exactly `size` bytes have hashed to the address. Else,
    and where a read fails, check 8's refusal is appended and counted, on the loop, and the body
    ends short of its declared length."""
    async def read() -> bytes:
        try:
            return await reading.next()
        except Exception as e:
            pulled(c, throttle, g, None)
            raise Unsent("the bytes could not be read to their end") from e

    for piece in head[:-1]:
        yield piece
    held, ahead = head[-1], await read()
    while ahead and reading.count <= size:
        yield held
        held, ahead = ahead, await read()
    if not ahead and reading.count == size and reading.hash.hexdigest() == g.grant["sha256"]:
        yield held
        return
    pulled(c, throttle, g, None)
    raise Unsent("the bytes read do not hash to their address")


class _Sent(StreamingResponse):
    """A download in pieces whose reader is closed on a worker however the response ends, the
    client gone or not."""

    def __init__(self, pieces: AsyncIterator[bytes], reading: _Reading,
                 headers: dict[str, str]) -> None:
        super().__init__(pieces, headers=headers)
        self.reading = reading

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        try:
            await super().__call__(scope, receive, send)
        finally:
            await asyncio.shield(self.reading.close())


async def _object(request: Request, allowed: set[str], required: set[str], *,
                  optional: bool = False) -> dict[str, Any]:
    """The request's JSON object, its body read under the door's one bound. Where the route may
    go without one (`optional`), no body at all is `{}`."""
    raw = await _bounded(request, BODY_MAX_BYTES)
    if optional and not raw:
        return {}
    try:
        body = json.loads(raw)
    except ValueError as e:
        raise Invalid from e
    if not isinstance(body, dict) or set(body) - allowed or required - set(body) or malformed(body):
        raise Invalid  # U+0000 or ill-formed Unicode, in a key or a value at any depth (§3)
    return body


def _str(value: Any, *, optional: bool = False, limit: int = REF_MAX) -> str | None:
    if value is None and optional:
        return None
    if not isinstance(value, str) or not value or len(value) > limit:
        raise Invalid
    return value


#: The door's line for a kind of failure is written at most once in this many seconds (#509): a
#: request needs no credential to reach the door's catch-all while a store is failing.
FAILURE_LINE_SECONDS = 60.0


class Door:
    """The door over one container: the credential, the throttle and the routes' shared reads."""

    def __init__(self, container: Container, throttle: Throttle | None = None):
        self.c = container
        self.throttle = throttle or Throttle(
            container.backend, container.ledger, throttle_key(container.home),
            atomic=container.backend.atomic,
        )
        self.clock: Callable[[], float] = time.monotonic
        # A kind (a failure's class name; None for `away`'s warning): its last line, left out since.
        self._said: dict[str | None, tuple[float, int]] = {}

    def _line(self, kind: str | None) -> str | None:
        """Whether `kind` gets a line now: what to end it with (how many of the kind were left out
        since its last line, or nothing), or None while that line is younger than
        `FAILURE_LINE_SECONDS`. So no caller fills the log while a store is failing; what is
        remembered is one pair a kind, and the kinds are the code's."""
        now = self.clock()
        at, left = self._said.get(kind, (None, 0))
        if at is not None and now - at < FAILURE_LINE_SECONDS:
            self._said[kind] = (at, left + 1)
            return None
        self._said[kind] = (now, 0)
        return f" ({left} more since its last line)" if left else ""

    def failed(self, e: BaseException) -> None:
        """The operator's lines for an `internal` answer (rest.md §3; #509): the failure's class at
        error and its frames at debug, both fixed by the code; never its message, an argument or
        the token, which can carry a path, a driver's detail, a note's text or a secret. One line
        a class in the period (`_line`)."""
        kind = type(e).__name__
        more = self._line(kind)
        if more is None:
            return
        log.error("internal failure: %s%s", kind, more)
        log.debug("internal failure: %s\n%s", kind, "".join(traceback.format_tb(e.__traceback__)))

    def away(self) -> None:
        """The operator's line for a `busy` answered before any route ran because a read found no
        connection to the database (rest.md §3; #508): a warning in fixed words, which name no
        address, once in the period. Nothing else records that answer: the chain is out of reach
        with the database. "No usable connection" is true of each way there: none could be opened,
        none was tried inside the pause, or the one opened was a server in recovery."""
        more = self._line(None)
        if more is not None:
            log.warning("no usable connection to the database: busy answered%s", more)

    def origins(self, config: Callable[[str], Any] | None = None) -> set[str]:
        """The browser origins allowed, from `config` (the request's one read) when given."""
        config = self.c.config_value if config is None else config
        return set((config("identity.browser_origins") or "").split())

    def caller(self, header: str | None,
               config: Callable[[str], Any] | None = None) -> Token | None:
        """The live caller a bearer value proves, or None (`rest.md` §2): a container `Token`,
        else a provider token through all seven checks, its provider from `config` when given.
        Only the `Authorization` header is read."""
        if not header or not header.startswith("Bearer "):
            return None
        value = header[len("Bearer "):]
        if not value or value != value.strip():
            return None
        token = self.c.auth.use(value)
        if token is not None:
            return token
        identity = self.c.identity if config is None else self.c.identity.reading(config)
        return identity.verify(value)

    # -- shared reads ---------------------------------------------------------------------------
    def probe(self, token: Token, ref: str | None) -> None:
        """§4: a refusal appends a read, identical for every case."""
        self.c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                             client=token.client, ref=traced(ref), items=[], layers=[], withheld=0)

    def start(self, token: Token) -> Node | None:
        """Where a scope defaults to: the token's first grant, or the personal root."""
        if token.scopes and token.scopes[0] != "*":
            node = self.c.backend.get_node(token.scopes[0])
            return node if node and self.c.trust.covers(token, node) else None
        return self.c.nodes.user_root()

    def scope(self, token: Token, ref: str | None) -> Node | None:
        """A covered node, or None for absent and uncovered alike. Raises `AmbiguousRef` to a
        token holding `fetch`: the matches are named only to one that could list them, and to
        any other an ambiguous tail is an absent one (§3)."""
        if ref is None:
            return self.start(token)
        try:
            node = self.c.nodes.resolve_ref(ref, token)
        except AmbiguousRef:
            if token.has("fetch"):
                raise
            return None
        return node if node and self.c.trust.covers(token, node) else None

    def node(self, node: Node) -> dict[str, Any]:
        return place(self.c, node)

    def entry(self, item: dict[str, Any], node: Node, shadowed_by: str | None = None,
              known: dict[str, Node] | None = None) -> dict:
        """One item as the door answers it. `known` is the places a caller already read: the
        path is named from them, and only a parent not among them is read."""
        return {"item": without_lossy_inline(item), "layer": self.c.nodes.path(node, known),
                "layer_type": node.type, "shadowed_by": shadowed_by}

    def readable(self, token: Token, item, node: Node) -> bool:
        """Whether `GET /v1/items/{id}` serves the item to this token (§3's list)."""
        return readable(self.c, token, item, node)


def create_app(
    container: Container, *, door: Door | None = None, origin: str = "http://127.0.0.1:7426"
) -> FastAPI:
    """The door, served from `origin`: the door's own, as `serve` binds it (`bound_origin`). The
    default is `serve`'s default bind; only tests rely on it. Where `identity.origin` is set, that
    is the origin clients reach, and `/mcp`'s metadata and challenge name it (identity.md §2)."""
    d = door or Door(container)
    c = container
    own = origin  # the middleware's `origin` is the request's header
    workers = ThreadPoolExecutor(STAGE_WORKERS, thread_name_prefix="stage")
    endings: set[asyncio.Future[None]] = set()  # copies of ended transfers still being deleted
    c.uploads.lease_seconds = LEASE_SECONDS  # this door's marks carry leases its closer renews

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
        nonlocal workers

        async def closer() -> None:
            while True:
                await asyncio.sleep(CLOSE_EVERY_SECONDS)
                with contextlib.suppress(Exception):  # a closer that fails tries next round
                    d.throttle.close()
                try:
                    c.uploads.renew()  # a failed renewal tries next round; reads stop short of it
                except Exception as e:
                    log.warning("leases were not renewed this round (%s)", type(e).__name__)
                try:
                    c.uploads.unmark()  # a failed clear tries next round, and lapses at worst
                except Exception as e:
                    log.warning("marks were not cleared this round (%s)", type(e).__name__)

        task = asyncio.create_task(closer())
        try:
            async with mcp.running(), passing(c):  # the pass a task apart from the closer
                yield
        finally:
            task.cancel()
            # A piece still written on this run's workers is finished before the door ends; the
            # next piece goes to the next run's workers, put in place first so a request reaching
            # them meanwhile finds workers that take it, and is finished when they shut down.
            ended, workers = workers, ThreadPoolExecutor(STAGE_WORKERS, thread_name_prefix="stage")
            await asyncio.to_thread(ended.shutdown)
            await asyncio.gather(*endings)  # and a copy cut short there is deleted, its read freed

    def public(config: Callable[[str], Any] | None = None) -> str:
        """The container's public origin (identity.md §2), read on every request so that a
        `config set` reaches a running door; absent, the origin `serve` binds. From `config`, the
        request's one read, when given."""
        named = (c.config_value if config is None else config)("identity.origin")
        return own if named is None else named

    # `egzos_get` writes a download address on the public origin (rest.md §4.7).
    mcp = StreamableHttp(container, max_body=BODY_MAX_BYTES, origin=public)

    def resource_metadata() -> Response:
        """RFC 9728's document for `/mcp` (identity.md §7): the public origin, and the provider that
        issues its tokens. A container with no provider has none to name (§1), so the key is left
        out, as RFC 9728 allows."""
        issuer = c.config_value("identity.issuer")
        doc: dict[str, Any] = {"resource": public()}
        if issuer is not None:
            doc["authorization_servers"] = [issuer]
        return _json(200, doc)

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)

    @app.middleware("http")
    async def the_door(request: Request, call_next):
        origin = request.headers.get("origin")
        cors: dict[str, str] = {}
        in_route = False
        settings = c.settings()  # the request's one read of the config, made at first need

        def out(response: Response) -> Response:
            for key, value in HEADERS.items():  # §4.1's headers on MCP's answers too
                response.headers.setdefault(key, value)
            response.headers.update(cors)
            return response

        async def route(admitted: Request) -> Response:
            nonlocal in_route
            in_route = True  # from here on an act of the request may have been written
            return await call_next(admitted)

        try:
            if origin is not None and origin in d.origins(settings):
                cors = {
                    "Access-Control-Allow-Origin": origin,
                    "Access-Control-Allow-Headers": CORS_ALLOW_HEADERS,
                    "Access-Control-Allow-Methods": METHODS,
                    "Vary": "Origin",
                }
            return await admit(request, route, out, cors, settings)
        except StorageBusy:  # §3: the write lock was not taken in time, the token check's included
            return out(busy())
        except Exception as e:  # noqa: BLE001 — never a stack, a path or an exception's text
            if isinstance(e, StorageAway) and not in_route:
                # §3 (#508): a read found no connection to the database before any route ran
                # (the origins, the metadata, the throttle or the token check), so nothing of an
                # act was written: `busy`, to every caller alike. Inside a route it is `internal`.
                d.away()
                return out(busy())
            d.failed(e)
            return out(_json(500, {"error": "internal"}))

    async def admit(request: Request, call_next, out, cors: dict[str, str],
                    settings: Callable[[str], Any]) -> Response:
        """Past CORS: the preflight, the metadata, the throttle, the credential, then the route."""
        path = request.url.path
        if request.method == "OPTIONS":
            # identity.md §6: a preflight from an allowed origin gets 204 on every /v1/ path,
            # declared or not, and at /mcp; from any other origin, §3's refusal and no CORS header.
            if cors and (path.startswith("/v1/") or path == MCP_PATH):
                return out(Response(status_code=204, headers=HEADERS))
            return refusal()
        if path == METADATA_PATH:
            # Public and the same for every caller, so it needs no credential and is never held:
            # a client reads it to learn where to get one (identity.md §7).
            return out(resource_metadata() if request.method == "GET" else refusal())
        metadata = public(settings) + METADATA_PATH if path == MCP_PATH else None
        address = request.client.host if request.client else None
        # §6 and §4.4 item 2a: a redemption and an upload's address are the descriptor's alone, so
        # no Authorization header is read on them. Decided on the path the router matches, so no
        # other route is reached without a caller; on a PUT, the header's presence, not its value,
        # keeps the request on the bearer route.
        routed = request.scope["path"]
        bare = (request.method == "GET" and PULL_PATH.fullmatch(routed) is not None) or (
            request.method == "PUT" and "authorization" not in request.headers
            and ADDRESS_PATH.fullmatch(routed) is not None
            and any(k in ADDRESS_QUERY for k in request.query_params))
        if d.throttle.holds(address):
            d.throttle.count(address, refused=True)
            return out(refusal() if bare else unauthorized(metadata))
        token = None if bare else d.caller(request.headers.get("authorization"), settings)
        if token is None and not bare:
            d.throttle.count(address, refused=False)
            return out(unauthorized(metadata))
        if path == MCP_PATH and token.principal == "interactive" and not isinstance(
                token, GrantToken):
            # identity.md §7 (the Chief, on #310): the owner's container Token, interactive and
            # never expiring, is no credential at /mcp, so an MCP client is never handed it.
            d.throttle.count(address, refused=False)
            return out(unauthorized(metadata))
        if path == MCP_PATH and request.method in ("GET", "DELETE"):
            # identity.md §7: a stateless /mcp opens no stream and has no session to end. The
            # transport's 405, the same for every verified caller; the 401 above came first.
            return out(_json(405, {"error": "method_not_allowed"}, {"Allow": "POST"}))
        if malformed([request.scope["path"], *request.query_params.multi_items()]):
            return out(invalid())  # §3: a malformed request, answered before any lookup
        request.state.token = token
        # identity.md §3a: every entry the request appends names an agent's person
        # (`details.for`) or the terminal a person's request came through (`details.terminal`).
        with attributed(token):
            return out(await call_next(request))

    @app.exception_handler(Invalid)
    async def on_invalid(request: Request, exc: Invalid):
        return invalid(exc.field if isinstance(exc, InvalidField) else None)

    @app.exception_handler(AmbiguousRef)
    async def on_ambiguous(request: Request, exc: AmbiguousRef):
        # §3: the matches named are only nodes the token covers; the refusal is a read too.
        d.probe(request.state.token, None)
        return ambiguous(exc.paths)

    # -- reads ----------------------------------------------------------------------------------
    def with_pull(token: Token, entry: dict[str, Any]) -> dict[str, Any]:
        """§6: an artifact whose bytes do not ride inline carries Trust's grant and its URL beside
        the item (§4.1), or nothing. Decided on the item as served: one small and `text/*` enough
        to ride inline that does not (an agent's, promoted after its write) is asked about too,
        and so is one whose stored `inline` is not exact (#407): it is served without it."""
        item = without_lossy_inline(entry["item"])
        entry = {**entry, "item": item}
        if item["kind"] != "artifact" or "inline" in item["content"]:
            return entry
        grant = c.trust.authorize_pull(token, ContextItem.from_dict(item))
        return {**entry, "grant": grant, "grant_url": grant_url(grant)} if grant else entry

    @app.get("/v1/fetch")
    async def fetch(request: Request):
        token: Token = request.state.token
        params = request.query_params
        _only(params, {"scope", "query", "kind"})
        kinds = None
        if params.get("kind"):
            kinds = params["kind"].split(",")
            if any(k not in KINDS for k in kinds):
                raise Invalid
        query = params.get("query") or None
        ref = params.get("scope") or None
        node = d.scope(token, ref)
        if node is None:
            d.probe(token, ref)
            return refusal()
        result = c.resolver.resolve(node, token=token, actor=token.owner, kinds=kinds, text=query)
        if result["scope"] is None:
            return refusal()  # the resolver appended the probe
        with c.trust.one_read():  # each chain of sources walked once for the whole list
            items = [with_pull(token, {k: e[k] for k in ("item", "layer", "layer_type",
                                                         "shadowed_by")})
                     for e in result["items"]]
        return _json(200, {"scope": result["scope"], "chain": result["chain"], "items": items})

    @app.get("/v1/find")
    async def find_items(request: Request):
        token: Token = request.state.token
        params = request.query_params
        _only(params, {"q"})
        q = params.get("q", "")
        try:
            query = parse(q)
        except QueryError as e:
            raise Invalid from e
        if not token.has("fetch"):
            d.probe(token, None)
            return refusal()
        known: dict[str, Node] = {}  # the places the search read: each result's path is from them
        hits = find(c, token, query, known)
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        subject=None, scope=None, client=token.client, query=q,
                        items=[i.id for _, i in hits], layers=[], withheld=0)
        return _json(200, {"items": [d.entry(i.to_dict(), n, known=known) for n, i in hits]})

    @app.get("/v1/items/{item_id}")
    async def item(request: Request, item_id: str):
        token: Token = request.state.token
        _only(request.query_params, set())
        found = c.store.get(item_id)
        node = c.backend.get_node(found.scope) if found else None
        if found is None or node is None or not d.readable(token, found, node):
            d.probe(token, item_id)
            return refusal()
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        subject=found.id, scope=node.id, client=token.client,
                        items=[found.id], layers=[node.id], withheld=0)
        return _json(200, with_pull(token, d.entry(found.to_dict(), node)))

    @app.get("/v1/inbox")
    async def inbox(request: Request):
        token: Token = request.state.token
        _only(request.query_params, set())
        box = c.nodes.inbox()
        if box is None or not token.has("fetch") or not c.trust.covers(token, box):
            d.probe(token, "inbox")
            return refusal()
        held = c.store.inbox_items()
        rows = [(n, i) for n, i in held if c.resolver.serve(i, n)]
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        subject=box.id, scope=box.id, client=token.client, layers=["inbox"],
                        items=[i.id for _, i in rows], withheld=len(held) - len(rows))
        return _json(200, {"items": [d.entry(i.to_dict(), n) for n, i in rows]})

    @app.get("/v1/scopes")
    async def scopes(request: Request):
        token: Token = request.state.token
        _only(request.query_params, {"under", "tree"})
        ref = request.query_params.get("under") or None
        whole = request.query_params.get("tree")
        if whole not in (None, "1"):
            raise Invalid
        named = ref is not None or whole is None  # the tree's own start needs no listing's
        node = d.scope(token, ref) if named else None
        if (named and node is None) or not token.has("fetch"):
            d.probe(token, ref)
            return refusal()
        if whole:  # every place under the start in one read (§4.1 item 5)
            return _json(200, tree(c, token, node))
        return _json(200, {"nodes": children(c, token, node)})  # as `egzos_places` lists them

    @app.get("/v1/pending")
    async def pending(request: Request):
        token: Token = request.state.token
        _only(request.query_params, set())
        if token.principal != "interactive":
            d.probe(token, "pending")
            return refusal()
        body = pending_body(c, token)
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, view="pending", **pending_read(body), layers=[],
                        withheld=0)
        return _json(200, body)

    # -- writes without a confirm ---------------------------------------------------------------
    @app.post("/v1/items")
    async def add(request: Request):
        token: Token = request.state.token
        _only(request.query_params, set())
        if not token.has("remember"):
            # The capability first: a token that may not write never makes the door read a body.
            d.probe(token, None)
            return refusal()
        body = await _object(request, {"body", "kind", "scope", "key", "tags", "upload",
                                       "replace", "name"}, set())
        kind = _str(body.get("kind"), optional=True, limit=32) or "memory"
        # Text in its body, or an artifact through an upload (§4.4): one or the other.
        if kind not in KINDS or (kind in BODY_KINDS) == ("upload" in body) or (
                ("body" in body) == ("upload" in body)):
            raise Invalid
        text = _str(body["body"], limit=BODY_MAX_BYTES) if "body" in body else None
        upload = _str(body["upload"], limit=64) if "upload" in body else None
        # §4.4: `replace`, an item's id, and `name`, a file's name, ride only beside `upload`.
        if upload is None and ("replace" in body or "name" in body):
            raise Invalid
        replace = _str(body["replace"], limit=64) if "replace" in body else None
        name = body.get("name")
        if "name" in body and not valid_filename(name):
            raise Invalid
        ref = _str(body.get("scope"), optional=True)
        key = _str(body.get("key"), optional=True, limit=255)
        tags = body.get("tags") or []
        if not isinstance(tags, list) or not all(isinstance(t, str) and t for t in tags):
            raise Invalid
        node = None
        if ref is not None:
            node = d.scope(token, ref)
            if node is None:
                d.probe(token, ref)
                return refusal()
        try:
            if upload is not None:
                written = c.uploads.item(token, upload, scope=node, key=key, tags=tags,
                                         replace=replace, name=name)
            else:
                written = c.store.add(body=text, kind=kind, scope=node, key=key, tags=tags,
                                      token=token, actor=token.owner, principal=token.principal)
        except StoreError:
            written = None
        except FileNameTaken as e:  # §4.4: a file its caller is shown there has the name
            d.probe(token, upload or ref)
            return _json(409, {"error": "name_taken", "replace": e.replace})
        if written is None:
            d.probe(token, upload or ref)
            return refusal()
        return _json(200, {"item": written.to_dict()})

    # -- artifact upload (§4.4) -----------------------------------------------------------------
    @app.post("/v1/uploads")
    async def open_upload(request: Request):
        token: Token = request.state.token
        _only(request.query_params, set())
        if not token.has("remember"):
            d.probe(token, None)
            return refusal()
        fields = {"scope", "name", "mime", "size", "sha256"}
        body = await _object(request, fields | {"replace"}, fields)
        replace = _str(body["replace"], limit=64) if "replace" in body else None  # §4.4: an id
        ref = _str(body["scope"])
        kept_max = c.config_value("blobs.agent_kept_max_bytes")  # a `client` caller's bound
        most = c.config_value("blobs.upload_max_bytes")
        if not valid_open(body["name"], body["mime"], body["size"], body["sha256"],
                          limit=min(most, kept_max) if token.principal == "client" else most):
            raise Invalid
        node = d.scope(token, ref)
        if node is None:
            d.probe(token, ref)
            return refusal()
        try:
            record = c.uploads.open(token, scope=node, name=body["name"], mime=body["mime"],
                                    size=body["size"], sha256=body["sha256"],
                                    kept_max=kept_max, replace=replace)
        except TooManyUploads:
            return _json(429, {"error": "too_many_uploads"})
        except TooManyBytes:
            return _json(429, {"error": "too_many_bytes"})
        except FileNameTaken as e:  # §4.4: no bytes travel for a name that is taken
            d.probe(token, ref)
            return _json(409, {"error": "name_taken", "replace": e.replace})
        except StoreError:  # §4.4 item 1: the place, read again under the lock, is not there to it
            d.probe(token, ref)
            return refusal()
        answer = {"upload": record["id"], "expires_at": record["expires_at"]}
        try:
            answer |= issue(c, token, record, public()) or {}
        except StorageBusy:
            pass  # the upload is open; its address is asked for at the route below
        return _json(200, answer)

    @app.post("/v1/uploads/{upload_id}/address")
    async def fresh_address(request: Request, upload_id: str):
        """§4.4 item 2a: a fresh address for the caller's own upload, appending nothing. No body
        and no query; `remember` first, before a byte is read. Every case where none is given is
        §3's one refusal with the same probe, whichever it was."""
        token: Token = request.state.token
        _only(request.query_params, set())
        issued = None
        if token.has("remember"):
            await _bounded(request, 0)
            issued = issue(c, token, c.backend.get_upload(upload_id), public())
        if issued is None:
            d.probe(token, upload_id)
            return refusal()
        return _json(200, {"upload": upload_id, **issued})

    @app.put("/v1/uploads/{upload_id}")
    async def upload_bytes(request: Request, upload_id: str):
        token: Token | None = request.state.token
        if token is None:  # an address (§4.4 item 2a)
            return await addressed(request, upload_id)
        _only(request.query_params, set())
        taken = c.uploads.admit(token, upload_id)  # before a byte of the body is read
        if taken is None:
            # Unknown, expired, discarded and another principal's alike; no byte is read.
            d.probe(token, upload_id)
            return refusal()
        if isinstance(taken, str):
            return invalid() if taken == "receiving" else _json(429, {"error": taken})
        return await transfer(request, token, taken, lambda: d.probe(token, upload_id))

    async def addressed(request: Request, upload_id: str) -> Response:
        """Item 2a: checks 1 to 6 before a byte of the body is read, then item 2's admission, and
        the bytes under the address's cut-off; every entry is the opener's, as it stands now."""
        source = request.client.host if request.client else None
        found = addresses.checked(c, d.throttle, source, upload_id, request.query_params)
        if found is None:
            return refusal()
        opener, token, marked = found

        def lost() -> None:  # the upload gone, discarded, or its mark no longer this transfer's
            addresses.refused(c, d.throttle, opener, upload_id, 5)

        with attributed(token):
            try:
                taken = c.uploads.admit(token, upload_id, marked)
            except BaseException:
                c.uploads.unmark(upload_id, marked.name)
                raise
            if taken is None:
                lost()
                return refusal()
            if isinstance(taken, str):
                return _json(429, {"error": taken})
            return await transfer(request, token, taken, lost, address=True)

    async def transfer(request: Request, token: Token, taken: Admission,
                       lost: Callable[[], None], *, address: bool = False) -> Response:
        """An admitted transfer's bytes, read up to its cut-off, staged, then recorded; `lost`
        traces §3's refusal where its upload is no longer one it may stage."""
        upload_id = taken.record["id"]
        pieces = _Pieces(c.uploads.receiving(taken.record, taken.name), lambda: workers)

        def freed(ended: asyncio.Future[None]) -> None:
            """The read freed once the copy is deleted, never before; the door's end waits."""
            endings.add(ended)
            ended.add_done_callback(lambda _: (endings.discard(ended),
                                               c.uploads.unmark(upload_id, taken.name)))

        async def dropped() -> None:
            """The copy deleted before the step that follows; a request cancelled meanwhile has
            its read freed once it is."""
            ended = pieces.end()
            try:
                await asyncio.shield(ended)
            except BaseException:
                freed(ended)
                raise

        try:
            staged = await _taken(
                request, pieces, taken.record["size"], taken.until, c.uploads.clock,
                lambda: taken.name in c.uploads.dropped or not c.uploads.leased(taken.name))
        except Stalled:
            await dropped()
            try:
                cut = c.uploads.cut(token, upload_id, taken.name, address=address)
            except BaseException:
                c.uploads.unmark(upload_id, taken.name)  # the closer clears it if this cannot
                raise
            if cut:
                return invalid()
            lost()  # its hour passed (on item 2's route) or it was discarded meanwhile
            return refusal()
        except Exception:
            await dropped()
            c.uploads.unmark(upload_id, taken.name)
            raise
        except BaseException:
            freed(pieces.end())
            raise
        if staged is None:
            await dropped()  # a body of the wrong length: what was written of it goes first
        outcome = c.uploads.commit_bytes(token, upload_id, staged, taken.name, address)
        if outcome is None:
            lost()
            return refusal()
        if outcome == "too_many_uploads":
            return _json(429, {"error": "too_many_uploads"})
        if outcome != "staged":
            return invalid()
        return _json(200, {"upload": upload_id, "sha256": taken.record["sha256"]})

    @app.delete("/v1/uploads/{upload_id}")
    async def discard_upload(request: Request, upload_id: str):
        token: Token = request.state.token
        _only(request.query_params, set())
        admin = token.principal == "interactive" and token.has("admin") and "*" in token.scopes
        if not c.uploads.discard(token, upload_id, admin=admin):
            d.probe(token, upload_id)
            return refusal()
        return _json(200, {"result": "discarded"})

    @app.post("/v1/scopes")
    async def make(request: Request):
        token: Token = request.state.token
        _only(request.query_params, set())
        body = await _object(request, {"type", "name", "parent"}, {"type", "name"})
        kind = _str(body["type"], limit=32)
        name = body["name"]
        if kind not in _CREATABLE or not valid_name(name):  # §4.5's rule, before any lookup
            raise Invalid
        ref = _str(body.get("parent"), optional=True)
        parent = d.scope(token, ref) if ref is not None else c.nodes.user_root()
        if parent is None or not c.trust.covers(token, parent):
            d.probe(token, ref)
            return refusal()
        try:
            node = c.nodes.create(kind, name, parent, token=token, actor=token.owner,
                                  principal=token.principal)
        except StructureError as e:  # a taken name only after every refusal above
            d.probe(token, ref)
            if isinstance(e, NameTaken) and token.has("fetch"):  # one that could list them
                return _json(409, {"error": "name_taken"})
            return refusal()
        made = d.node(node)
        if not token.has("fetch"):
            made["path"] = None  # §4.1 item 8: a computed path names ancestors; only `fetch` reads
        return _json(200, {"node": made})

    # -- the confirm (§4.2) ---------------------------------------------------------------------
    def names(delta: list[dict[str, Any]]) -> list[str]:
        """Who would newly see it: each grant's or registration's display name, a token's client."""
        granted = {t.id: t for t in c.identity.audience_tokens()}
        return [granted[m["token"]].name if m["token"] in granted else m["client"] for m in delta]

    def origin_of(request: Request) -> str | None:
        """The request's browser origin, when it is one this container answers (identity.md §6):
        the relying party a WebAuthn credential belongs to. Any other origin is no origin."""
        origin = request.headers.get("origin")
        return origin if origin in d.origins() else None

    def first_leg(token: Token, *, act: str, subject: str, destination: str | None,
                  delta: list[dict[str, Any]], origin: str | None, **extra: Any) -> Response:
        newly = names(delta)
        # Showing who would newly see an item is a read of credential metadata (§4.2 item 2).
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, subject=subject, items=[], layers=[], withheld=0,
                        confirm_for=act, newly=newly, **extra)
        return _json(200, {**c.confirm.issue(token, act=act, subject=subject,
                                             destination=destination,
                                             delta=[m["token"] for m in delta], newly=newly,
                                             origin=origin), **extra})

    def presented(body: dict[str, Any]) -> dict[str, Any] | None:
        value = body.get("confirm")
        if value is None:
            return None
        if (not isinstance(value, dict) or set(value) - {"challenge", "proof", "assertion"}
                or value.get("proof") not in ("biometric", "button")):
            raise Invalid
        _str(value.get("challenge"), limit=128)  # a challenge id, never empty (§3: a 400)
        return value

    class Refused(Exception):
        """The act the confirm was for cannot land: everything rolls back, the answer is §3's."""

    async def move_or_copy(request: Request, item_id: str, act: str) -> Response:
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        # §4.4: `replace`, a file's id, on both; `name` on a copy only, a person's, and as §4.5
        # holds an item's name. A move under another name is a rename.
        body = await _object(request, {"to", "confirm", "replace"} | (
            {"name"} if act == "copy" else set()), {"to"})
        ref = _str(body["to"])
        replace = _str(body["replace"], limit=64) if "replace" in body else None
        name = body.get("name")
        if "name" in body and (not valid_filename(name) or token.principal != "interactive"):
            raise Invalid
        proof = presented(body)
        item = c.store.get(item_id)
        to = d.scope(token, ref)
        if item is None or to is None:
            d.probe(token, item_id)
            return refusal()
        try:
            _frm, delta = c.trust.gate(item, to, token=token, act=act)
        except TrustError:
            d.probe(token, item_id)
            return refusal()
        named = {"replace": replace, **({"name": name} if act == "copy" else {})}
        if not delta or token.principal != "interactive":
            # Nobody new would see it: the silent pass. Or a client principal, whose widening act
            # parks for a person to decide, and whose `confirm` is ignored (§4.2 item 6).
            try:
                r = (c.trust.move if act == "move" else c.trust.copy)(
                    item, to, token=token, actor=token.owner, **named)
            except TrustError:  # what the gate read changed under the lock, the place included
                d.probe(token, item_id)
                return refusal()
            except FileNameTaken as e:  # §4.4: a file its caller is shown there has the name
                d.probe(token, item_id)
                return _json(409, {"error": "name_taken", "replace": e.replace})
            if r.get("gate") == "pending":
                return _json(200, {"result": "pending", "proposal": r["proposal"]["id"]})
            landed = c.store.get(item.id) if act == "move" else r["item"]
            return _json(200, {"result": "moved" if act == "move" else "copied",
                               "item": without_lossy_inline(landed.to_dict())})

        def leg() -> tuple[str, dict[str, Any]]:
            """Under the caller's lock: the name the act meets (§4.4), and what the confirm binds
            and the first leg shows: the destination, the item's version, scope and status, the
            file it replaces and a copy's `name` as given (§4.2 item 3)."""
            old, wrote = c.trust.named_into(item.id, to.id, token, replace=replace, name=name,
                                            copy=act == "copy")
            shown: dict[str, Any] = {}
            if old is not None:
                shown["replaces_file"] = {"item": old.id, "name": old.content.get("filename")}
            source = c.store.get(item.id)
            as_ = wrote.get("filename") or wrote.get("auto_title") or (source and (
                source.content.get("filename" if source.kind == "artifact" else "auto_title")))
            if act == "copy" and isinstance(as_, str):
                shown["copies_as"] = as_
            return item_binding([item.id], c.store.get, to=to.id,
                                replace=old.id if old else None, name=name), shown

        if proof is None:
            try:
                with c.backend.atomic():  # it only reads, under the lock a write would take
                    bound, shown = leg()
            except TrustError:
                d.probe(token, item_id)
                return refusal()
            except FileNameTaken as e:  # §4.4: a taken name opens no challenge
                d.probe(token, item_id)
                return _json(409, {"error": "name_taken", "replace": e.replace})
            return first_leg(token, act=act, subject=item.id, destination=bound, delta=delta,
                             origin=origin, **shown)
        try:
            with c.backend.atomic():
                # Recomputed under the lock: the confirm binds the delta as it stands now.
                _frm, delta = c.trust.gate(item, to, token=token, act=act)
                landed, bound, shown = None, None, {}
                if not delta:
                    # Nobody new would see it any more: the silent pass that is now due, with
                    # nothing to confirm (a1r on #289).
                    r = (c.trust.move if act == "move" else c.trust.copy)(
                        item, to, token=token, actor=token.owner, **named)
                    landed = c.store.get(item.id) if act == "move" else r["item"]
                else:
                    # The name before the challenge is concluded: a taken one spends nothing.
                    bound, shown = leg()
                    reason = c.confirm.conclude(token, proof, act=act, subject=item.id,
                                                destination=bound,
                                                delta=[m["token"] for m in delta], origin=origin)
                    if reason is None:
                        landed = c.trust.confirmed(item, to, token=token, actor=token.owner,
                                                   act=act, delta=delta,
                                                   step_up=c.confirm.last_step_up_seq(),
                                                   **named)
        except (TrustError, HumanOnly):
            d.probe(token, item_id)
            return refusal()
        except FileNameTaken as e:  # §4.4: out of the block, so nothing it wrote stays
            d.probe(token, item_id)
            return _json(409, {"error": "name_taken", "replace": e.replace})
        if landed is None:
            return first_leg(token, act=act, subject=item.id, destination=bound, delta=delta,
                             origin=origin, **shown)
        return _json(200, {"result": "moved" if act == "move" else "copied",
                           "item": without_lossy_inline(landed.to_dict())})

    @app.post("/v1/items/{item_id}/move")
    async def move(request: Request, item_id: str):
        return await move_or_copy(request, item_id, "move")

    @app.post("/v1/items/{item_id}/copy")
    async def copy(request: Request, item_id: str):
        return await move_or_copy(request, item_id, "copy")

    async def optional_body(request: Request) -> dict[str, Any]:
        return await _object(request, {"confirm"}, set(), optional=True)

    async def decide(request: Request, proposal_id: str, act: str) -> Response:
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        # §4.4: an approve takes `replace`, a file's id; a denial takes none.
        body = await _object(request, {"confirm"} | ({"replace"} if act == "approve" else set()),
                             set(), optional=True)
        replace = _str(body["replace"], limit=64) if "replace" in body else None
        proof = presented(body)
        p = c.backend.get_proposal(proposal_id)
        if (token.principal != "interactive" or p is None or p["status"] != "open"
                or not c.trust.decides_over(token, p)):
            d.probe(token, proposal_id)
            return refusal()
        # Approving a parked widening act shows who would newly see it, and the confirm binds that
        # delta; a denial changes nobody's view (§4.2 item 1; a1r on #289).
        widens = list(p.get("audience_delta") or []) if act == "approve" else []

        def leg() -> tuple[str | None, dict[str, Any]]:
            """Under the caller's lock: the names the approve meets (§4.4), and what the confirm
            binds and the first leg shows: each item the proposal names as it reads now, and the
            file it replaces (§4.2 item 3). A denial binds none of it."""
            if act != "approve":
                return None, {}
            old = c.trust.approve_names(proposal_id, token, replace)
            shown = {} if old is None else {
                "replaces_file": {"item": old.id, "name": old.content.get("filename")}}
            return item_binding(p["items"], c.store.get,
                                replace=old.id if old else None), shown

        if proof is None:
            try:
                with c.backend.atomic():  # it only reads, under the lock a write would take
                    bound, shown = leg()
            except ApproveNameTaken as e:  # §4.4: a taken name opens no challenge
                d.probe(token, proposal_id)
                return _json(409, {"error": "name_taken", "replace": e.replace})
            except TrustError:
                d.probe(token, proposal_id)
                return refusal()
            return first_leg(token, act=act, subject=proposal_id, destination=bound,
                             delta=widens, origin=origin, **shown)
        outcome: str | None = None
        result: dict[str, Any] = {}
        try:
            with c.backend.atomic():
                try:  # the names before the challenge is concluded: a taken one spends nothing
                    bound, shown = leg()
                except ApproveNameTaken:
                    raise
                except TrustError as e:
                    raise Refused from e
                reason = c.confirm.conclude(token, proof, act=act, subject=proposal_id,
                                            destination=bound,
                                            delta=[m["token"] for m in widens], origin=origin)
                if reason is None:
                    try:
                        if act == "approve":
                            result = c.trust.execute(proposal_id, token=token, actor=token.owner,
                                                     replace=replace)
                            outcome = "executed"
                        else:
                            c.trust.deny(proposal_id, token=token, actor=token.owner)
                            outcome = "denied"
                    except ApproveNameTaken:
                        raise  # answered out of the block, so the confirm it spent rolls back
                    except TrustError as e:
                        current = c.backend.get_proposal(proposal_id)
                        if current is None or current["status"] != "stale":
                            raise Refused from e
                        outcome = "stale"  # kept: the stale status and its event commit
        except (Refused, HumanOnly):
            d.probe(token, proposal_id)
            return refusal()
        except ApproveNameTaken as e:  # §4.4: nothing moved, and the proposal stays open
            d.probe(token, proposal_id)
            return _json(409, {"error": "name_taken", "replace": e.replace})
        if outcome is None:
            return first_leg(token, act=act, subject=proposal_id, destination=bound,
                             delta=widens, origin=origin, **shown)
        if outcome == "executed":
            # A move's item is where it went; a copy's is the new one, not its source.
            made = result.get("copies") or p["items"]
            landed = c.store.get(made[0])
            return _json(200, {"result": "executed",
                               "item": without_lossy_inline(landed.to_dict()) if landed else None})
        return _json(200, {"result": outcome})

    @app.post("/v1/pending/{proposal_id}/approve")
    async def approve(request: Request, proposal_id: str):
        return await decide(request, proposal_id, "approve")

    @app.post("/v1/pending/{proposal_id}/deny")
    async def deny(request: Request, proposal_id: str):
        return await decide(request, proposal_id, "deny")

    # -- tombstone (§4): a person's, at once, or with the confirm where a person promoted it -----
    def tombstone_leg(token: Token, item: Any, origin: str | None, bound: str) -> Response:
        """A promoted item's first leg: nobody newly sees anything, and it names what it removes,
        a read audited as every first leg is (§4.2 item 2). `bound` is the item as the step read
        it (§4.2 item 3)."""
        named = {"item": item.id, "kind": item.kind, "auto_title": item.content.get("auto_title")}
        return first_leg(token, act="tombstone", subject=item.id, destination=bound, delta=[],
                         origin=origin, tombstones=named)

    @app.delete("/v1/items/{item_id}")
    async def tombstone(request: Request, item_id: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        if token.principal != "interactive" or not token.has("organize"):
            d.probe(token, item_id)  # one who may not act here never makes the door read a body
            return refusal()
        proof = presented(await optional_body(request))
        leg, gone, bound = None, None, ""
        with c.backend.atomic():
            item = c.store.get(item_id)  # as it stands under the lock (a6 on #289)
            # A verified item, or one a person promoted whatever its status now, takes the
            # confirm. A refused proof's `step_up` commits; a fresh first leg follows (§4.2 item 4).
            bound = item_binding([item_id], c.store.get)
            if (item is not None and c.uploads.tombstonable(token, item)
                    and c.uploads.promoted(item)
                    and (proof is None or c.confirm.conclude(
                        token, proof, act="tombstone", subject=item.id, destination=bound,
                        delta=[], origin=origin) is not None)):
                leg = item
            else:  # never promoted, a `confirm` with it ignored; or confirmed
                gone = c.uploads.tombstone(token, item_id)
        if leg is not None:
            return tombstone_leg(token, leg, origin, bound)
        if gone is None:
            d.probe(token, item_id)
            return refusal()
        return _json(200, {"result": "tombstoned"})

    # -- removing a place (§4.8): an empty one at once, one that holds things with the confirm --
    @app.delete("/v1/scopes/{node_id}")
    async def remove_place(request: Request, node_id: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        if (token.principal != "interactive" or not token.has("organize")
                or not token.has("fetch")):
            d.probe(token, node_id)  # one who may not act here never makes the door read a body
            return refusal()
        proof = presented(await optional_body(request))
        try:
            if proof is None:
                return first_remove(token, node_id, origin)
            with c.backend.atomic():
                # The route's own checks, the challenge's and the removal: one step (§4.8).
                node = c.backend.get_node(node_id)
                if node is None or not c.trust.covers(token, node):
                    raise Unremoved
                result = remove_node(c, token, node_id)  # an empty place goes at once
                if result == "removed":
                    return _json(200, {"result": "removed"})
                found = survey(c, token, node) if node.type in REMOVABLE else None
                refused = unremovable(token, node, found)
                if refused is not None:
                    return refused
                assert found is not None
                if c.confirm.conclude(token, proof, act="remove", subject=node.id,
                                      destination=found["binding"], delta=[],
                                      origin=origin) is not None:
                    return first_leg(token, act="remove", subject=node.id,
                                     destination=found["binding"], delta=[], origin=origin,
                                     removes=found["removes"])
                remove_all(c, token, found)
        except Unremoved:
            d.probe(token, node_id)
            return refusal()
        return _json(200, {"result": "removed"})

    def unremovable(token: Token, node: Node, found: dict[str, Any] | None) -> Response | None:
        """The answer to a place `survey` says is not removed here, or None: `409` for a rule
        under which it never is, and past the reading limits; past the bound, `409` with its
        counts, which is a read (§4.8)."""
        if found is None or (found["over"] and found["removes"] is None):
            return _json(409, {"error": "not_empty"})
        if not found["over"]:
            return None
        with c.backend.atomic():
            c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                            client=token.client, subject=node.id, items=[], layers=[],
                            withheld=0, removes=found["removes"])
        return _json(409, {"error": "not_empty", "removes": found["removes"]})

    def first_remove(token: Token, node_id: str, origin: str | None) -> Response:
        """`DELETE /v1/scopes/{id}` with no confirm (§4.8): an empty place goes at once in its
        own step; for one that holds things what it would remove is read outside the write lock,
        which is taken only to append the read and issue the challenge. Nothing is decided on
        that read: the second request reads it all again under the lock with its removal."""
        node = c.backend.get_node(node_id)
        if node is None or not c.trust.covers(token, node):
            raise Unremoved
        result = remove_node(c, token, node_id)
        if result is None:
            raise Unremoved
        if result == "removed":
            return _json(200, {"result": "removed"})
        found = survey(c, token, node) if node.type in REMOVABLE else None
        refused = unremovable(token, node, found)
        if refused is not None:
            return refused
        assert found is not None
        with c.backend.atomic():
            return first_leg(token, act="remove", subject=node.id, destination=found["binding"],
                             delta=[], origin=origin, removes=found["removes"])

    # -- moving a thread (§4.8): at once where nobody new sees it, else with the confirm --------
    @app.post("/v1/scopes/{node_id}/move")
    async def move_place(request: Request, node_id: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        if (token.principal != "interactive" or not token.has("organize")
                or not token.has("fetch")):
            d.probe(token, node_id)  # one who may not act here never makes the door read a body
            return refusal()
        node = c.backend.get_node(node_id)
        if node is None or not c.trust.covers(token, node):
            d.probe(token, node_id)  # the thread, checked before the body is read
            return refusal()
        body = await _object(request, {"to", "confirm"}, {"to"})
        to_id = _str(body["to"])
        to = c.backend.get_node(to_id)  # an id alone, never a path
        if to is None or not c.trust.covers(token, to):
            d.probe(token, node_id)  # the project, checked as soon as `to` is read
            return refusal()
        proof = presented(body)

        def conclude(found: dict[str, Any]) -> str | None:
            assert proof is not None
            return c.confirm.conclude(token, proof, act="move", subject=node_id,
                                      destination=found["binding"],
                                      delta=[a["token"] for a in found["newly"]], origin=origin)

        result, found = move_thread(c, token, node_id, to_id,
                                    conclude=None if proof is None else conclude)
        if result in ("absent", "short"):
            d.probe(token, node_id)  # §3's one refusal, with one probe, for each of these
            return refusal()
        if result == "moved":
            assert found is not None
            return _json(200, {"result": "moved", "node": d.node(c.backend.get_node(node_id)),
                               "from": found["from"], "loses": found["loses"]})
        with c.backend.atomic():
            if result in ("confirm", "unconfirmed"):  # a first leg, or a fresh one (§4.2 item 4)
                assert found is not None
                return first_leg(token, act="move", subject=node_id,
                                 destination=found["binding"], delta=found["newly"],
                                 origin=origin, moves=found["moves"])
            c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                            client=token.client, subject=node_id, items=[], layers=[],
                            withheld=0)
        if result == "same":
            assert found is not None
            return _json(200, {"node": d.node(found["node"])})
        if result == "name_taken":  # a thread of its name in `to` (§4.8, "A name")
            return _json(409, {"error": "name_taken"})
        return _json(409, {"error": "cannot_move"})  # one answer for every rule (§4.8)

    # -- renaming a place (§4.5): the container's admin's act, behind the confirm ---------------
    @app.patch("/v1/scopes/{node_id}")
    async def rename_place(request: Request, node_id: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        if (not admin_over_all(token) or not token.has("organize") or not token.has("fetch")
                or at_terminal(token)):  # a terminal's token concludes no second leg (§4.5)
            d.probe(token, node_id)  # one who may not act here never makes the door read a body
            return refusal()
        body = await _object(request, {"name", "confirm"}, {"name"})
        name = body["name"]
        if not valid_name(name):  # §4.5's rule, before any lookup, as `POST /v1/scopes` has it
            raise Invalid
        proof = presented(body)

        def conclude(found: dict[str, Any]) -> str | None:
            assert proof is not None
            return c.confirm.conclude(token, proof, act="rename", subject=node_id,
                                      destination=found["binding"], delta=[], origin=origin)

        result, found = rename_node(c, token, node_id, name,
                                    conclude=None if proof is None else conclude)
        if result in ("absent", "name_taken"):
            d.probe(token, node_id)  # a taken name only after every refusal, as at the make
            return refusal() if result == "absent" else _json(409, {"error": "name_taken"})
        assert found is not None
        if result == "renamed":
            return _json(200, {"node": d.node(c.backend.get_node(node_id))})
        with c.backend.atomic():
            if result == "same":  # nothing written: a read of the node (§4.5)
                c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                                client=token.client, subject=node_id, items=[], layers=[],
                                withheld=0)
                return _json(200, {"node": d.node(found["node"])})
            # a first leg, or a fresh one with `renames` as it now stands (§4.2 item 4)
            return first_leg(token, act="rename", subject=node_id, destination=found["binding"],
                             delta=[], origin=origin, renames=found["renames"])

    @app.patch("/v1/items/{item_id}")
    async def rename_item(request: Request, item_id: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        if (token.principal != "interactive" or not token.has("organize")
                or not token.has("fetch")):
            d.probe(token, item_id)  # one who may not act here never makes the door read a body
            return refusal()
        body = await _object(request, {"name", "confirm", "replace"}, {"name"})
        name = body["name"]
        if not valid_filename(name):  # §4.5: an item's name keeps an upload name's rule
            raise Invalid
        replace = _str(body["replace"], limit=64) if "replace" in body else None
        proof = presented(body)

        def conclude(found: dict[str, Any]) -> str | None:
            assert proof is not None
            return c.confirm.conclude(token, proof, act="rename", subject=item_id,
                                      destination=found["binding"], delta=[], origin=origin)

        result, found = rename_one(c, token, item_id, name, replace,
                                   conclude=None if proof is None else conclude)
        if result in ("absent", "name_taken"):
            d.probe(token, item_id)  # a taken name only after every refusal (§4.5)
            if result == "absent":
                return refusal()
            assert found is not None
            return _json(409, {"error": "name_taken", "replace": found["replace"]})
        assert found is not None
        item = found["item"]
        if result == "renamed":
            return _json(200, {"item": without_lossy_inline(item.to_dict())})
        with c.backend.atomic():
            if result == "same":  # nothing written: a read of the item (§4.5)
                c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                                client=token.client, subject=item.id, scope=item.scope,
                                items=[item.id], layers=[item.scope], withheld=0)
                return _json(200, {"item": without_lossy_inline(item.to_dict())})
            # a first leg, or a fresh one with `renames` as it now stands (§4.2 item 4)
            return first_leg(token, act="rename", subject=item_id, destination=found["binding"],
                             delta=[], origin=origin, renames=found["renames"])

    @app.post("/v1/items/{item_id}/promote")
    async def promote(request: Request, item_id: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        proof = presented(await optional_body(request))
        item = c.store.get(item_id)
        node = c.backend.get_node(item.scope) if item else None
        if (token.principal != "interactive" or item is None or node is None
                or item.status != "unverified" or not c.trust.covers(token, node)):
            d.probe(token, item_id)
            return refusal()
        if proof is None:
            return first_leg(token, act="promote", subject=item.id,
                             destination=item_binding([item.id], c.store.get), delta=[],
                             origin=origin)
        promoted = None
        try:
            with c.backend.atomic():
                # The item as it reads under the lock (§4.2 item 3).
                reason = c.confirm.conclude(token, proof, act="promote", subject=item.id,
                                            destination=item_binding([item.id], c.store.get),
                                            delta=[], origin=origin)
                if reason is None:
                    promoted = c.trust.promote(item, token=token, actor=token.owner)
        except (TrustError, HumanOnly):
            d.probe(token, item_id)
            return refusal()
        if promoted is None:
            return first_leg(token, act="promote", subject=item.id,
                             destination=item_binding([item.id], c.store.get), delta=[],
                             origin=origin)
        return _json(200, {"result": "promoted",
                           "item": without_lossy_inline(promoted.to_dict())})

    # -- what this door serves (§4.6) -----------------------------------------------------------
    @app.get("/v1/limits")
    async def limits(request: Request):
        """To any valid token, a `client` principal's included: facts about the caller's own
        container and no secret. Two config keys and one constant, and nothing else: it sets
        nothing and serves no other key."""
        token: Token = request.state.token
        _only(request.query_params, set())
        return _json(200, limits_of(c, token))  # `egzos_limits` reads the same (§4.7)

    # -- grants (§4.3) --------------------------------------------------------------------------
    def at_terminal(token: Token) -> bool:
        """A person's token issued to a terminal's own client (identity.md §3a). It is its person,
        but it gives no one access: the routes that give access, or keep or remove a confirm
        credential, are §3's refusal to it before any leg and before its body is read (§4.3)."""
        return terminal_of(token) is not None

    def grantor(token: Token | None) -> bool:
        """A person signed in at the provider, with `admin` over the whole container. A container
        `Token` names no `sub`; an agent is never served who else holds access."""
        return admin_over_all(token)

    def granted(g: dict[str, Any]) -> dict[str, Any]:
        """§4.3's `<grant>`."""
        return {k: g[k] for k in ("sub", "name", "capabilities", "scopes", "created_at")}

    scopes_max = 64  # the most scope refs a grant names: each is a lookup, made before any leg

    def ask(token: Token, *, subject: str, destination: str, opens: list[tuple[str, str]],
            origin: str | None) -> Response:
        """§4.2's first leg for a grant: as `first_leg`, but naming whom it opens to as
        `Identity.opens` does, since a person not yet granted is in no audience to name."""
        newly = [name for _, name in opens]
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, subject=subject, items=[], layers=[], withheld=0,
                        confirm_for="grant.add", newly=newly)
        return _json(200, c.confirm.issue(token, act="grant.add", subject=subject,
                                          destination=destination,
                                          delta=[member for member, _ in opens], newly=newly,
                                          origin=origin))

    @app.get("/v1/grants")
    async def list_grants(request: Request):
        token: Token = request.state.token
        _only(request.query_params, set())
        if not grantor(token):
            d.probe(token, "grants")
            return refusal()
        live = [granted(g) for g in c.backend.list_user_grants() if not g["revoked"]]
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, read="grants", items=[], layers=[], withheld=0,
                        grants=[g["sub"] for g in live])
        return _json(200, {"grants": live})

    @app.post("/v1/grants")
    async def add_grant(request: Request):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        if not grantor(token) or at_terminal(token):  # the door never reads this caller's body
            d.probe(token, "grants")
            return refusal()
        body = await _object(request, {"sub", "name", "role", "capabilities", "scopes", "confirm"},
                             {"sub", "name", "scopes"})
        proof = presented(body)
        refs = body["scopes"]
        # As `grant_user` checks them, so it never refuses one under the lock. The `400` names the
        # field at fault, the first in this order (§4.3): decided on the body alone, as every `400`.
        at = "sub"
        try:
            sub = c.identity.user_id(body["sub"])
            at = "name"
            name = display_name(body["name"])
            role, named = body.get("role"), body.get("capabilities")  # null is absent, as `expand`
            at = "capabilities" if named is not None and role is None else "role"
            caps = c.identity.expand(role, named)
            at = "scopes"
            if not isinstance(refs, list) or not 0 < len(refs) <= scopes_max:
                raise ValueError("scopes")
            refs = [_str(r) for r in refs]
        except (ValueError, Invalid) as e:
            raise InvalidField(at) from e
        # The lookups, after every shape check (§3): a ref resolves as §3's do (an ambiguous tail
        # is its 409), and the grant holds the node ids, never the refs.
        nodes = [d.scope(token, r) for r in refs if r != "*"]
        scopes = ["*"] if "*" in refs else sorted({n.id for n in nodes if n is not None})
        # No grant exceeds the caller's own: wider capabilities or scopes are §3's refusal.
        if None in nodes or c.identity.exceeds(token, caps, scopes):
            d.probe(token, sub)
            return refusal()
        kw = {"actor": token.owner, "principal": token.principal}
        if c.identity.refuse_narrowing(sub, caps, scopes, **kw):  # before any leg (§4.3)
            return _json(409, {"error": "last_admin"})
        # The challenge binds the grant as it would land, beside its `sub` (the subject).
        terms = json.dumps({"name": name, "capabilities": caps, "scopes": scopes}, sort_keys=True)
        if proof is None:
            return ask(token, subject=sub, destination=terms,
                       opens=c.identity.opens(sub, name, caps, scopes), origin=origin)
        made, reason, opens = None, None, []
        with c.backend.atomic():
            # As on DELETE: the caller as their grant stands now, so a revoke or a narrowing since
            # the door counts; the door's token concludes, as only it carries the sign-in time.
            now = c.identity.refresh(token)
            if grantor(now) and not c.identity.exceeds(now, caps, scopes):
                opens = c.identity.opens(sub, name, caps, scopes)  # the delta as it stands now
                reason = c.confirm.conclude(token, proof, act="grant.add", subject=sub,
                                            destination=terms, delta=[m for m, _ in opens],
                                            origin=origin, fresh_sign_in=True)
                if reason is None:
                    try:
                        made = c.identity.grant_user(sub, name=name, capabilities=caps,
                                                     scopes=scopes, **kw)
                    except LastAdmin:
                        return _json(409, {"error": "last_admin"})  # its refusal commits
        if reason is not None:
            return ask(token, subject=sub, destination=terms, opens=opens, origin=origin)
        if made is None:  # the caller's own grant changed since the door
            d.probe(token, sub)
            return refusal()
        return _json(200, {"grant": granted(made)})

    @app.delete("/v1/grants/{sub}")
    async def revoke_grant(request: Request, sub: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        if not grantor(token):  # a caller who may not act here never makes the door read a body
            d.probe(token, sub)
            return refusal()
        proof = presented(await optional_body(request))
        grant = c.backend.get_user_grant(sub)
        if grant is None or grant["revoked"]:
            d.probe(token, sub)
            return refusal()

        def first() -> Response:  # whose access it ends, and every registration it takes with it
            ends: dict[str, Any] = {"grant": {"sub": sub, "name": grant["name"]}}
            for kind, key in (("agent", "agents"), ("terminal", "terminals")):
                named = [{"client_id": r["client_id"], "name": r["name"]}
                         for r in c.identity.serving(sub, kind)]
                if named or kind == "agent":  # `terminals` only where it ends one
                    ends[key] = named
            return first_leg(token, act="grant.revoke", subject=sub, destination=None, delta=[],
                             origin=origin, revokes=ends)

        # Narrowing your own access is never gated; ending someone else's is. `last_admin` is
        # `revoke_user`'s, under the lock: your own revoke has no leg to come before, and another
        # person's grant is never the last while the caller, re-read there, holds one.
        gated = f"user:{sub}" != person_of(token)
        if gated and proof is None:
            return first()
        revoked, reason = False, None
        with c.backend.atomic():
            # The caller as their grant stands now, as approve re-reads its decider (#118): a
            # revoke or a narrowing since the door verified them counts. The token the door
            # verified is the one that concludes, since only it carries the sign-in time.
            if grantor(c.identity.refresh(token)):
                if gated:
                    reason = c.confirm.conclude(token, proof, act="grant.revoke", subject=sub,
                                                destination=None, delta=[], origin=origin,
                                                fresh_sign_in=True)
                if reason is None:
                    try:
                        revoked = c.identity.revoke_user(sub, actor=token.owner,
                                                         principal=token.principal)
                    except LastAdmin:
                        return _json(409, {"error": "last_admin"})  # its refusal commits
        if reason is not None:
            return first()
        if not revoked:  # the caller's grant or the target's changed since the door
            d.probe(token, sub)
            return refusal()
        return _json(200, {"result": "revoked"})

    # -- agents (§4.3) --------------------------------------------------------------------------
    def registrant(token: Token | None) -> bool:
        """A person signed in at the provider, on any live grant: whose agents these are. A
        container `Token` names no `sub`; an agent is never served who else holds access."""
        return isinstance(token, GrantToken) and token.principal == "interactive"

    def places(token: Token | None, scopes: list[str]) -> bool:
        """Whether each scope is `"*"` or the id of a node that exists and `token` covers, found
        by its id alone (§4.3). `exceeds` alone would pass an absent id for a caller holding `*`."""
        return token is not None and all(
            s == "*" or ((n := c.backend.get_node(s)) is not None and c.trust.covers(token, n))
            for s in scopes)

    def agent(r: dict[str, Any], seen: dict[tuple[str, str], str]) -> dict[str, Any]:
        """§4.3's `<agent>`, `last_seen` read from the chain: null for an agent never seen."""
        keys = ("client_id", "name", "sub", "capabilities", "scopes", "created_at")
        return {**{k: r[k] for k in keys}, "last_seen": seen.get((r["client_id"], r["sub"]))}

    def own_client(token: Token | None) -> bool:
        """A person's provider token issued to this container's own client (§4.3's `GET
        /v1/grant`): never an agent, a container `Token` or a registered terminal's token."""
        return (registrant(token) and not at_terminal(token)
                and token.client_id == c.config_value("identity.client_id"))

    @app.get("/v1/grant")
    async def own_grant(request: Request):
        """§4.3: the caller's own live grant, its capabilities by name and each scope a node id
        that exists, or `"*"`; nothing else of it, and nothing of any other grant."""
        token: Token = request.state.token
        _only(request.query_params, set())  # to every caller alike, before their kind is read
        grant = c.backend.get_user_grant(token.sub) if own_client(token) else None
        if grant is None or grant["revoked"]:  # revoked since the door verified the caller too
            d.probe(token, "grant")
            return refusal()
        scopes = [s for s in grant["scopes"] if s == "*" or c.backend.get_node(s) is not None]
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, read="grant", items=[], layers=[], withheld=0)
        return _json(200, {"grant": {"capabilities": sorted(grant["capabilities"]),
                                     "scopes": scopes}})

    @app.get("/v1/agents")
    async def list_agents(request: Request):
        token: Token = request.state.token
        _only(request.query_params, set())
        if not registrant(token):
            d.probe(token, "agents")
            return refusal()
        # The registrations serving this person; for an admin over everything, everyone's.
        live = ([r for r in c.identity.registrations("agent") if not r["revoked"]]
                if grantor(token) else c.identity.serving(token.sub, "agent"))
        seen = c.identity.last_seen(live)
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, read="agents", items=[], layers=[], withheld=0,
                        agents=[{"client_id": r["client_id"], "sub": r["sub"]} for r in live])
        return _json(200, {"agents": [agent(r, seen) for r in live]})

    @app.post("/v1/agents")
    async def add_agent(request: Request):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        if not registrant(token) or at_terminal(token):  # the door never reads this body
            d.probe(token, "agents")
            return refusal()
        body = await _object(
            request, {"authorization_id", "client_id", "name", "role", "capabilities", "scopes",
                      "confirm"}, {"authorization_id", "client_id", "name", "scopes"})
        proof = presented(body)
        refs = body["scopes"]
        try:  # what the consent page relays; the name is the agent's own claim
            authorization = provider_id(body["authorization_id"])
            client_id = provider_id(body["client_id"])
            name = display_name(body["name"])
            caps = c.identity.expand(body.get("role"), body.get("capabilities"))
        except ValueError as e:
            raise Invalid from e
        if not isinstance(refs, list) or not 0 < len(refs) <= scopes_max:
            raise Invalid
        refs = [_str(r) for r in refs]
        # §4.3, "The whole container is one choice of its own": `"*"` stands alone, and every
        # other entry has the form of a node id and is read as an id alone, so no name is ever
        # read as a place here. Both are shape checks, before any lookup.
        if ("*" in refs and len(refs) != 1) or not all(r == "*" or is_ulid(r) for r in refs):
            raise Invalid
        scopes = ["*"] if refs == ["*"] else sorted(set(refs))
        # This container's own client names a person, never an agent; a registration never
        # exceeds the caller's own grant, and needs no `publish`; an authorization registers once.
        head = c.ledger.tail(1)[-1]["seq"]  # the door reads the chain to here; the lock, past it
        if (client_id == c.config_value("identity.client_id") or not places(token, scopes)
                or c.identity.exceeds(token, caps, scopes) or c.identity.claimed(authorization)):
            d.probe(token, client_id)
            return refusal()
        if c.identity.full(token.sub, client_id):  # a fact about the caller's own, before any leg
            return _json(429, {"error": "too_many_agents"})
        terms = {"capabilities": caps, "scopes": scopes}

        def replaced() -> dict[str, Any] | None:
            """§4.3, "Choosing again": the live registration of this client serving the caller,
            as `GET /v1/agents` serves it to them, which the new one replaces whole."""
            was = c.identity.registration(client_id, token.sub, "agent")
            if was is None or was["revoked"]:
                return None
            return {k: was[k] for k in ("capabilities", "scopes", "created_at")}

        def bound(was: dict[str, Any] | None) -> str:
            # The challenge binds the registration as it would land, beside its client (the
            # subject), and what it replaces, or that it replaces none: what the person is shown
            # is what lands.
            return json.dumps({"authorization_id": authorization, "name": name, **terms,
                               "replaces": was}, sort_keys=True)

        def first() -> Response:  # nobody newly sees anything: the agent is named apart, as itself
            was = replaced()  # as it stands now, for every first leg, a fresh one included
            return first_leg(token, act="agent.add", subject=client_id, destination=bound(was),
                             delta=[], origin=origin,
                             registers={"client_id": client_id, "name": name}, terms=terms,
                             **({"replaces": was} if was is not None else {}))

        if proof is None:
            return first()
        made, reason = None, None
        with c.backend.atomic():
            # As on the grant routes: the caller as their grant stands now, still covering the
            # registration, and each place found again by its id, so a revoke or a place gone
            # since the door registers nothing; the door's token concludes, as only it carries the
            # sign-in time. A client id a terminal's registration names is never an agent's: a
            # proof that would confirm concludes refused, `registered`, and the answer is a fresh
            # first leg, as for every refused proof, so no leg says the id was taken (§4.3).
            now = c.identity.refresh(token)
            if (registrant(now) and places(now, scopes)
                    and not c.identity.exceeds(now, caps, scopes)):
                was = replaced()  # read under the lock: one changed since the first leg mismatches
                taken = c.identity.taken(client_id, "agent")
                reason = c.confirm.conclude(token, proof, act="agent.add", subject=client_id,
                                            destination=bound(was), delta=[], origin=origin,
                                            fresh_sign_in=True,
                                            refusal="registered" if taken else None)
                if reason is None:
                    try:
                        made = c.identity.register_agent(
                            token, client_id, authorization_id=authorization, name=name,
                            capabilities=caps, scopes=scopes, after=head, replaces=was)
                    except TooManyAgents:  # a 16th landed since the door; its step_up commits
                        return _json(429, {"error": "too_many_agents"})
        if reason is not None:
            return first()
        if made is None:  # the caller's grant changed since the door, or the authorization is spent
            d.probe(token, client_id)
            return refusal()
        return _json(200, {"agent": agent(made, c.identity.last_seen([made]))})

    def served(token: Token, sub: str | None) -> str | None:
        """The person whose registration a route names (`sub`, §4.3): the caller, or another
        person only for an admin over the whole container. None is §3's refusal, as it is for a
        client principal and a container `Token`."""
        if not registrant(token):
            return None
        if sub is None or sub == token.sub:
            return token.sub
        return sub if grantor(token) else None

    @app.delete("/v1/agents/{client_id}")
    async def end_agent(request: Request, client_id: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, {"sub"})
        sub = served(token, request.query_params.get("sub"))
        # As on the grant routes, a caller who may not act here never makes the door read a body.
        if sub is None:
            d.probe(token, client_id)
            return refusal()
        proof = presented(await optional_body(request))
        found = c.identity.registration(client_id, sub, "agent")  # a terminal's is not one
        if found is None or found["revoked"]:
            d.probe(token, client_id)
            return refusal()
        # Ending your own agent narrows only your own access, so it is never gated, and a confirm
        # sent with it concludes nothing; ending one that serves someone else is gated as
        # registering it was, the challenge bound to the pair (GHSA-c3gg-hwx9-473g).
        gated = sub != token.sub
        binding = {"act": "agent.revoke", "subject": client_id, "destination": sub, "delta": [],
                   "origin": origin}

        def first() -> Response:  # the registration it ends; the name is the agent's own claim
            return first_leg(token, **binding, revokes={"agent": {
                "client_id": client_id, "name": found["name"], "sub": sub}})

        if gated and proof is None:
            return first()
        revoked, reason = False, None
        with c.backend.atomic():
            # Gated, as on the grant routes: the caller as their grant stands now, still an admin
            # over everything; the door's token concludes, as only it carries the sign-in time.
            # Your own: a revoke of your grant since the door ended this registration with it.
            if not gated or grantor(c.identity.refresh(token)):
                if gated:
                    reason = c.confirm.conclude(token, proof, **binding, fresh_sign_in=True)
                if reason is None:
                    revoked = c.identity.revoke_agent(client_id, sub, actor=token.owner,
                                                      principal=token.principal)
        if reason is not None:
            return first()
        if not revoked:  # the caller's grant or the registration changed since the door
            d.probe(token, client_id)
            return refusal()
        return _json(200, {"result": "revoked"})

    def log_limit(params: Any) -> int:
        """§4.3: a log's `limit`, 1 to 200 and 50 when absent; any other value is §3's `400`."""
        raw = params.get("limit", "50")
        limit = int(raw) if re.fullmatch(r"[0-9]{1,3}", raw) else 0
        if not 0 < limit <= 200:
            raise Invalid
        return limit

    def log_of(token: Token, entries: list[dict[str, Any]], limit: int,
               own: Any = None) -> tuple[list[dict[str, Any]], list[int], int]:
        """§4.3's log reader, newest first, over `entries`: the lines served, their chain
        positions and how many were passed over to serve them. It omits, with no marker and no
        count, a refused act, a probe (§4's names no subject), and a line whose subject, or scope
        where it names one, the reader does not cover today; `own` names the further subjects a
        terminal's log serves."""
        sight: dict[str, bool] = {}

        def sees(ref: str | None) -> bool:
            # Covered today: an item by the node it sits in now, a node by itself, and anything
            # else (a proposal, an upload, a client id) never, but what `own` serves. A
            # tombstoned or quarantined item reads as absent, as at every item route (§3).
            if ref is None:
                return False
            if ref not in sight:
                item = c.store.get(ref)  # None for a tombstoned item
                node = c.backend.get_node(item.scope if item else ref)
                sight[ref] = (node is not None and c.trust.covers(token, node)
                              and (item is None or item.status != "quarantined"))
            return sight[ref]

        lines: list[dict[str, Any]] = []
        positions: list[int] = []  # their chain positions, on the record only: served, a position
        withheld = 0               # would count what the reader cannot see (§4.3, "no count")
        for e in reversed(entries):
            if len(lines) == limit:
                break
            subject = e["subject"]
            # A removed place's own lines are read by the place it was in (§4.8): no read finds
            # the node itself, and every place that was made was made under a parent.
            gone = (e["event"] in ("node.create", "node.remove") and e["scope"] is not None
                    and subject is not None and c.backend.get_node(subject) is None)
            if (e["details"].get("outcome") != "refused"
                    and (sees(subject) or gone or (own is not None and own(subject)))
                    and (e["scope"] is None or sees(e["scope"]))):
                lines.append({k: e[k] for k in ("ts", "event", "subject", "scope")})
                positions.append(e["seq"])
            else:
                withheld += 1
        return lines, positions, withheld

    @app.get("/v1/agents/{client_id}/log")
    async def agent_log(request: Request, client_id: str):
        token: Token = request.state.token
        params = request.query_params
        _only(params, {"sub", "limit"})
        limit = log_limit(params)
        sub = served(token, params.get("sub"))
        # A revoked registration's log is still its history, there to review after ending it. A
        # terminal's client id names no agent here (§4.3).
        if sub is None or c.identity.registration(client_id, sub, "agent") is None:
            d.probe(token, client_id)
            return refusal()
        lines, positions, withheld = log_of(token, c.identity.acted(client_id, sub), limit)
        # `withheld`, on the record only: the lines passed over to serve these.
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, subject=client_id, read="agent_log", items=[],
                        layers=[], withheld=withheld, agent={"client_id": client_id, "sub": sub},
                        entries=positions)
        return _json(200, {"entries": lines})

    # -- terminals (§4.3) -----------------------------------------------------------------------
    def terminal(r: dict[str, Any], seen: dict[tuple[str, str], str],
                 ended: dict[tuple[str, str], str] | None = None) -> dict[str, Any]:
        """§4.3's `<terminal>`, `last_seen` read from the chain, null for one not used yet; one
        that gave a `machine` carries it, and an ended one also carries `ended_at`, read from its
        `identity.revoke`."""
        pair = (r["client_id"], r["sub"])
        out = {**{k: r[k] for k in ("client_id", "name", "sub", "created_at")},
               "last_seen": seen.get(pair)}
        if "machine" in r:
            out["machine"] = r["machine"]
        if ended is not None:
            out["ended_at"] = ended.get(pair)
        return out

    @app.get("/v1/terminals")
    async def list_terminals(request: Request):
        token: Token = request.state.token
        params = request.query_params
        _only(params, {"ended"})
        if params.get("ended", "1") != "1":  # absent, or exactly `1`: anything else is a 400
            raise Invalid
        ended = "ended" in params
        if not registrant(token):
            d.probe(token, "terminals")
            return refusal()
        # The live terminals signed in as this person, or with `ended=1` the ended ones; for an
        # admin over everything, everyone's. Never an agent (§4.3).
        mine = c.identity.registrations("terminal", sub=None if grantor(token) else token.sub)
        listed = [r for r in mine if bool(r["revoked"]) == ended]
        seen = c.identity.terminal_last_seen(listed)
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, read="terminals", items=[], layers=[], withheld=0,
                        terminals=[{"client_id": r["client_id"], "sub": r["sub"]} for r in listed])
        gone = c.identity.terminal_ended(listed) if ended else None
        return _json(200, {"terminals": [terminal(r, seen, gone) for r in listed]})

    @app.post("/v1/terminals")
    async def add_terminal(request: Request):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, set())
        # A person's own, from a browser: a terminal's token registers nothing, and the door never
        # reads its body, nor that of a caller who may not act here.
        if not registrant(token) or at_terminal(token):
            d.probe(token, "terminals")
            return refusal()
        body = await _object(request,
                             {"authorization_id", "client_id", "name", "machine", "confirm"},
                             {"authorization_id", "client_id", "name"})
        proof = presented(body)
        try:  # what the hand-off's page relays; the name and the machine are the terminal's own
            authorization = provider_id(body["authorization_id"])
            client_id = provider_id(body["client_id"])
            name = display_name(body["name"])
            machine = display_name(body["machine"]) if "machine" in body else None
        except ValueError as e:
            raise Invalid from e
        # This container's own client names a person, and that id is no secret; an authorization
        # registers once. Whether this client id was registered here is said by no leg (below).
        head = c.ledger.tail(1)[-1]["seq"]  # the door reads the chain to here; the lock, past it
        if client_id == c.config_value("identity.client_id") or c.identity.claimed(authorization):
            d.probe(token, client_id)
            return refusal()
        if c.identity.terminals_full(token.sub):  # the caller's own fact, before any leg
            return _json(429, {"error": "too_many_terminals"})
        # The challenge binds the registration as it would land, beside its client (the subject).
        bound = {"authorization_id": authorization, "name": name}
        shown = {"client_id": client_id, "name": name}
        if machine is not None:
            bound["machine"] = shown["machine"] = machine
        terms = json.dumps(bound, sort_keys=True)

        def first() -> Response:  # nobody newly sees anything: the terminal is named apart
            return first_leg(token, act="terminal.add", subject=client_id, destination=terms,
                             delta=[], origin=origin, signs_in=shown)

        if proof is None:
            return first()
        made, reason = None, None
        with c.backend.atomic():
            # As on POST /v1/agents: the caller as their grant stands now. A client id any
            # registration here names, of either kind, live or ended, for anyone, is never a
            # terminal's: a proof that would confirm concludes refused, `registered`, answered with
            # a fresh first leg as every refused proof is, so a terminal ended never returns.
            now = c.identity.refresh(token)
            if registrant(now):
                taken = c.identity.taken(client_id, "terminal")
                reason = c.confirm.conclude(token, proof, act="terminal.add", subject=client_id,
                                            destination=terms, delta=[], origin=origin,
                                            fresh_sign_in=True,
                                            refusal="registered" if taken else None)
                if reason is None:
                    try:
                        made = c.identity.register_terminal(
                            token, client_id, authorization_id=authorization, name=name,
                            machine=machine, after=head)
                    except TooManyTerminals:  # a 16th landed since the door; its step_up commits
                        return _json(429, {"error": "too_many_terminals"})
        if reason is not None:
            return first()
        if made is None:  # the caller's grant changed since the door, or the authorization is spent
            d.probe(token, client_id)
            return refusal()
        return _json(200, {"terminal": terminal(made, c.identity.terminal_last_seen([made]))})

    @app.delete("/v1/terminals/{client_id}")
    async def end_terminal(request: Request, client_id: str):
        token: Token = request.state.token
        origin = origin_of(request)
        _only(request.query_params, {"sub"})
        sub = served(token, request.query_params.get("sub"))
        if sub is None:  # a caller who may not act here never makes the door read a body
            d.probe(token, client_id)
            return refusal()
        proof = presented(await optional_body(request))
        found = c.identity.registration(client_id, sub, "terminal")  # an agent's is not one
        if found is None or found["revoked"]:
            d.probe(token, client_id)
            return refusal()
        # As for an agent: ending your own terminal, or the terminal ending itself with its
        # person's token, is never gated; ending one that serves someone else is, bound to the
        # pair, and a terminal's token concludes no second leg (identity.md §5).
        gated = sub != token.sub
        binding = {"act": "terminal.revoke", "subject": client_id, "destination": sub,
                   "delta": [], "origin": origin}

        def first() -> Response:  # the terminal it ends; the name is the terminal's own claim
            return first_leg(token, **binding, revokes={"terminal": {
                "client_id": client_id, "name": found["name"], "sub": sub}})

        if gated and proof is None:
            return first()
        revoked, reason = False, None
        with c.backend.atomic():
            if not gated or grantor(c.identity.refresh(token)):
                if gated:
                    reason = c.confirm.conclude(token, proof, **binding, fresh_sign_in=True)
                if reason is None:
                    revoked = c.identity.revoke_terminal(client_id, sub, actor=token.owner,
                                                         principal=token.principal)
        if reason is not None:
            return first()
        if not revoked:  # the caller's grant or the registration changed since the door
            d.probe(token, client_id)
            return refusal()
        return _json(200, {"result": "revoked"})

    @app.get("/v1/terminals/{client_id}/log")
    async def terminal_log(request: Request, client_id: str):
        token: Token = request.state.token
        params = request.query_params
        _only(params, {"sub", "limit"})
        limit = log_limit(params)
        sub = served(token, params.get("sub"))
        # An ended terminal's log stays readable; an agent's client id names no terminal here.
        if sub is None or c.identity.registration(client_id, sub, "terminal") is None:
            d.probe(token, client_id)
            return refusal()
        person = principal_id(None, sub)

        def own(ref: str | None) -> bool:
            # §4.3: what a terminal did to its person's other access shows in its log, judged
            # against the person it serves: their own `sub`, a registration serving them, of
            # either kind, live or ended, or an upload of theirs.
            if ref is None:
                return False
            if ref == sub or c.backend.get_agent_registration(ref, sub) is not None:
                return True
            upload = c.backend.get_upload(ref)
            return upload is not None and opener_of(upload["principal"], upload["actor"]) == person

        lines, positions, withheld = log_of(token, c.identity.terminal_acted(client_id, sub),
                                            limit, own)
        # `withheld`, on the record only. The terminal is named under its own key: `terminal`
        # here would read as this read having come through it (identity.md §3a).
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, subject=client_id, read="terminal_log", items=[],
                        layers=[], withheld=withheld,
                        registration={"client_id": client_id, "sub": sub}, entries=positions)
        return _json(200, {"entries": lines})

    # -- confirm credentials (§4.3) -------------------------------------------------------------
    def whose(token: Token, sub: str | None) -> str | None:
        """The person a credential route acts on: the caller, or with `sub` another person, which
        only an admin over the whole container may name. None is §3's refusal."""
        if sub is None or f"user:{sub}" == person_of(token):
            return person_of(token)
        if token.has("admin") and "*" in token.scopes:
            return f"user:{sub}"
        return None

    def wire(cred: dict[str, Any]) -> dict[str, Any]:
        return {k: cred[k] for k in ("id", "name", "rp_id", "created_at", "last_used")}

    @app.get("/v1/credentials")
    async def credentials(request: Request):
        token: Token = request.state.token
        _only(request.query_params, {"sub"})
        person = whose(token, request.query_params.get("sub")) if (
            token.principal == "interactive") else None
        if person is None:
            d.probe(token, "credentials")
            return refusal()
        creds = c.confirm.credentials(person)
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, read="credentials", items=[], layers=[],
                        withheld=0)
        return _json(200, {"credentials": [wire(x) for x in creds]})

    @app.post("/v1/credentials")
    async def register(request: Request):
        token: Token = request.state.token
        _only(request.query_params, set())
        origin = origin_of(request)
        if at_terminal(token):  # kept from a browser, so never a body read from a terminal
            d.probe(token, "credentials")
            return refusal()
        body = await optional_body_of(request, {"challenge", "attestation", "confirm", "name"})
        if token.principal != "interactive" or origin is None:
            d.probe(token, "credentials")
            return refusal()
        raw = _str(body.get("name"), optional=True, limit=CREDENTIAL_NAME_MAX)
        try:
            name = display_name(raw, limit=CREDENTIAL_NAME_MAX) if raw else "this device"
        except ValueError as e:
            raise Invalid from e
        if "challenge" not in body:
            if "attestation" in body or "confirm" in body:
                raise Invalid
            return registration(token, origin, name)
        challenge = _str(body["challenge"])
        proof = presented(body)
        # A fresh sign-in is a provider token's, from its `amr`: a container `Token` carries none,
        # and this door is never the owner's own surface (rest.md §4.3; a1r on #290).
        fresh = c.confirm.fresh(token)
        with c.backend.atomic():
            cred, reason = c.confirm.finish_registration(
                token, origin=origin, challenge_id=challenge, attestation=body.get("attestation"),
                presented=proof, name=name, fresh=fresh, owner_surface=False)
        if reason is not None:
            return registration(token, origin, name)
        return _json(200, {"credential": wire(cred)})

    def registration(token: Token, origin: str, name: str) -> Response:
        """A registration's first leg, fresh after a refusal too. Where its assertion options list
        the person's credentials, that is a read, and appends one (rest.md §4.3)."""
        out = c.confirm.begin_registration(token, origin=origin, name=name)
        if out["confirm"]["webauthn"] is not None:
            c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                            client=token.client, read="credentials", items=[], layers=[],
                            withheld=0)
        return _json(200, out)

    async def optional_body_of(request: Request, allowed: set[str]) -> dict[str, Any]:
        return await _object(request, allowed, set(), optional=True)

    @app.delete("/v1/credentials/{credential_id}")
    async def remove(request: Request, credential_id: str):
        token: Token = request.state.token
        _only(request.query_params, {"sub"})
        origin = origin_of(request)
        if at_terminal(token):  # removed from a browser, so never a body read from a terminal
            d.probe(token, credential_id)
            return refusal()
        proof = presented(await optional_body_of(request, {"confirm"}))
        person = whose(token, request.query_params.get("sub")) if (
            token.principal == "interactive") else None
        cred = c.backend.get_credential(credential_id)
        if person is None or cred is None or cred["removed"] or cred["person"] != person:
            d.probe(token, credential_id)
            return refusal()
        if proof is None:
            return first_leg(
                token, act="credential.remove", subject=credential_id, destination=None,
                delta=[], origin=origin
            )
        removed = False
        with c.backend.atomic():
            # A biometric proof only, never the button: the caller's own (rest.md §4.3).
            reason = c.confirm.conclude(token, proof, act="credential.remove",
                                        subject=credential_id, destination=None, delta=[],
                                        origin=origin, biometric_only=True)
            # Removed as it stands under the lock, never a snapshot read before it (a6 on #290).
            current = c.backend.get_credential(credential_id)
            if reason is None and current is not None and not current["removed"]:
                c.confirm.remove(token, current)
                removed = True
            else:
                # §4.3's closed set for a removal: the confirm's own reasons, mapped onto it.
                c.ledger.append("identity.credential", actor=token.owner,
                                principal=token.principal, subject=cred["person"], op="remove",
                                outcome="refused", reason=REMOVE_REASONS.get(reason, "stale"),
                                credential=credential_id)
        if not removed:
            return first_leg(
                token, act="credential.remove", subject=credential_id, destination=None,
                delta=[], origin=origin
            )
        return _json(200, {"result": "removed"})

    # -- BlobGrant redemption (§6): the descriptor is the credential ------------------------------
    @app.get("/v1/blobs/{sha256}")
    async def pull(request: Request, sha256: str):
        address = request.client.host if request.client else None
        g = redeeming(c, d.throttle, address, sha256, request.query_params)
        if g is None:
            return refusal()
        # §6, check 8, in one read: bytes not there, and a file of one piece or less that does
        # not hash, are §3's refusal before any byte; a longer file goes out as it is read.
        size, head = g.item.content.get("size"), []
        reading = _Reading(c.blobs, sha256)
        try:
            there = await reading.start()
            ended = not there
            while not ended and reading.count <= PIECE:  # a store may answer short pieces
                piece = await reading.next()
                ended = not piece
                head.extend([piece] if piece else [])
            if ended:  # not there, or whole in hand: decided before any byte, as `get` decides
                await asyncio.shield(reading.close())
                whole = there and reading.hash.hexdigest() == sha256
                if not pulled(c, d.throttle, g, reading.count if whole else None):
                    return refusal()
                return Response(b"".join(head), headers={
                    **PULL_HEADERS, "Content-Length": str(reading.count)})
            if type(size) is not int or reading.count > size:  # longer than its item says
                await asyncio.shield(reading.close())
                pulled(c, d.throttle, g, None)
                return refusal()
            pulled(c, d.throttle, g, size)  # before the first byte: none leaves unrecorded
            return _Sent(_sending(c, d.throttle, g, reading, size, head), reading,
                         {**PULL_HEADERS, "Content-Length": str(size)})
        except BaseException:
            await asyncio.shield(reading.close())
            raise

    # -- MCP over Streamable HTTP (identity.md §7): stateless, so POST is all it declares ---------
    app.add_route(MCP_PATH, mcp, methods=["POST"], include_in_schema=False)

    # -- everything else ------------------------------------------------------------------------
    @app.api_route("/{rest:path}", methods=["GET", "POST", "PUT", "DELETE", "PATCH", "HEAD"],
                   include_in_schema=False)
    async def undeclared(request: Request, rest: str):
        return refusal()

    from fastapi.exceptions import RequestValidationError
    from starlette.exceptions import HTTPException

    @app.exception_handler(HTTPException)
    async def no_framework_shape(request: Request, exc: HTTPException):
        return refusal()  # a 405 would confirm the path exists (§3)

    @app.exception_handler(RequestValidationError)
    async def no_validation_shape(request: Request, exc: RequestValidationError):
        return invalid()

    return app
