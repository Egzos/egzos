# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The places a caller may list (rest.md §4.1 item 5): `GET /v1/scopes` and `egzos_places` read
them here, so the two answer alike and append the same read. The caller has already been checked
for `fetch` and the node for coverage; this lists covered places and nothing else."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from egzos.model import Node, Token, now_iso

if TYPE_CHECKING:
    from egzos.container import Container


def place(c: Container, node: Node) -> dict[str, Any]:
    """§4.1's `<node>`: the persisted node plus its computed path."""
    return {**node.to_dict(), "path": c.nodes.path(node)}


def _read(c: Container, token: Token, at: Node | None, out: list[dict[str, Any]]) -> None:
    c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                    subject=at.id if at else None, scope=at.id if at else None,
                    client=token.client, items=[], layers=[], nodes=[n["id"] for n in out],
                    withheld=0)


def children(c: Container, token: Token, node: Node) -> list[dict[str, Any]]:
    """The places directly inside `node` that `token` covers, sorted by path, as one read."""
    inside = [n for n in c.backend.list_nodes(parent=node.id) if c.trust.covers(token, n)]
    out = sorted((place(c, n) for n in inside), key=lambda n: n["path"])
    _read(c, token, node, out)
    return out


def _given(c: Container, token: Token, node: Node) -> dict[str, Any]:
    """A place the token was given, its `parent` null where the token does not cover it: a node
    above what was given is served by no read."""
    shown = place(c, node)
    above = c.backend.get_node(node.parent) if node.parent else None
    if above is None or not c.trust.covers(token, above):
        shown["parent"] = None
    return shown


def granted(c: Container, token: Token) -> list[dict[str, Any]]:
    """Every place a narrower token's grant or registration names, each that exists and it
    covers, sorted by path, as one read (rest.md §4.1 item 5, `egzos_places`)."""
    named = {s: c.backend.get_node(s) for s in token.scopes if s != "*"}
    out = sorted((_given(c, token, n) for n in named.values() if n and c.trust.covers(token, n)),
                 key=lambda n: n["path"])
    _read(c, token, None, out)
    return out


#: The places a person removes (rest.md §4.8): a project or a thread. `init`'s nodes, the inbox,
#: the personal root and `global`, are never removed.
REMOVABLE = ("project", "thread")


def _empty(c: Container, node: Node) -> bool:
    """§4.8's empty place (v0.7 §AO): no live item is in it, no live place is under it, no held or
    orphaned upload names it, no open proposal names it, and no artifact removed from it has its
    bytes in the place for deleted bytes within their 30 days (storage.md §4). Where that place
    cannot be read, the place does not count as empty."""
    b = c.backend
    if b.query([node.id]) or b.list_nodes(parent=node.id):
        return False
    if any(r["scope"] == node.id and (c.uploads.holds(r) or c.uploads.orphan(r))
           for r in b.list_uploads()):
        return False
    if any(node.id in (p.get("from"), p.get("to")) for p in b.list_proposals("open")):
        return False
    removed = [i for i in b.query([node.id], kinds=["artifact"], include_tombstoned=True)
               if isinstance(i.content.get("sha256"), str)]
    if not removed:
        return True
    try:
        if not b.deleted_ready():
            return False
        now = now_iso()
        for item in removed:
            record = b.get_deleted(item.content["sha256"])
            if record is not None and not record["purged"] and record["purge_after"] > now:
                return False
    except Exception:
        return False
    return True


def _named_for_others(c: Container, token: Token, node: Node) -> bool:
    """Whether a live grant, registration or container token serving anyone but the caller names
    `node` (rest.md §4.8, "Removing a place another's access names")."""
    me = token.owner.removeprefix("user:") if token.owner.startswith("user:") else None
    b = c.backend
    return (any(not g.get("revoked") and g["sub"] != me and node.id in g.get("scopes", [])
                for g in b.list_user_grants())
            or any(not r.get("revoked") and r["sub"] != me and node.id in r.get("scopes", [])
                   for r in b.list_agent_registrations())
            or any(t.live and node.id in t.scopes for t in b.list_tokens()))


def remove(c: Container, token: Token, node_id: str) -> str | None:
    """`DELETE /v1/scopes/{id}` (rest.md §4.8) for an `interactive` caller holding `organize` and
    `fetch`, in one step under the write lock: the node, the caller's coverage, emptiness and
    whose access names it are all read there with the removal. None where the token covers no
    live place of that id (§3's refusal); "not_empty" for a covered place that cannot go, one
    answer for every reason; "removed" once the node is marked removed (storage.md §3) and
    `node.remove` is appended."""
    with c.backend.atomic():
        node = c.backend.get_node(node_id)
        if node is None or not c.trust.covers(token, node):
            return None
        if (node.type not in REMOVABLE or not _empty(c, node)
                or _named_for_others(c, token, node)):
            return "not_empty"
        node.extra["removed_at"] = now_iso()
        c.backend.put_node(node)
        c.ledger.append("node.remove", actor=token.owner, principal=token.principal,
                        subject=node.id, scope=node.parent, type=node.type, name=node.name,
                        made_by=node.extra.get("made_by"))
    return "removed"
