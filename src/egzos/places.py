# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The places a caller may list (rest.md §4.1 item 5): `GET /v1/scopes` and `egzos_places` read
them here, so the two answer alike and append the same read. The caller has already been checked
for `fetch` and the node for coverage; this lists covered places and nothing else."""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import replace
from typing import TYPE_CHECKING, Any

from egzos.backends.base import item_row, tombstoned
from egzos.identity import admin_over_all
from egzos.model import ContextItem, Node, Token, now_iso
from egzos.store.nodes import InvalidName, name_key, valid_name

if TYPE_CHECKING:
    from egzos.container import Container


def place(c: Container, node: Node, known: dict[str, Node] | None = None) -> dict[str, Any]:
    """§4.1's `<node>`: the persisted node plus its computed path (`known` as for `ancestors`)."""
    return {**node.to_dict(), "path": c.nodes.path(node, known)}


def _read(c: Container, token: Token, at: Node | None, out: list[dict[str, Any]]) -> None:
    c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                    subject=at.id if at else None, scope=at.id if at else None,
                    client=token.client, items=[], layers=[], nodes=[n["id"] for n in out],
                    withheld=0)


def children(c: Container, token: Token, node: Node) -> list[dict[str, Any]]:
    """The places directly inside `node` that `token` covers, sorted by path, as one read."""
    kids, known = c.backend.list_nodes(parent=node.id), {node.id: node}
    shown = c.trust.covered(token, kids, known)  # the path up is read once for every child
    out = sorted((place(c, n, known) for n in kids if n.id in shown), key=lambda n: n["path"])
    _read(c, token, node, out)
    return out


def _given(c: Container, token: Token, node: Node, known: dict[str, Node]) -> dict[str, Any]:
    """A place the token was given, its `parent` null where the token does not cover it: a node
    above what was given is served by no read. `known` holds the places read for the listing."""
    shown = place(c, node, known)
    above = (known.get(node.parent) or c.backend.get_node(node.parent)) if node.parent else None
    if above is None or above.id not in c.trust.covered(token, [above], known):
        shown["parent"] = None
    return shown


def granted(c: Container, token: Token) -> list[dict[str, Any]]:
    """Every place a narrower token's grant or registration names, each that exists and it
    covers, sorted by path, as one read (rest.md §4.1 item 5, `egzos_places`)."""
    named = {s: c.backend.get_node(s) for s in token.scopes if s != "*"}
    live, known = [n for n in named.values() if n], {}
    shown = c.trust.covered(token, live, known)  # the places' parents are read once for all
    out = sorted((_given(c, token, n, known) for n in live if n.id in shown),
                 key=lambda n: n["path"])
    _read(c, token, None, out)
    return out


def tree(c: Container, token: Token, node: Node | None) -> dict[str, Any]:
    """`GET /v1/scopes?tree=1` (rest.md §4.1 item 5): every place the walk of today's listings
    finds from its start, each once, from one read of the places. The start is `node`; with none,
    the personal root for a token over everything, and for a narrower one the places `granted`
    lists, each served as there. Coverage and paths come from that one read; the places are
    sorted by path, then id, and every one is served: the list is complete, as every list is."""
    every = c.backend.list_nodes()
    known = {n.id: n for n in every}
    under: dict[str | None, list[Node]] = {}
    for n in every:
        under.setdefault(n.parent, []).append(n)
    given = node is None and "*" not in token.scopes
    start = None if given else node or c.nodes.user_root()
    if start is None:
        level = [known[s] for s in dict.fromkeys(token.scopes) if s in known]
    else:
        known.setdefault(start.id, start)
        level = under.get(start.id, [])
    top, found = {n.id for n in level}, {}
    while level:  # breadth first through covered places, each once, as the walk asks
        shown = c.trust.covered(token, level, known)
        fresh = list({n.id: n for n in level if n.id in shown and n.id not in found}.values())
        found.update((n.id, n) for n in fresh)
        level = [k for n in fresh for k in under.get(n.id, [])]
    out = sorted((_given(c, token, n, known) if given and n.id in top else place(c, n, known)
                  for n in found.values()), key=lambda n: (n["path"], n["id"]))
    at = start.id if start else None
    c.ledger.append("context.fetch", actor=token.owner, principal=token.principal, subject=at,
                    scope=at, client=token.client, read="tree", places=len(out), items=[],
                    layers=[], withheld=0)
    return {"nodes": out}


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


def _named_for_others(c: Container, token: Token, ids: set[str]) -> list[str]:
    """The live grants, registrations and container tokens serving anyone but the caller that
    name a place of `ids` (rest.md §4.8, "Removing a place another's access names")."""
    me = token.owner.removeprefix("user:") if token.owner.startswith("user:") else None
    b = c.backend
    return sorted(
        [f"grant:{g['sub']}" for g in b.list_user_grants()
         if not g.get("revoked") and g["sub"] != me and ids & set(g.get("scopes", []))]
        + [f"registration:{r['client_id']}:{r['sub']}" for r in b.list_agent_registrations()
           if not r.get("revoked") and r["sub"] != me and ids & set(r.get("scopes", []))]
        + [f"token:{t.id}" for t in b.list_tokens() if t.live and ids & set(t.scopes)])


_UNREAD: Any = object()


def maker(backend: Any, subject: str, entry: Any = _UNREAD) -> str | None:
    """Who made a place, or whose an item is (rest.md §4.8), read from the entry that made it
    alone, `node.create`, `item.add` or `item.copy`, the earliest the chain's index on `subject`
    finds: the person who is its actor (`user:<sub>`, from a browser or a terminal), or, for an
    agent's entry, the person in its `details.for`. The container's own `self`, any other actor,
    no entry, an entry that cannot be read and a store with no such index have no maker: None.
    What a caller writes (an item's `provenance`, a node's `extra`) is never read here. `entry`,
    where given, is that entry as already read (`makers`), None where there is none."""
    if entry is _UNREAD:
        try:
            entry = backend.copy_entry(subject, made=True)
        except Exception:  # noqa: BLE001 - not read, so no maker
            return None
    if not isinstance(entry, dict) or entry.get("subject") != subject:
        return None
    actor, details = entry.get("actor"), entry.get("details")
    if entry.get("principal") == "interactive" and isinstance(actor, str) \
            and actor.startswith("user:") and len(actor) > 5:
        return actor
    person = details.get("for") if isinstance(details, dict) else None
    if (entry.get("principal") == "client" and isinstance(actor, str)
            and actor.startswith("agent:") and isinstance(person, str)
            and person.startswith("user:") and len(person) > 5):
        return person
    return None


def makers(backend: Any, subjects: list[str]) -> dict[str, str | None]:
    """`maker` of each of `subjects`, their entries read with one `copy_entries`; where that read
    fails, none has a maker."""
    try:
        entries = backend.copy_entries(subjects, made=True)
    except Exception:  # noqa: BLE001 - not read, so no maker
        return dict.fromkeys(subjects)
    return {s: maker(backend, s, entries.get(s)) for s in subjects}


#: The bound on one removal (rest.md §4.8), constants of the door as §4.4's are: the items and
#: the places it removes, the place itself counted, and the files of agents it may record for
#: the place for deleted bytes. The items and the places
#: come from timing the second request of a removal of notes, the database about 7 ms away a round
#: trip: 2,000 notes in 100 places took about 1.2 seconds, in 200 places close to two. An agent's
#: kept file costs no storage request in the step, its record written with the others' in one
#: call: the door's pass copies it after the COMMIT, one file a turn. 200 of them took about 0.7
#: seconds through the same relay and 500 about 1.3, growing about 2 ms a file. The item bytes
#: bound the documents one removal writes, each counted as the store writes it: 64 notes at their
#: largest.
REMOVE_MAX_ITEMS = 2000
REMOVE_MAX_ITEM_BYTES = 16 * 1024 * 1024
REMOVE_MAX_PLACES = 100
REMOVE_MAX_ASIDE_FILES = 500
#: How far the removal reads past the bound: a place with more places or items than these has
#: its places and items listed and nothing more read of it, and is answered `409` with no counts
#: (rest.md §4.8).
REMOVE_READ_PLACES = 2 * REMOVE_MAX_PLACES
REMOVE_READ_ITEMS = 2 * REMOVE_MAX_ITEMS


def survey(c: Container, token: Token, node: Node) -> dict[str, Any] | None:
    """What removing `node`, a place that holds things, would remove (rest.md §4.8): on the second
    leg read under the caller's write lock, with the removal; None where a rule under which a
    place is never removed refuses it: the caller did not make it, or a live place under it or a
    live item in it or under it is not the caller's or not one the caller can read, or another's
    access names it or a place under it. Otherwise the places under it (deepest first), its live
    items, the caller's own held or orphaned uploads naming them, the `removes` counts, whether
    the bound is passed, and the digest the confirm is bound to (§4.2 item 3). A place with more
    places or items under it than the reading limits is read no further: `over` with no
    `removes`."""
    from egzos.serving import readable

    b, me = c.backend, token.owner
    if node.type not in REMOVABLE or maker(b, node.id) != me:
        return None
    under: list[Node] = []
    level = [node]
    past = {"over": True, "removes": None}
    while level:
        level = [n for p in level for n in b.list_nodes(parent=p.id)]
        under.extend(level)
        if len(under) >= REMOVE_READ_PLACES:
            return past
    nodes = {n.id: n for n in [node, *under]}
    if any(n.type not in REMOVABLE for n in under):
        return None
    items: list[ContextItem] = b.query(list(nodes))
    if len(items) > REMOVE_READ_ITEMS:
        return past
    made = makers(b, [*(n.id for n in under), *(i.id for i in items)])
    if any(made[n.id] != me for n in under):
        return None
    covered = c.trust.covered(token, nodes.values()) if items else set()
    if any(made[i.id] != me or not readable(c, token, i, nodes[i.scope],
                                            covered=i.scope in covered) for i in items):
        return None
    if _named_for_others(c, token, set(nodes)):
        return None  # ending another's access with a removal is not built: never removed here
    uploads = [r for r in b.list_uploads() if r["scope"] in nodes and r["item"] is None
               and (c.uploads.holds(r) or c.uploads.orphan(r)) and c.uploads.answers_to(token, r)]
    kept = [i for i in items if i.kind == "artifact"
            and i.provenance.get("principal") == "client" and not c.uploads.promoted(i)]
    written = written_bytes(items)
    bound = {"node": node.id,
             "places": sorted(nodes),
             "items": sorted([i.id, i.lifecycle.get("version"), i.scope, i.status] for i in items),
             "uploads": sorted(r["id"] for r in uploads), "others": []}
    return {
        "node": node, "under": under[::-1], "items": items, "uploads": uploads,
        "removes": {"node": node.id, "type": node.type, "name": node.name,
                    "places": len(under), "items": len(items)},
        "over": (len(items) > REMOVE_MAX_ITEMS or len(nodes) > REMOVE_MAX_PLACES
                 or written > REMOVE_MAX_ITEM_BYTES or len(kept) > REMOVE_MAX_ASIDE_FILES),
        "binding": hashlib.sha256(json.dumps(bound, sort_keys=True).encode()).hexdigest(),
    }


def written_bytes(items: list[ContextItem]) -> int:
    """The bytes of the documents a removal of `items` writes (rest.md §4.8): each item's record
    as its tombstone leaves it, in the store's own text for a document (`item_row`), encoded."""
    now = now_iso()
    return sum(len(item_row(tombstoned(i, now))[-1].encode()) for i in items)


class Unremoved(Exception):
    """A removal that cannot finish: everything it wrote rolls back with the block."""


def _mark(c: Container, token: Token, node: Node, *, write: bool = True) -> None:
    node.extra["removed_at"] = now_iso()
    if write:
        c.backend.put_node(node)
    c.ledger.append("node.remove", actor=token.owner, principal=token.principal,
                    subject=node.id, scope=node.parent, type=node.type, name=node.name,
                    made_by=node.extra.get("made_by"))


def remove_all(c: Container, token: Token, found: dict[str, Any]) -> None:
    """The second leg's removal, inside the caller's block (rest.md §4.8): each item as
    `DELETE /v1/items/{id}` removes one (`Uploads.tombstone_all`, handed the items and places
    `found` read in this block), but an agent's kept file only recorded for the place for deleted
    bytes, each of the caller's uploads `found` names as `DELETE /v1/uploads/{id}` discards one,
    then each place marked removed with `node.remove`, the places under it first and the place
    last, written with one `put_nodes`, the entries one run on the chain. Any failure raises and
    the block rolls back. Once the block commits the door's pass is woken (`Container.wake`), which
    copies the files recorded; a container with no pass running copies them at its next open."""
    nodes = {n.id: n for n in [*found["under"], found["node"]]}
    with c.ledger.run():
        if not c.uploads.tombstone_all(token, found["items"], nodes):
            raise Unremoved
        for record in found["uploads"]:
            if not c.uploads.discard(token, record["id"], admin=False):
                raise Unremoved
        marked = [*found["under"], found["node"]]
        for place in marked:
            _mark(c, token, place, write=False)
        c.backend.put_nodes(marked)
    c.backend.after_commit(c.wake)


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
                or _named_for_others(c, token, {node.id})):
            return "not_empty"
        _mark(c, token, node)
    return "removed"


def under(node: Node, parent: Node) -> Node:
    """`node` as it would stand under `parent`: its parent alone changed, nothing written."""
    return replace(node, parent=parent.id)


def _seen(c: Container, token: Token) -> set[str]:
    """The grants and registrations, by token id, a caller may see under rest.md §4.3: every one
    for a person with `admin` over `["*"]`, and otherwise the agents serving the caller."""
    everyone = c.trust.principals()
    sub = getattr(token, "sub", None)
    if sub and token.principal == "interactive" and token.has("admin") and "*" in token.scopes:
        return {t.id for t in everyone}
    return {t.id for t in everyone
            if sub and t.principal == "client" and getattr(t, "sub", None) == sub}


def examine(c: Container, token: Token, node: Node, to: Node,
            check: Callable[[Token, Node], bool] | None = None,
            holds: Token | None = None) -> str | dict[str, Any]:
    """What moving the thread `node` into the project `to` would do (rest.md §4.8, "Moving a
    thread"), read by the first request and again under the write lock by the second, `check`
    then the caller's grant as it stands there (`covers_now`). "absent" where the caller does not
    cover both (§3's refusal); "same" where `to` is its parent (a read); "cannot_move", one answer
    for every rule that refuses: not a thread in a project or the inbox, a place under it, a
    destination that is not a project or holds the thread, a thread the caller did not make, an
    item in it not the caller's or not readable by the caller, more items than one removal
    touches; "name_taken" where `to` has a live thread of its name, to a grant holding `fetch`
    (otherwise "cannot_move", which the door does not reach: `move` answers "absent" to a grant
    without `fetch`); "short" where it widens and the caller lacks `publish` (§3's
    refusal). Otherwise who newly sees it, who no longer does, `loses`, the first leg's `moves`
    and the digest the confirm is bound to, who newly sees it and who no longer does
    included. `holds`, the grant as read under the lock, answers
    every capability read."""
    from egzos.serving import readable

    b, me = c.backend, token.owner
    check = check or c.trust.covers
    holds = holds or token
    if not check(token, node) or not check(token, to):
        return "absent"
    if to.id == node.parent:
        return "same"
    above = b.get_node(node.parent) if node.parent else None
    if (node.type != "thread" or to.type != "project"
            or above is None or above.type not in ("project", "inbox")
            or node.id in {n.id for n in c.nodes.ancestors(to)}
            or b.list_nodes(parent=node.id) or maker(b, node.id) != me):
        return "cannot_move"
    items: list[ContextItem] = b.query([node.id])
    if len(items) > REMOVE_MAX_ITEMS:
        return "cannot_move"
    made = makers(b, [i.id for i in items])
    covered = c.trust.covers(holds, node)  # once: every item of the thread sits in it
    if any(made[i.id] != me or not readable(c, holds, i, node, covered=covered) for i in items):
        return "cannot_move"
    key = name_key(node.name)  # a thread of its name in `to` (v0.7 §AQ; rest.md §4.8, "A name")
    if any(n.id != node.id and name_key(n.name) == key
           for n in b.list_nodes(parent=to.id, type="thread")):
        return "name_taken" if holds.has("fetch") else "cannot_move"
    before, after, newly = c.trust.delta(node, under(node, to))
    if newly and not holds.has("publish"):
        return "short"
    kept = {a["token"] for a in after}
    lost = [a for a in before if a["token"] not in kept]
    seen = _seen(c, holds)
    bound = {"node": node.id, "from": node.parent, "to": to.id, "places": [],
             "items": sorted([i.id, i.lifecycle.get("version"), i.scope, i.status] for i in items),
             "newly": sorted(a["token"] for a in newly), "lost": sorted(a["token"] for a in lost)}
    return {
        "node": node, "to": to, "from": node.parent, "items": items, "newly": newly, "lost": lost,
        "loses": sum(1 for a in lost if a["token"] in seen),
        "moves": {"node": node.id, "name": node.name, "from": node.parent, "to": to.id,
                  "items": len(items)},
        "binding": hashlib.sha256(json.dumps(bound, sort_keys=True).encode()).hexdigest(),
    }


def move(c: Container, token: Token, node_id: str, to_id: str,
         conclude: Callable[[dict[str, Any]], str | None] | None = None,
         ) -> tuple[str, dict[str, Any] | None]:
    """The move of a thread (rest.md §4.8), one atomic step under the write lock: the thread and
    the project read again by id, every rule of `examine` run again there on the caller's grant
    as it stands (`refresh`: an `interactive` caller holding `organize` and `fetch`, else
    "absent"), and the delta recomputed. Where nobody new would see it, the thread is written
    with its new parent and nothing else, then `gate.pass.silent` and `node.move` in one run on
    the chain: "moved". Where someone would, nothing is written without `conclude`: "confirm".
    Given `conclude` (the confirm's check, a second leg), it decides whatever the delta now is:
    None and the move follows, its gate entry `gate.pass.confirmed` where someone newly sees it
    and `gate.pass.silent` where nobody does, or a reason and nothing moves: "unconfirmed". Any
    other answer of `examine` is returned."""
    with c.backend.atomic():
        node, to = c.backend.get_node(node_id), c.backend.get_node(to_id)
        if node is None or to is None:
            return "absent", None
        fresh = c.trust.refresh(token)
        if (fresh is None or fresh.principal != "interactive"
                or not fresh.has("organize") or not fresh.has("fetch")):
            return "absent", None
        found = examine(c, token, node, to, check=c.trust.covers_now, holds=fresh)
        if isinstance(found, str):
            return found, ({"node": node} if found == "same" else None)
        widens = bool(found["newly"])
        if widens or conclude is not None:
            if conclude is None:
                return "confirm", found
            reason = conclude(found)
            if reason is not None:
                return "unconfirmed", {**found, "reason": reason}
        kw = {"actor": token.owner, "principal": token.principal, "subject": node.id,
              "scope": to.id}
        with c.ledger.run():
            c.backend.put_node(under(node, to))
            if widens:
                c.ledger.append("gate.pass.confirmed", **kw, act="move",
                                step_up=c.confirm.last_step_up_seq(),
                                audience_delta=[a["token"] for a in found["newly"]])
            else:
                c.ledger.append("gate.pass.silent", **kw, audience_delta="none",
                                from_=node.parent, reset=[])
            c.ledger.append("node.move", **kw, type=node.type, name=node.name,
                            **{"from": node.parent}, to=to.id)
    return "moved", found


#: The places a person renames (rest.md §4.5): a project or a thread. The inbox, the personal root
#: and `global` are never renamed. Its own set: the name rule's types are `UNIQUE_NAMED`.
RENAMABLE = frozenset({"project", "thread"})


def rename_binding(node: Node, name: str) -> str:
    """The digest a place's rename is bound to (rest.md §4.5): the node's id, its name as read and
    the new name as given, the raw strings, never their compared form (`name_key`)."""
    bound = {"node": node.id, "from": node.name, "to": name}
    return hashlib.sha256(json.dumps(bound, sort_keys=True).encode()).hexdigest()


def rename(c: Container, token: Token, node_id: str, name: str,
           conclude: Callable[[dict[str, Any]], str | None] | None = None,
           ) -> tuple[str, dict[str, Any] | None]:
    """A place's rename (rest.md §4.5), one atomic step under the write lock. A name of the wrong
    shape raises `InvalidName` before anything is read. Then the node is read again by id and the
    caller's grant as it stands (`refresh`): "absent" unless it is an `interactive` grant holding
    `organize` and `fetch` and `admin` over the whole container (`admin_over_all`) that covers a
    live project or thread of that id. "same" where `name` is its name as given: nothing written.
    "name_taken" where a live place of its type beside it, itself aside, has the same name as
    `name_key` compares names: nothing written. Otherwise, with no `conclude`, "confirm" with the
    first leg's `renames` and the `binding` (`rename_binding`); with `conclude` (the second leg),
    a reason means "unconfirmed" and nothing is written, and None writes the node with its new
    name and appends `node.rename` in one run on the chain: "renamed"."""
    if not valid_name(name):
        raise InvalidName("invalid_request")
    with c.backend.atomic():
        node = c.backend.get_node(node_id)
        fresh = c.trust.refresh(token)
        if (node is None or node.type not in RENAMABLE or fresh is None
                or not admin_over_all(fresh) or not fresh.has("organize")
                or not fresh.has("fetch") or not c.trust.covers_now(token, node)):
            return "absent", None
        if name == node.name:
            return "same", {"node": node}
        key = name_key(name)
        if any(n.id != node.id and name_key(n.name) == key
               for n in c.backend.list_nodes(parent=node.parent, type=node.type)):
            return "name_taken", None
        found = {"node": node,
                 "renames": {"node": node.id, "type": node.type, "from": node.name, "to": name},
                 "binding": rename_binding(node, name)}
        if conclude is None:
            return "confirm", found
        reason = conclude(found)
        if reason is not None:
            return "unconfirmed", {**found, "reason": reason}
        with c.ledger.run():
            c.backend.put_node(replace(node, name=name))
            c.ledger.append("node.rename", actor=token.owner, principal=token.principal,
                            subject=node.id, scope=node.parent, type=node.type,
                            name=name, **{"from": node.name})
    return "renamed", found
