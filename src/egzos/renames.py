# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""An item's rename (rest.md §4.5, v0.7 §AK, §AV (g)): an artifact's file name, a text item's
title, set in one atomic step under the write lock with the item's version and its `item.rename`.
The door's `PATCH /v1/items/{id}` calls it on both legs of its confirm."""

from __future__ import annotations

from collections.abc import Callable
from typing import TYPE_CHECKING, Any

from egzos.backends.base import mutated
from egzos.confirm import item_binding
from egzos.model import ContextItem, Token, now_iso
from egzos.serving import readable
from egzos.store.items import FileNameTaken
from egzos.store.nodes import InvalidName, valid_filename

if TYPE_CHECKING:
    from egzos.container import Container


def name_of(item: ContextItem) -> tuple[str, Any]:
    """The field a rename sets and the name the item bears now: an artifact's `filename`, every
    other kind's `auto_title` (the split `Store.add` makes)."""
    if item.kind == "artifact":
        return "filename", item.content.get("filename")
    return "title", item.content.get("auto_title")


def rename(c: Container, token: Token, item_id: str, name: str, replace: str | None = None,
           conclude: Callable[[dict[str, Any]], str | None] | None = None,
           ) -> tuple[str, dict[str, Any] | None]:
    """An item's rename, one atomic step under the write lock. A name outside an upload name's
    rule raises `InvalidName` before anything is read. Then the item and its place are read again
    by id, and the caller's grant as it stands (`refresh`): "absent" unless it is an `interactive`
    grant holding `organize` over the place of a live item that `GET /v1/items/{id}` serves it
    (`serving.readable`: `fetch` and the place covered, not quarantined, not an unverified `rule`,
    shown to it). "same" where `name` is the name it bears, as given, or where a text
    item's title would be written as it is now: nothing written. For an artifact, "name_taken"
    with the `replace` a save would be offered where another file its caller is shown there has
    the name, the item itself never counted; `replace`, that file's id where its caller could
    remove it at once, removes it in the same step. A text item's title gets a save's number.
    A verified or promoted item takes the confirm: without `conclude`, "confirm" with the first
    leg's `renames` and the `binding`; with it, a reason means "unconfirmed" and nothing is
    written. Every other item is renamed at once and `conclude` is not called. "renamed" writes
    the field, moves `lifecycle.version` and appends `item.rename` in one run on the chain."""
    if not valid_filename(name):
        raise InvalidName("invalid_request")
    with c.backend.atomic():
        item = c.backend.get(item_id)  # a tombstoned item reads as none
        node = c.backend.get_node(item.scope) if item is not None else None
        fresh = c.trust.refresh(token)
        if (item is None or node is None or fresh is None
                or fresh.principal != "interactive" or not fresh.has("organize")
                or not readable(c, fresh, item, node, covered=c.trust.covers_now(token, node))):
            return "absent", None
        field, current = name_of(item)
        if name == current:
            return "same", {"item": item}
        old = None
        if field == "filename":
            try:
                old = c.uploads.held(token, node, name, replace, but=item.id, writer=False)
            except FileNameTaken as e:
                return "name_taken", {"replace": e.replace}
            written = name
        else:
            written = c.store.numbered(token, node, name, but=item.id)
            if written == current:
                return "same", {"item": item}
        renames: dict[str, Any] = {"item": item.id, "kind": item.kind, "from": current,
                                   "to": written}
        if old is not None:
            renames["replaces"] = old.id
        found: dict[str, Any] = {
            "item": item, "renames": renames,
            # the name as given is bound, never its number, which this step works out again
            "binding": item_binding([item.id], c.backend.get, to=name,
                                    replace=old.id if old is not None else None)}
        if c.uploads.promoted(item):
            if conclude is None:
                return "confirm", found
            reason = conclude(found)
            if reason is not None:
                return "unconfirmed", {**found, "reason": reason}
        with c.ledger.run():
            item.content["filename" if field == "filename" else "auto_title"] = written
            if field == "title":
                item.content["title_engine"] = "person"
            item.lifecycle = mutated(item.lifecycle, now_iso())  # context-item.md §6
            c.backend.put(item)
            c.ledger.append("item.rename", actor=token.owner, principal=token.principal,
                            subject=item.id, scope=item.scope, kind=item.kind, field=field,
                            name=written, **{"from": current},
                            **({} if old is None else {"replaces": old.id}))
            if old is not None:
                c.uploads.replaced(token, old, item)  # after the rename: its entry names it
    return "renamed", found
