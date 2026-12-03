# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""What this door serves (rest.md §4.6): `GET /v1/limits` and `egzos_limits` read it here, so the
two answer alike and append the same read. It is a read of config keys and constants: it sets
nothing and serves no other key. `GET /v1/items/{id}` and `egzos_get` read one item's serving rule
here too (§3, §4.7), so the tool serves no item its route would not."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any

from egzos._types import CONTRACT_VERSION, DoorFeature
from egzos.model import VERIFIED_ONLY_KINDS, ContextItem, Node, Token
from egzos.store.blobs import BlobStore
from egzos.store.find import shown
from egzos.store.uploads import AGENT_BYTELESS_MAX, FILE_CALL_MAX_BYTES, MAX_HELD

if TYPE_CHECKING:
    from egzos.container import Container

#: rest.md §4.6: the words `GET /v1/limits` names, each only once its code runs here and every
#: condition §4.6 sets for it holds. `items.rename` is named with its route, which moves an
#: item's version as it writes and whose confirm, like every confirm on an item, is bound to its
#: version, scope and status (§4.2 item 3); `scopes.rename` is
#: named with its route, since `GET /v1/pending` renders a proposal's paths from its ids (§4.5);
#: `scopes.remove` and `scopes.move` are named only on a store that answers the entry that made
#: a subject (§4.8); `grants.own` is named with the read it names, which lands after every rule
#: it needs (§4.3); `files.names` is named with §4.4's rule on two files of one name, the open's
#: and the item's `replace` and the item's `name`; `files.names.acts` with that rule on a move, a
#: copy and an approve, their `replace` and a copy's `name`.
FEATURES: tuple[DoorFeature, ...] = ("terminals.machine", "grants.own", "scopes.remove",
                                     "scopes.tree", "scopes.move", "scopes.rename",
                                     "files.names", "files.names.acts", "items.rename")
#: The words a store must answer the making entry for (§4.6, §4.8).
BY_MAKER: frozenset[DoorFeature] = frozenset({"scopes.remove", "scopes.move"})


def limits(c: Container, token: Token) -> dict[str, Any]:
    """To any valid token, a `client` principal's included: facts about the caller's own
    container and no secret. Reading it appends one `context.fetch` with `read: limits`."""
    c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                    client=token.client, read="limits", items=[], layers=[], withheld=0)
    return in_force(c)


def in_force(c: Container) -> dict[str, Any]:
    """The answer `limits` serves, read as it stands and appending nothing: the MCP door's file
    tools name these values in their descriptions each time the tool list is served (§4.7)."""
    return {
        "contract": CONTRACT_VERSION,
        "features": [word for word in FEATURES  # rest.md §4.6, §4.8
                     if word not in BY_MAKER or c.backend.deleted_ready()],
        "upload_max_bytes": c.config_value("blobs.upload_max_bytes"),
        "inline_max_bytes": c.config_value("blobs.inline_max_bytes"),
        "uploads_held_max": MAX_HELD,
        "agent_uploads_held_max": AGENT_BYTELESS_MAX,
        "file_call_max_bytes": FILE_CALL_MAX_BYTES,
        "agent_kept_max_bytes": c.config_value("blobs.agent_kept_max_bytes"),
    }


def readable(c: Container, token: Token, item: ContextItem, node: Node, *,
             covered: bool | None = None) -> bool:
    """Whether `GET /v1/items/{id}` and `egzos_get` serve the item to this token (rest.md §3's
    list): never quarantined, a rule only once verified, and `fetch` over a place it covers.
    `covered`, where given, is `TrustEngine.covered`'s answer for `node`, read in the same block."""
    if item.status == "quarantined":
        return False
    if item.kind in VERIFIED_ONLY_KINDS and item.status != "verified":
        return False
    return (token.has("fetch") and (c.trust.covers(token, node) if covered is None else covered)
            and shown(c, token, item, node))


def exact_inline(content: Mapping[str, Any]) -> str | None:
    """`inline` only when exact (context-item.md §3; #407): its UTF-8 encoding hashes to
    `content.sha256`, so a lossy copy an older container stored reads as bytes by grant. `None`
    is "none"; `""` is an empty file's. Hashes at most `blobs.inline_max_bytes`, caching nothing."""
    text = content.get("inline")
    if not isinstance(text, str):
        return None
    try:
        data = text.encode("utf-8")
    except UnicodeEncodeError:  # a lone surrogate: no bytes it could be
        return None
    if content.get("size") not in (None, len(data)):
        return None  # the cheap check first; the digest decides
    return text if BlobStore.digest(data) == content.get("sha256") else None


def without_lossy_inline(item: dict[str, Any]) -> dict[str, Any]:
    """The item as served: an `inline` not exact is left off in a new `content` (rest.md §6)."""
    content = item.get("content") or {}
    if item.get("kind") != "artifact" or "inline" not in content:
        return item
    if exact_inline(content) is not None:
        return item
    return {**item, "content": {k: v for k, v in content.items() if k != "inline"}}
