# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
The store: add, get, inbox. Every write lands UNVERIFIED (CLAUDE.md invariant 5; v0.3 §5) and is
auto-titled at write time. `add` with no scope → the inbox (v0.3 §4). `add ./file` → artifact:
metadata item + content-addressed blob. Pure capture (R11): every unaddressed add opens an
auto-created, auto-titled thread inside the inbox.
"""

from __future__ import annotations

import mimetypes
from collections.abc import Callable, Collection, Iterable
from pathlib import Path
from typing import Any

from egzos._ids import ulid
from egzos._types import CONTAINER_CONFIG_DEFAULTS, ContainerConfig, UploadRecord
from egzos.backends.base import Backend
from egzos.ledger import Ledger
from egzos.model import KINDS, ContextItem, Node, Token, now_iso
from egzos.store.autotitle import TITLE_KEEP, DegradedTitler, Titler
from egzos.store.blobs import BlobStore
from egzos.store.nodes import NodeService, capture_name, name_key, valid_filename


class StoreError(Exception):
    pass


class FileNameTaken(Exception):
    """rest.md §4.4, "Two files in one place do not have the same name": the save's name is the
    name of a file its caller is shown where it lands, and nothing is written. `replace` is the
    id of that file where a save that names it would replace it, as things stand, else None.
    No `StoreError`: a door answers it by name, never as §3's refusal."""

    def __init__(self, replace: str | None):
        super().__init__("name_taken")
        self.replace = replace


#: The kinds a write of text takes (`POST /v1/items` with a `body`, `egzos_remember`): every kind
#: but an artifact, whose bytes arrive through an upload (rest.md §4.4).
BODY_KINDS: tuple[str, ...] = tuple(k for k in KINDS if k != "artifact")


def exact(content: dict[str, Any], data: bytes) -> None:
    """context-item.md §3 (#407): `inline` only for valid UTF-8, so it is the blob itself."""
    try:
        content["inline"] = data.decode("utf-8")
    except UnicodeDecodeError:
        pass


class Store:
    def __init__(
        self,
        backend: Backend,
        ledger: Ledger,
        nodes: NodeService,
        blobs: BlobStore,
        titler: Titler | None = None,
        config: ContainerConfig | None = None,
    ):
        self.backend = backend
        self.ledger = ledger
        self.nodes = nodes
        self.blobs = blobs
        self.titler = titler or DegradedTitler()
        # F5/F30 (#271): the container's `blobs_inline_max_bytes`, never a second constant.
        # `config` may omit the key (absence tested by absence, per `_types.py`'s own loading
        # rule) — `CONTAINER_CONFIG_DEFAULTS` is the fallback either way.
        default_limit = CONTAINER_CONFIG_DEFAULTS["blobs_inline_max_bytes"]
        self.inline_blob_limit = (
            default_limit if config is None else config.get("blobs_inline_max_bytes", default_limit)
        )
        # coverage predicates (one place, many places), wired once the trust engine exists
        self.covers: Callable[[Token, Node], bool] | None = None
        self.covered: Callable[[Token, Iterable[Node]], set[str]] | None = None
        # the same check with the writer's grant read again as it stands now, which a write makes
        # under its lock (rest.md §4.8); wired by the container likewise, `covers` when unwired
        self.covers_now: Callable[[Token, Node], bool] | None = None
        # the serving predicate search uses (`find.shown`), wired by the container likewise
        self.shown: Callable[[Token, ContextItem, Node], bool] | None = None
        # whether an artifact's bytes are staged by its upload's record (rest.md §6 item 2), asked
        # where agents' files are kept; wired by the container. Unwired, nothing is refused by it.
        self.staged: Callable[[ContextItem], bool] = lambda item: False
        # whether a read of one item serves it to a token (`serving.readable`), wired by the
        # container: what a save's name is held against (rest.md §4.4). Unwired, nothing is.
        self.read: Callable[[Token, ContextItem, Node], bool] | None = None
        # what a save of a file meets where it lands, and the removal of the file it replaces
        # (`Uploads.held`, `Uploads.replaced`), wired by the container with the uploads.
        self.held: Callable[[Token, Node, str, str | None, bool], ContextItem | None] | None = None
        self.replaced: Callable[[Token, ContextItem, ContextItem], None] | None = None

    # -- add ------------------------------------------------------------------------------
    def add(
        self,
        *,
        body: str | None = None,
        file: Path | None = None,
        upload: UploadRecord | None = None,
        promote: bool = False,
        kind: str | None = None,
        scope: Node | None = None,
        key: str | None = None,
        tags: list[str] | None = None,
        replace: str | None = None,
        own: bool = False,
        token: Token,
        actor: str,
        principal: str,
    ) -> ContextItem:
        """One item written, `unverified`. A file whose name a file its writer is shown there
        already has raises `FileNameTaken` and writes nothing; with `replace`, that file's id,
        where it is its writer's to replace, it goes in the same block, after the new one is
        written. With `own`, only a file its writer's own upload wrote is (rest.md §4.4: a
        tool's save)."""
        if body is None and file is None and upload is None:
            raise StoreError("nothing to add")
        kind = kind or ("artifact" if file or upload else "memory")
        if kind not in KINDS:
            raise StoreError(f"unknown kind {kind!r}")
        # rest.md §4.4: one thing saved, text under a text kind and a file as an artifact.
        if sum(x is not None for x in (body, file, upload)) != 1:
            raise StoreError("one of a body, a file or an upload")
        if (kind == "artifact") != (body is None):
            raise StoreError("a file is saved as an artifact, and text under a text kind")

        # Pure capture (R11): no scope → a fresh auto-titled thread inside the inbox.
        opened_thread: Node | None = None
        if scope is None:
            inbox = self.nodes.inbox()
            assert inbox is not None
            opened_thread = Node(id=ulid(), type="thread", name="", parent=inbox.id)
            scope = opened_thread

        # remember is same-scope only (v0.3 §5): the token must cover where the write lands. A
        # token lacking `remember` gets the uncovered answer, at the same place, so neither the
        # text nor what was checked first tells the two apart (capabilities.md §6 clause 1).
        anchor = scope if opened_thread is None else self.nodes.inbox()
        covers = self.covers
        uncovered = anchor is not None and (covers is None or not covers(token, anchor))
        if not token.has("remember") or uncovered:
            raise StoreError("scope not found")  # silence-not-errors

        content: dict[str, Any] = {}
        if file is not None:
            if not valid_filename(Path(file).name):  # rest.md §4.4 item 1's character rule
                raise StoreError("a file's name holds a control, line-separator or bidi character")
            data = Path(file).read_bytes()  # read before the block; written inside it (§3.6)
            sha = BlobStore.digest(data)
            mime = mimetypes.guess_type(str(file))[0] or "application/octet-stream"
            content.update(sha256=sha, mime=mime, size=len(data), filename=Path(file).name)
            if len(data) <= self.inline_blob_limit and mime.startswith("text/"):
                exact(content, data)
            title_body = content.get("inline")
        elif upload is not None:
            # rest.md §4.4 item 3: the bytes are staged already, and promoted now where the write
            # keeps them (`Uploads.keeps`); else unaddressable until a person promotes the item.
            sha = upload["sha256"]
            content.update(sha256=sha, mime=upload["mime"], size=upload["size"],
                           filename=upload["name"])
            if promote and self.blobs.promote(sha):
                self.ledger.append("blob.put", actor=actor, principal=principal, subject=sha,
                                   scope=scope.id, size=upload["size"], mime=upload["mime"])
                if upload["size"] <= self.inline_blob_limit and upload["mime"].startswith("text/"):
                    exact(content, self.blobs.get(sha) or b"")
            elif promote and not self.blobs.exists(sha):
                # storage.md §3.6: promoted nowhere and stored nowhere, so nothing was staged.
                raise StoreError("nothing staged")
            title_body = content.get("inline")
        else:
            content["body"] = body
            title_body = body
        content["auto_title"] = self.titler.title(
            body=title_body, filename=content.get("filename"), mime=content.get("mime")
        )
        content["title_engine"] = self.titler.name

        ts = now_iso()
        item = ContextItem(
            id=ulid(),
            kind=kind,
            scope=scope.id,
            key=key,
            content=content,
            tags=tags or [],
            provenance={
                "actor": actor,
                "principal": principal,
                "client": token.client,
                "derived_from": None,
                "imported_from": None,
                "approved_by": None,
            },
            trust={"status": "unverified"},
            lifecycle={"created_at": ts, "updated_at": ts, "version": 1},
            visibility={"ring": scope.type},
        )
        # One block: the thread, the item and their entries land together, or none of them, so a
        # busy lock refuses before anything is written (storage.md §3.6; GHSA-2478-6jv5-83ff).
        with self.backend.atomic():
            # The place, or the inbox a capture opens its thread in, read again under the lock:
            # nothing lands in a place that is gone, nor where its writer, its grant read again
            # here, does not cover the place as it stands now, its parents read there too
            # (rest.md §4.8, "Where a write lands").
            landing = opened_thread.parent if opened_thread is not None else scope.id
            current = None if landing is None else self.backend.get_node(landing)
            covers_now = self.covers_now or covers
            if current is None or covers_now is None or not covers_now(token, current):
                raise StoreError("scope not found")
            # rest.md §4.4: a file's name against the files its writer is shown there, read
            # under the lock in which it is written; before a byte of it is put.
            old = None
            if (kind == "artifact" and self.held is not None and "filename" in content
                    and opened_thread is None):  # a capture's own thread holds nothing yet
                old = self.held(token, current, content["filename"], replace, own)
            elif kind != "artifact" and opened_thread is None:
                # rest.md §4.4: a text item is never refused for its title; it gets a number.
                content["auto_title"] = self.numbered(token, current, content["auto_title"])
            if file is not None:  # the bytes first, so the entries keep their order
                self.blobs.put(data)
                self.ledger.append("blob.put", actor=actor, principal=principal, subject=sha,
                                   scope=scope.id, size=len(data), mime=content["mime"])
            if opened_thread is not None:
                # rest.md §4.5's three steps: the writer's title kept to a place name's rule.
                opened_thread.name = capture_name(content["auto_title"], item.id)
                self.backend.put_node(opened_thread)
                self.ledger.append(
                    "node.create",
                    actor=actor,
                    principal=principal,
                    subject=opened_thread.id,
                    scope=opened_thread.parent,
                    type="thread",
                    auto=True,
                )
            self.backend.put(item)
            self.ledger.append(
                "item.add",
                actor=actor,
                principal=principal,
                subject=item.id,
                scope=scope.id,
                kind=kind,
                status="unverified",
                auto_title=content["auto_title"],
                **({} if old is None else {"replaces": old.id}),
            )
            if old is not None and self.replaced is not None:
                self.replaced(token, old, item)  # after the new one: it holds its bytes
        return item

    def numbered(self, token: Token, node: Node, title: str, but: str | None = None,
                 also: Collection[str] = ()) -> str:
        """`title` as a save writes it in `node`: as it is where no text item `token` is shown
        there has it, compared as names are (`name_key`); else with ` (2)` after it, or the
        first number from 2 that leaves it free, cut first where the whole would pass
        `TITLE_KEEP` (rest.md §4.4). A caller shown nothing there keeps its title. The item
        `but` is not counted; the keys in `also` count as taken (titles an act writes beside)."""
        read = self.read
        if read is None:
            return title
        titled: dict[str, list[ContextItem]] = {}
        for i in self.backend.query([node.id], kinds=BODY_KINDS):
            if i.id != but and isinstance(has := i.content.get("auto_title"), str):
                titled.setdefault(name_key(has), []).append(i)

        def taken(candidate: str) -> bool:
            return name_key(candidate) in also or any(
                read(token, i, node) for i in titled.get(name_key(candidate), ()))

        if not taken(title):
            return title
        for n in range(2, len(titled) + len(also) + 3):  # one of that many candidates is free
            tail = f" ({n})"
            candidate = title[:TITLE_KEEP - len(tail)].rstrip() + tail
            if not taken(candidate):
                return candidate
        return title

    def named(self, token: Token, node: Node, name: str,
              but: str | None = None) -> list[ContextItem]:
        """The files `token` is shown in `node` that have `name`, as the names of two places are
        compared (`name_key`): the live artifacts whose scope it is that a read of one item
        serves that token (`read`: never a quarantined one, and none without `fetch` there). A
        file its caller is not shown is not counted: no answer tells of one (rest.md §4.4). The
        item `but`, one being moved, is never counted against itself."""
        read = self.read
        if read is None:
            return []
        key = name_key(name)
        return [i for i in self.backend.query([node.id], kinds=["artifact"])
                if i.id != but and isinstance(held := i.content.get("filename"), str)
                and name_key(held) == key and read(token, i, node)]

    # -- read -----------------------------------------------------------------------------
    def get(self, item_id: str) -> ContextItem | None:
        return self.backend.get(item_id)

    def inbox_items(self) -> list[tuple[Node, ContextItem]]:
        """Everything captured but not yet wrapped: items in the inbox's auto-threads."""
        inbox = self.nodes.inbox()
        if not inbox:
            return []
        out: list[tuple[Node, ContextItem]] = []
        for thread in self.backend.list_nodes(parent=inbox.id):
            for item in self.backend.query([thread.id]):
                out.append((thread, item))
        for item in self.backend.query([inbox.id]):
            out.append((inbox, item))
        return out

    def blob_pull(
        self, item: ContextItem, *, token: Token, actor: str, principal: str
    ) -> bytes | None:
        """Artifact download IS fetch (v0.3 §5): the same capability, coverage AND serving check
        as a fetch, one silent None when any fails; the pull is its own audit event. Serving here
        is search's own predicate, so bytes never leave by a path the item itself would not: a
        quarantined or tombstoned item never, an artifact its upload's record holds staged never
        (`staged`), an unpromoted rule only to the curator (#135)."""
        if not token.has("fetch"):
            return None
        node = self.backend.get_node(item.scope)
        if node is None or self.covers is None or not self.covers(token, node):
            return None
        if item.status == "quarantined" or item.lifecycle.get("tombstoned"):
            return None
        if self.shown is None or not self.shown(token, item, node):
            return None
        if self.staged(item):  # a staged file's bytes leave by no path (storage.md §4)
            return None
        sha = item.content.get("sha256")
        if not sha:
            return None
        data = self.blobs.get(sha)
        if data is not None:
            self.ledger.append(
                "blob.pull",
                actor=actor,
                principal=principal,
                subject=item.id,
                scope=item.scope,
                sha256=sha,
                size=len(data),
            )
        return data
