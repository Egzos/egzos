# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""What this door serves (rest.md §4.6): `GET /v1/limits` and `egzos_limits` read it here, so the
two answer alike and append the same read. It is a read of config keys and constants: it sets
nothing and serves no other key. `GET /v1/items/{id}` and `egzos_get` read one item's serving rule
here too (§3, §4.7), so the tool serves no item its route would not."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from egzos._types import CONTRACT_VERSION, DoorFeature
from egzos.model import VERIFIED_ONLY_KINDS, ContextItem, Node, Token
from egzos.store.find import shown
from egzos.store.uploads import AGENT_BYTELESS_MAX, FILE_CALL_MAX_BYTES, MAX_HELD

if TYPE_CHECKING:
    from egzos.container import Container

#: rest.md §4.6: the words `GET /v1/limits` names, each only once its code runs here and every
#: condition §4.6 sets for it holds. `items.rename` and `scopes.rename` wait on their routes;
#: `grants.own` is named with the read it names, which lands after every rule it needs (§4.3).
FEATURES: tuple[DoorFeature, ...] = ("terminals.machine", "grants.own", "scopes.remove")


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
        "features": [word for word in FEATURES  # scopes.remove: rest.md §4.6, §4.8
                     if word != "scopes.remove" or c.backend.deleted_ready()],
        "upload_max_bytes": c.config_value("blobs.upload_max_bytes"),
        "inline_max_bytes": c.config_value("blobs.inline_max_bytes"),
        "uploads_held_max": MAX_HELD,
        "agent_uploads_held_max": AGENT_BYTELESS_MAX,
        "file_call_max_bytes": FILE_CALL_MAX_BYTES,
        "agent_kept_max_bytes": c.config_value("blobs.agent_kept_max_bytes"),
    }


def readable(c: Container, token: Token, item: ContextItem, node: Node) -> bool:
    """Whether `GET /v1/items/{id}` and `egzos_get` serve the item to this token (rest.md §3's
    list): never quarantined, a rule only once verified, and `fetch` over a place it covers."""
    if item.status == "quarantined":
        return False
    if item.kind in VERIFIED_ONLY_KINDS and item.status != "verified":
        return False
    return token.has("fetch") and c.trust.covers(token, node) and shown(c, token, item, node)
