# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The place for deleted bytes (storage.md §4, v0.7 §AN): `agent_kept` is the one reading of
condition (a), "kept from an upload an agent's `Token` opened, the upload's record saying so", for
the move, the pass and the schema step's undo alike; `agent_copy` is the one reading of "a copy an
agent made", from the copy's own `item.copy` entry (`copy_entry`)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from egzos.identity import principal_of


def agent_kept(record: Mapping[str, Any]) -> bool:
    """Whether an upload record says its item's bytes were kept and an agent opened it: `promoted`
    true, and `principal` (the opener's `Token.id`) an agent's id in either spelling `principal_id`
    writes. A person's, a terminal's and a container `Token`'s id are not; nor is any record that
    was not kept."""
    return record.get("promoted") is True and (
        principal_of(record.get("principal") or "") or ("",))[0] == "agent"


def agent_copy(entry: Mapping[str, Any] | None) -> bool:
    """Whether a copy's `item.copy` entry says an agent made it: `principal` `client`, an `actor`
    of the form an agent's grant gives its token's owner (`agent:<client_id>`), and the person it
    acted for (`details.for`), which the door stamps for an agent's grant alone. A person's copy, a
    copy a person approved or confirmed, and a client container `Token`'s, whatever owner it was
    minted with, are not; nor is no entry, which reads as a person's copy."""
    if not entry or entry.get("event") != "item.copy" or entry.get("principal") != "client":
        return False
    details, actor = entry.get("details"), entry.get("actor")
    return (isinstance(actor, str) and actor.startswith("agent:") and isinstance(details, dict)
            and isinstance(details.get("for"), str) and details["for"] != "")
