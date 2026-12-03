# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
The CLI — first surface, doubles as the test harness (v0.3 §10). Daily one-worders: fetch, add,
ls, serve, find; noun-verb for the rest; --json everywhere; sticky scope (v0.4 §9).

Walking skeleton verbs: init · whoami · add · ls · fetch · find · cd · pwd · mk · mv · trust
(pending / approve / deny / quarantine) · token (create / ls) · audit (tail / verify) · serve --mcp.
`%n` handles act on the numbered results of the last `find` and resolve to real ids underneath.
"""

from __future__ import annotations

import json
import logging
import os
import shlex
import shutil
import subprocess
import sys
import traceback
from pathlib import Path
from typing import Any

import typer

from egzos._term import safe
from egzos._types import CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY, StorageBusy
from egzos.backends.base import malformed
from egzos.confirm import item_binding
from egzos.container import OWNER, Container, HomeBindingError, default_home
from egzos.identity import ConfigError, LastAdmin
from egzos.model import ContextItem, Node
from egzos.serving import without_lossy_inline
from egzos.store.items import FileNameTaken, StoreError
from egzos.store.nodes import AmbiguousRef, NameTaken, StructureError, valid_name
from egzos.trust import GRANT_KEY_FILE, TrustError, said

#: The command this program installs. The cloud's command line is a different program, `egzos`.
PROG = "egzoscore"
#: The name `connect` registers the server under in an agent's configuration. It stays `egzos`
#: (the product's name), so a second `connect` replaces the first entry and adds no other.
MCP_NAME = "egzos"

log = logging.getLogger(__name__)

app = typer.Typer(
    add_completion=False, no_args_is_help=False, help="egzoscore — your context, your container."
)
trust_app = typer.Typer(help="Trust: pending queue, promotion, quarantine.")
audit_app = typer.Typer(help="Audit: the hash-chained ledger.")
token_app = typer.Typer(help="Tokens: client principals and their capabilities.")
config_app = typer.Typer(help="Config: the container's settings (container.md §8).")
credential_app = typer.Typer(help="Credentials: the Face ID / Touch ID keys people confirm with.")
grant_app = typer.Typer(help="Grants: people who sign in at your provider and may use this.")
blob_app = typer.Typer(help="Blobs: the key that signs download grants and upload addresses.")
deleted_app = typer.Typer(help="Deleted files: what the 30-day erase would record (v0.7 §AW).")
app.add_typer(trust_app, name="trust")
app.add_typer(audit_app, name="audit")
app.add_typer(token_app, name="token")
app.add_typer(config_app, name="config")
app.add_typer(grant_app, name="grant")
app.add_typer(credential_app, name="credential")
app.add_typer(blob_app, name="blob")
app.add_typer(deleted_app, name="deleted")

_state: dict[str, Any] = {"json": False}


# -- helpers -----------------------------------------------------------------------------------
def _out(payload: Any, human: str | None = None) -> None:
    """Everything the CLI prints goes through here, and through `safe`: stored text is data, and
    a control character in it would be a command to the terminal. JSON escapes C0 itself."""
    if _state["json"]:
        typer.echo(safe(json.dumps(payload, indent=2, ensure_ascii=False, default=str), json=True))
    elif human is not None:
        typer.echo(safe(human))


class _Malformed(Exception):
    """A request string holds U+0000 or is not well-formed Unicode: `main` answers as rest.md §3
    has it, as for an argument."""


def _fail(msg: str, code: int = 1) -> None:
    _out({"error": msg}, msg)
    raise typer.Exit(code)


def _container() -> Container:
    """The container this command runs on, closed when the command ends, as a door's command ends
    once its server shuts down: a bound home then records the newest entry it has seen
    (storage.md §3.7)."""
    try:
        c = Container()
    except HomeBindingError as e:  # its message names the case and the variable, never its value
        _fail(str(e), 2)
    if (ctx := _state.get("ctx")) is not None:
        ctx.call_on_close(c.close)
    return c


def _scope_file() -> Path:
    return Path.cwd() / ".egzos"


def _resolve(c: Container, ref: str, token) -> Node | None:
    """`resolve_ref`, with an ambiguous tail refused and the matching scopes named — all of them
    ones this token can see — so the caller can give a longer path or the id."""
    try:
        return c.nodes.resolve_ref(ref, token)
    except AmbiguousRef as e:
        _fail(f"{ref} {e} — give more of the path, or the id")


def _sticky_scope(c: Container) -> Node | None:
    """Sticky scope per shell/project: the `.egzos` file in the working directory (v0.3 §4).
    Only a file is one: in the home directory `.egzos` is the container itself, a directory."""
    f = _scope_file()
    if f.is_file():
        return _resolve(c, f.read_text().strip(), c.require_token())
    return None


def _scope_or(c: Container, ref: str | None, default: Node | None) -> Node | None:
    """Resolve a scope as the shell's token sees it: an uncovered scope is "scope not found",
    exactly like an absent one (silence-not-errors), on every verb that takes a scope."""
    if ref:
        node = _resolve(c, ref, c.require_token())
        if not node:
            _fail("scope not found")
        return node
    return _sticky_scope(c) or default


def _find_map(c: Container, token) -> Path:
    """`%n` belongs to the principal whose `find` produced it: one map per token, so no other
    principal's `find` can retarget what the owner's `%n` names."""
    return c.home / f"last-find-{token.id}.json"


def _item_ref(c: Container, ref: str):
    """Exact ids for machines, `%n` for humans (v0.3 §4); `%n` resolves to the real id."""
    token = c.require_token()
    if ref.startswith("%"):
        f = _find_map(c, token)
        if not f.exists():
            _fail("no previous `find` to take %n from")
        mapping = json.loads(f.read_text())
        real = mapping.get(ref[1:])
        if not real:
            _fail(f"{ref} is not in the last find")
        ref = real
    item = c.store.get(ref)
    node = c.backend.get_node(item.scope) if item else None
    if not item or not node or not c.trust.covers(token, node):
        _fail("not found")  # silence-not-errors: the same answer whether absent or out of scope
    return item


def _owner(c: Container, what: str):
    """The owner's views and acts: the interactive principal only. A client principal sees what its
    scopes cover through `fetch` / `find` / `ls`, never the whole container."""
    token = c.require_token()
    if token.principal != "interactive":
        _fail(f"{what} is the owner's; a client principal sees only what its scopes cover")
    return token


def _p(c: Container, node_id: str) -> str:
    node = c.backend.get_node(node_id)
    return c.nodes.path(node) if node else node_id


@app.callback()
def _root(
    ctx: typer.Context,
    json_: bool = typer.Option(False, "--json", help="Machine-readable output on every command."),
):
    _state["json"] = json_
    _state["ctx"] = ctx  # what `_container` opens is closed when this invocation ends
    # Registered first, so it runs last, after those closes: the context does not outlive its
    # invocation, and a later `_container()` never registers a close on one that has ended.
    ctx.call_on_close(lambda: _state.pop("ctx", None))


# -- init / whoami ------------------------------------------------------------------------
@app.command()
def init():
    """Create the container: roots, inbox, the owner's interactive token."""
    c = _container()
    token = c.init()
    roots = {
        "user": c.nodes.path(c.nodes.user_root()),
        "global": c.nodes.path(c.nodes.global_root()),
    }
    _out(
        {"home": str(c.home), "roots": roots, "token": token.id},
        f"container at {c.home}\nroots: {roots['user']}  ·  {roots['global']}  ·  "
        "inbox under user:self\n"
        f"interactive token {token.id[:8]}… in the keychain stand-in ({c.home / 'keychain.json'})",
    )


@app.command()
def whoami():
    """Which principal and capabilities this shell holds."""
    c = _container()
    token = c.require_token()
    _out(
        token.to_dict(),
        f"{token.owner} · principal={token.principal} · client={token.client} · "
        f"capabilities={','.join(token.capabilities)} · scopes={','.join(token.scopes)}",
    )


# -- capture ------------------------------------------------------------------------------
@app.command()
def add(
    what: str = typer.Argument(
        ..., help="Text to remember, ./file for an artifact, or - for stdin."
    ),
    kind: str | None = typer.Option(None, "--kind", "-k"),
    key: str | None = typer.Option(None, "--key", help="Enables cross-scope override."),
    tag: list[str] = typer.Option([], "--tag", "-t"),
    scope: str | None = typer.Option(
        None, "--scope", "-s", help="Node id or path; default: inbox."
    ),
    replace: bool = typer.Option(
        False, "--replace", help="Replace the file of that name there, where it is yours to."
    ),
):
    """Capture. No scope → the inbox, in a fresh auto-titled thread. Lands unverified."""
    c = _container()
    token = c.require_token()
    node = _scope_or(c, scope, None)
    body: str | None = None
    file: Path | None = None
    if what == "-":
        body = sys.stdin.read()
        if malformed(body):  # read past `main`'s check of the arguments, so checked here
            raise _Malformed
    elif Path(what).is_file():
        file = Path(what)
    else:
        body = what
    def save(over: str | None = None) -> ContextItem:
        return c.store.add(body=body, file=file, kind=kind, scope=node, key=key, tags=tag,
                           replace=over, token=token, actor=OWNER, principal=token.principal)

    try:
        try:
            item = save()
        except FileNameTaken as taken:  # rest.md §4.4: the file a save could replace, by its id
            if not (replace and taken.replace):
                raise
            item = save(taken.replace)
    except StoreError as e:
        _fail(str(e))
    except FileNameTaken as taken:  # two files in one place do not have the same name
        _fail("a file of that name is already there: give it another name"
              + (", or pass --replace" if taken.replace and not replace else ""))
    _out(
        item.to_dict(),
        f"{item.id}  {item.kind:<10} unverified  {_p(c, item.scope)}\n"
        f"  “{item.content['auto_title']}”",
    )


@app.command()
def ls(
    inbox: bool = typer.Option(
        False, "--inbox", help="The incoming bucket (default when no scope)."
    ),
    scope: str | None = typer.Option(None, "--scope", "-s"),
):
    """List items. `ls --inbox` is the capture queue."""
    if inbox and scope:
        _fail("--inbox lists the capture queue, which has no scope: pass one of --inbox, --scope")
    c = _container()
    token = c.require_token()
    # A token without `fetch` gets what a token covering nothing gets (capabilities.md §6): a
    # named scope is not found, before the name is resolved, and the capture queue is empty.
    reads = token.has("fetch")
    if scope and not reads:
        _fail("scope not found")
    node = _scope_or(c, scope, None) if reads else None
    if node and not c.trust.covers(token, node):
        _fail("scope not found")  # the same answer as a scope that does not exist
    if node and not inbox:
        rows = [(node, i) for i in c.backend.query([node.id])]
    else:
        rows = [(n, i) for n, i in c.store.inbox_items() if reads and c.trust.covers(token, n)]
    held = len(rows)
    if token.principal != "interactive":
        # A client is SERVED, never shown the store: the same policy as fetch — rules
        # verified-only everywhere, quarantined never, each layer's serving policy.
        rows = [(n, i) for n, i in rows if c.resolver.serve(i, n)]
    c.ledger.append(
        "context.fetch",
        actor=OWNER,
        principal=token.principal,
        subject=node.id if node and not inbox else None,
        scope=node.id if node and not inbox else None,
        client=token.client,
        view="ls" if node and not inbox else "ls --inbox",
        items=[i.id for _, i in rows],
        layers=[],
        withheld=held - len(rows),  # what the serving policy kept back, as the door records it
    )
    paths: dict[str, str] = {}  # each place's path, worked out once for the listing
    for n, _ in rows:
        if n.id not in paths:
            paths[n.id] = c.nodes.path(n)
    _out(
        [
            {"scope": n.id, "path": paths[n.id], **without_lossy_inline(i.to_dict())}
            for n, i in rows
        ],
        "\n".join(
            f"{i.id}  {i.kind:<10} {i.status:<10} {paths[n.id]}  "
            f"“{i.content.get('auto_title', '')}”"
            for n, i in rows
        )
        or "(empty)",
    )


# -- resolve --------------------------------------------------------------------------------
@app.command()
def fetch(
    scope: str | None = typer.Argument(
        None, help="Node id or path; default: sticky scope, then user:self."
    ),
    kind: list[str] = typer.Option([], "--kind", "-k"),
    key: str | None = typer.Option(None, "--key"),
    no_global: bool = typer.Option(False, "--no-global"),
):
    """Read merged context for a scope: the chain, innermost first, most-specific-wins."""
    c = _container()
    token = c.require_token()
    node = _scope_or(c, scope, c.nodes.user_root())
    r = c.resolver.resolve(
        node, token=token, actor=OWNER, kinds=kind or None, key=key, include_global=not no_global
    )
    lines = [
        f"scope {r['scope']}",
        "chain: " + " → ".join(f"{layer['path']} [{layer['policy']}]" for layer in r["chain"]),
    ]
    for e in r["items"]:
        it = e["item"]
        flag = f"  (shadowed by {e['shadowed_by'][:8]}…)" if e["shadowed_by"] else ""
        keyf = f" key={it['key']}" if it.get("key") else ""
        lines.append(
            f"  {it['id']}  {it['kind']:<10} {e['trust']:<10} @{e['layer']}{keyf}{flag}\n"
            f"      “{it['content'].get('auto_title', '')}”"
        )
    if r["withheld"]:
        lines.append(f"  ({r['withheld']} item(s) not served under the layer policies)")
    # as the door serves an entry: no `inline` that is not exact (context-item.md §3, #407)
    served = [{**e, "item": without_lossy_inline(e["item"])} for e in r["items"]]
    _out({**r, "items": served}, "\n".join(lines))


@app.command()
def find(
    description: str = typer.Argument(...), kind: list[str] = typer.Option([], "--kind", "-k")
):
    """Numbered results across every kind/scope the token sees, recency-ranked; act with %n.
    The grammar is the lifeboat's search (`egzos.store.find`): free text plus `kind:` `scope:`
    `trust:` `tag:` `key:` `ring:`."""
    from egzos.store.find import QueryError
    from egzos.store.find import find as run_find

    c = _container()
    token = c.require_token()
    query = " ".join([description, *(f"kind:{k}" for k in kind)])
    known: dict[str, Node] = {}  # the places the search read: each result's path is from them
    try:
        hits = run_find(c, token, query, known)
    except QueryError:
        _fail("That query isn't valid. Check the prefixes: kind: scope: trust: tag: key: ring:")
    mapping = {str(i + 1): item.id for i, (_, item) in enumerate(hits)}
    _find_map(c, token).write_text(json.dumps(mapping))
    c.ledger.append(
        "context.fetch",
        actor=OWNER,
        principal=token.principal,
        subject=None,
        scope=None,
        client=token.client,
        query=description,
        items=list(mapping.values()),
        layers=[],
        withheld=0,
    )
    paths = [c.nodes.path(n, known) for n, _ in hits]  # each result's path, worked out once
    _out(
        [
            {"n": i + 1, "scope": n.id, "path": paths[i], **without_lossy_inline(item.to_dict())}
            for i, (n, item) in enumerate(hits)
        ],
        "\n".join(
            f"%{i + 1:<3} {item.kind:<10} {item.status:<10} {paths[i]}  "
            f"“{item.content.get('auto_title', '')}”"
            for i, (n, item) in enumerate(hits)
        )
        or "(no matches)",
    )


# -- scope ------------------------------------------------------------------------------------
@app.command()
def cd(
    scope: str = typer.Argument(
        ..., help="Node id or path — makes it the sticky scope for this directory."
    ),
):
    """Sticky scope: writes `.egzos` in the working directory (alias for `scope use`)."""
    c = _container()
    node = _scope_or(c, scope, None)
    if _scope_file().is_dir():
        _fail(
            "`.egzos` here is a directory (the container lives here); "
            "set a sticky scope in a project directory"
        )
    _scope_file().write_text(node.id)
    _out({"scope": node.id, "path": c.nodes.path(node)}, c.nodes.path(node))


@app.command()
def pwd():
    """The sticky scope, if any."""
    c = _container()
    c.require_token()
    node = _sticky_scope(c)
    _out(
        {"scope": node.id if node else None, "path": c.nodes.path(node) if node else None},
        c.nodes.path(node) if node else "(no sticky scope — inbox)",
    )


@app.command()
def mk(
    type: str = typer.Argument(..., help="thread | project | team | org | exo"),
    name: str = typer.Argument(...),
    parent: str | None = typer.Option(
        None, "--in", help="Parent node; default: sticky scope, then user:self."
    ),
):
    """Create a container (SKELETON verb — the log says only 'creating wrappers is free')."""
    if not valid_name(name):  # rest.md §4.5's rule, before any lookup, in §3's word
        _fail("invalid_request", 2)
    c = _container()
    token = c.require_token()
    p = _scope_or(c, parent, c.nodes.user_root())
    try:
        node = c.nodes.create(type, name, p, token=token, actor=OWNER, principal=token.principal)
    except NameTaken:
        _out({"error": "name_taken"}, f"a {type} named {name!r} is already there; nothing was made")
        raise typer.Exit(1) from None
    except StructureError as e:
        _fail(str(e))
    _out(node.to_dict(), f"{node.id}  {c.nodes.path(node)}")


@app.command()
def mv(
    item: str = typer.Argument(..., help="Item id or %n"),
    to: str = typer.Argument(..., help="Target scope"),
    replace: bool = typer.Option(
        False, "--replace", help="Replace the file of that name there, where it is yours to."
    ),
):
    """Move an item. Inward = instant. Outward = the gate: resolved audience, then a human yes.
    A file whose name a file there already has moves nothing (rest.md §4.4)."""
    c = _container()
    token = c.require_token()
    it = _item_ref(c, item)
    target = _scope_or(c, to, None)
    try:
        if replace and c.trust.gate(it, target, token=token)[1]:
            # A move that parks waits for a yes, and a proposal carries no replace.
            _out({"error": "replace_needs_app"}, "this move needs a yes, and a yes here takes no "
                 "replace: remove the other file first, or move it in the app")
            raise typer.Exit(1)
        try:
            r = c.trust.move(it, target, token=token, actor=OWNER)
        except FileNameTaken as taken:  # the file a move could replace, by its id
            if not (replace and taken.replace):
                raise
            r = c.trust.move(it, target, token=token, actor=OWNER, replace=taken.replace)
    except TrustError as e:
        _fail(str(e))
    except FileNameTaken as taken:  # two files in one place do not have the same name
        _out({"error": "name_taken", "replace": taken.replace},
             f"a file named {it.content.get('filename')!r} is already there; nothing was moved"
             + (" (pass --replace to replace it)" if taken.replace and not replace else ""))
        raise typer.Exit(1) from None
    if r["moved"]:
        _out(r, f"moved → {c.nodes.path(target)}  (audience delta: none — silent gate pass logged)")
    else:
        # Just parked: its stored paths are its ids as they stand (rest.md §4.5), no second read.
        p = r["proposal"]
        who = ", ".join(
            f"{a['client']} ({a['role']}, {a['principal']})" for a in p["audience_delta"]
        )
        _out(
            r,
            f"GATE — this move widens the audience.\n"
            f"  {said(p['from_path'])}  →  {said(p['to_path'])}\n"
            f"  new audience: {who}\n"
            f"  inheritance: {p['blast_radius']} container(s) under the target inherit it\n"
            f"  parked as proposal {p['id']}  ·  `egzoscore trust approve {p['id']}` to confirm",
        )


@app.command()
def rm(item: str = typer.Argument(..., help="Item id or %n")):
    """Tombstone an item no person has promoted, so no read serves it again (an inbox thread a
    capture opened keeps its name). An agent's file still staged goes with it, unless another upload
    or staged item holds the same bytes. A promoted item is tombstoned only at the door, where the
    confirm asks the person: any process that can run this terminal could run `rm` (rest.md §4)."""
    c = _container()
    token = _admin(c, "tombstoning an item")
    from egzos.store.uploads import Promoted

    try:  # the store decides under its lock, so an item promoted since `_item_ref` read it stays
        gone = c.uploads.tombstone(token, _item_ref(c, item).id, unpromoted_only=True)
    except Promoted:
        _fail("a promoted item is tombstoned at the door, where the confirm asks you")
    if gone is None:
        _fail("not found")  # quarantined, or gone since: as absent (silence-not-errors)
    _out({"id": gone.id, "tombstoned": True}, f"tombstoned {gone.id}")


# -- trust ------------------------------------------------------------------------------------
@trust_app.command("pending")
def trust_pending():
    """What `GET /v1/pending` serves this token, by the door's own function (rest.md §4.1 item
    9): unverified items in places it covers, proposals it decides over, uploads never written
    into an item, and files staged past retention. What is left out is absent, with no count
    (capabilities.md §6)."""
    from egzos.api.app import pending_body, pending_read

    c = _container()
    token = _owner(c, "the pending queue")
    pend = pending_body(c, token)
    c.ledger.append("context.fetch", actor=OWNER, principal=token.principal,
                    client=token.client, view="trust pending", **pending_read(pend), layers=[],
                    withheld=0)
    lines = ["items awaiting promotion:"] + [
        f"  {i['id']}  {i['kind']:<10} @{_p(c, i['scope'])}  “{i['content'].get('auto_title', '')}”"
        f"  by {i['provenance'].get('client')}"
        for i in pend["items"]
    ] or []
    lines.append("open proposals:")
    lines += [
        f"  {p['id']}  move {len(p['items'])} item(s) {said(p['from_path'])} → "
        f"{said(p['to_path'])}  widens to "
        f"{', '.join(a['client'] for a in p['audience_delta'])}  ({p['reason']})"
        for p in pend["proposals"]
    ] or ["  (none)"]
    lines.append("uploads never written into an item:")
    lines += [
        f"  {u['upload']}  “{u['name']}”  {u['size']} bytes  @{_p(c, u['scope'])}"
        f"  opened {u['opened_at']}"
        for u in pend["uploads"]
    ] or ["  (none)"]
    lines.append("files staged past retention, waiting for a decision:")
    lines += [
        f"  {i['id']}  “{i['content'].get('filename', '')}”  {i['content'].get('size')} bytes"
        f"  @{_p(c, i['scope'])}  created {i['lifecycle']['created_at']}"
        for i in pend["staged"]
    ] or ["  (none)"]
    _out(pend, "\n".join(lines))


def _decide(c: Container, token, ref: str, *, asked: str = "approve") -> None:
    """Open the decision page for an item or a proposal. The terminal only ASKS; the page — two
    deliberate presses, or Deny — is where the human decides (the step-up tap). An open window
    stands in for the presses, never for the answer: it carries out what was `asked`."""
    from egzos.authz.presence import Presence, build_act

    prop = c.backend.get_proposal(ref)
    prop = prop if prop and prop.get("status") == "open" else None
    act = build_act(c, prop["id"] if prop else _item_ref(c, ref).id, token=token)
    if act is None:
        _fail("nothing to decide: it is not pending")
    # The paths are rendered once, before deciding (rest.md §4.5): nothing is read after a commit.
    shown = c.trust.proposal_now(prop) if prop else {}
    paths = {"from_path": shown.get("from_path"), "to_path": shown.get("to_path")}
    # The approve is bound to each item as the page shows it (rest.md §4.2 item 3): one changed
    # while the page waits is refused, and the proposal stays open.
    bound = item_binding(prop["items"], c.backend.get) if prop else None
    from egzos.authz.presence import TAP_COPY, outcome_text

    presence = Presence(c)
    result: dict[str, Any] = {}

    def perform(outcome: str, windowed: bool, closes: str | None) -> str:
        """Runs while the page waits, so the page shows the container's answer, never a guess."""
        try:
            if outcome == "denied":
                if prop:
                    p = {**c.trust.deny(prop["id"], token=token, actor=OWNER), **paths}
                    result["out"] = (p, f"denied {p['id']}")
                else:
                    result["out"] = ({"id": act["subject"], "denied": True},
                                     f"{act['subject']} stays unverified")
                return outcome_text(act, "denied", closes=None)
            if prop:
                p = {**c.trust.execute(prop["id"], token=token, actor=OWNER, bound=bound),
                     **paths}
                landed = [i.status for i in (c.backend.get(x) for x in p["items"]) if i]
                result["out"] = (p, f"executed proposal {p['id']} → {said(p['to_path'])}  "
                                    f"(manifest {p['manifest'][:12]}… matched)")
                return outcome_text(act, "approved", closes=closes, landed=landed)
            # Approve what you saw: the item the page showed, never `ref` resolved a second time
            # (a `%n` map can be rewritten while the page waits).
            item = c.store.get(act["subject"])
            if not item or item.status != "unverified":
                result["error"] = "nothing to decide: it is no longer pending"
                return TAP_COPY["tap.invalid"]
            item = c.trust.promote(item, token=token, actor=OWNER)
            by = item.provenance["approved_by"]
            result["out"] = (without_lossy_inline(item.to_dict()),
                             f"{item.id} → verified  (approved_by {by}, "
                             f"manifest {item.trust['manifest'][:12]}…)")
            return outcome_text(act, "approved", closes=closes)
        except TrustError as e:
            result["error"] = str(e)
            # Presence was proven and the engine refused the act: that is on the chain too.
            presence.act_failed(act, e, reason="refused")
            # R11 (the standalone /tap/<token> page): a proposal invalidated under it reads
            # `tap.invalid`, as an item that is no longer pending does.
            return TAP_COPY["tap.invalid"]

    outcome = presence.require(act, decide=perform)
    if outcome == "window":
        try:
            perform("denied" if asked == "deny" else "approved", False, None)
        except Exception as e:
            # As on the tap: the act rolled back whole, and the chain says it did not land.
            presence.act_failed(act, e)
            _fail(f"That didn't go through. Nothing changed. ({e})")
    elif outcome not in ("approved", "denied"):
        _fail(f"not approved: {outcome} in the presence check")
    if "error" in result:
        _fail(result["error"])
    _out(*result["out"])


@trust_app.command("approve")
def trust_approve(ref: str = typer.Argument(..., help="Item id, %n, or proposal id")):
    """Human-only: promote an item, or execute a parked proposal — decided on the presence page."""
    c = _container()
    token = c.require_token()
    if token.principal != "interactive":
        _fail("approve is a human-only act; a client principal can only propose")
    _decide(c, token, ref)


@trust_app.command("deny")
def trust_deny(proposal: str):
    """Human-only: deny a parked proposal — decided on the same presence page as approve."""
    c = _container()
    token = c.require_token()
    if token.principal != "interactive":
        _fail("deny is a human-only act; a client principal can only propose")
    p = c.backend.get_proposal(proposal)
    if not p or p.get("status") != "open":
        _fail("no open proposal with that id")
    _decide(c, token, proposal, asked="deny")


@trust_app.command("close-window")
def trust_close_window():
    """Close every open presence window now: the next human-only act taps again."""
    from egzos.authz.presence import Presence

    c = _container()
    _owner(c, "closing a presence window")
    Presence(c).close_windows()
    _out({"closed": True}, "presence windows closed")


@trust_app.command("quarantine")
def trust_quarantine(item: str, reason: str = typer.Option(..., "--reason")):
    """Curate: stop serving an item and everything derived from it, immediately."""
    c = _container()
    token = c.require_token()
    it = _item_ref(c, item)
    try:
        affected = c.trust.quarantine(it, token=token, actor=OWNER, reason=reason)
    except TrustError as e:
        _fail(str(e))
    _out({"affected": affected}, f"quarantined {len(affected)} item(s): {', '.join(affected)}")


# -- tokens ------------------------------------------------------------------------------------
@token_app.command("create")
def token_create(
    client: str = typer.Option(..., "--client"),
    role: str = typer.Option(
        "contributor", "--role", help="reader|contributor|operator|curator|admin"
    ),
    scope: list[str] = typer.Option(
        [], "--scope", help="Node ids/paths covered; default: user:self"
    ),
):
    """Mint a CLIENT principal for a machine client. Machine clients never touch web auth.

    The secret IS this command's output, to any stdout, pipe included: it is the deliberate mint
    for scripts and CI, where the caller captures the secret. `connect` is the person-facing
    wrapper, so it prints a pasteable command only to a terminal."""
    c = _container()
    token = _owner(c, "minting a token")
    if not token.has("admin"):
        _fail("token create needs `admin`")
    if role == "admin":
        typer.echo(
            "warning: admin for an agent — it may create any node type in its scopes; it still "
            "cannot mint, approve or read the owner's views",
            err=True,
        )
    scopes = []
    for ref in scope or ["user:self"]:
        if ref == "*":
            scopes.append("*")
            continue
        n = _resolve(c, ref, token)
        if not n:
            _fail(f"scope not found: {ref}")
        scopes.append(n.id)
    t = c.auth.mint(
        principal="client",
        owner=OWNER,
        client=client,
        role=role,
        scopes=scopes,
        actor=OWNER,
        by_principal=token.principal,
    )
    _out(
        {**t.to_dict(), "secret": t.secret},
        f"{t.id}\n  client={client} principal=client role={role} "
        f"scopes={','.join(_p(c, s) if s != '*' else '*' for s in scopes)}\n"
        f"  export EGZOS_TOKEN={t.secret}\n"
        "  # shown once: hand it to the client, never to a human shell",
    )


@token_app.command("revoke")
def token_revoke(
    token_id: str = typer.Argument(..., help="A client token's id (`egzoscore token ls`)"),
):
    """Take a client token back: it stops working at once, and leaves every audience it was in."""
    c = _container()
    token = _owner(c, "revoking a token")
    if not token.has("admin"):
        _fail("token revoke needs `admin`")
    target = c.backend.get_token(token_id)
    if target is None or target.principal != "client":
        # Never the owner's interactive token: it is the key to this container, and nothing
        # re-mints it.
        _fail("no client token with that id")
    if target.revoked:
        _fail(f"{target.id} is already revoked")
    c.auth.revoke(target.id, actor=OWNER, principal=token.principal)
    _out({"id": target.id, "revoked": True}, f"revoked {target.id} (client {target.client})")


@token_app.command("ls")
def token_ls():
    """Every token: who holds what. An admin over the whole container's view, as `grant ls` is:
    who else holds access is not served to a narrower interactive grant."""
    c = _container()
    owner = _admin(c, "the token list")
    ts = c.backend.list_tokens()
    # An owner view like the others: every principal, its scopes and last use — a read on the chain.
    c.ledger.append("context.fetch", actor=OWNER, principal=owner.principal, client=owner.client,
                    view="token ls", items=[], tokens=[t.id for t in ts], layers=[], withheld=0)
    _out(
        [t.to_dict() for t in ts],
        "\n".join(
            f"{t.id}  {t.principal:<11} {t.client:<14} {','.join(t.capabilities):<45} "
            f"last_used={t.last_used or '-'}"
            f"{'  REVOKED' if t.revoked else '  EXPIRED' if not t.live else ''}"
            for t in ts
        ),
    )


# -- config and identity (container.md §8, identity.md) ----------------------------------------
def _admin(c: Container, what: str):
    """An owner act over the whole container: the interactive principal with `admin` over `*`."""
    token = _owner(c, what)
    if not token.has("admin") or "*" not in token.scopes:
        _fail(f"{what} needs `admin` over the whole container")
    return token


@config_app.command("get")
def config_get(key: str | None = typer.Argument(None, help="One key; default: all of them")):
    """The container's settings as they stand, defaults included. None of them is a secret."""
    c = _container()
    token = _owner(c, "the container's config")
    if key is not None and key not in CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY:
        _fail(f"{key}: not a config key")
    keys = [key] if key else list(CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY)
    values = {k: c.config_value(k) for k in keys}
    c.ledger.append(
        "context.fetch", actor=OWNER, principal=token.principal, client=token.client,
        view="config get", items=[], layers=[], withheld=0, keys=keys,
    )
    _out(values, "\n".join(f"{k} = {'(absent)' if v is None else v}" for k, v in values.items()))


@config_app.command("set")
def config_set(
    key: str = typer.Argument(..., help="A wire key, e.g. identity.issuer"),
    value: str | None = typer.Argument(None, help="The new value"),
    unset: bool = typer.Option(False, "--unset", help="Set the key to absent"),
):
    """Change one setting: an admin act, recorded as `config.set`. Only the keys this version
    reads are settable (identity.*, confirm.allow_button, blobs.upload_max_bytes,
    blobs.staging_retention_days, blobs.agent_kept_max_bytes, step_up.window_seconds); the
    others are built-in constants."""
    c = _container()
    token = _admin(c, "changing the config")
    if unset == (value is not None):
        _fail("give a value, or --unset")
    try:
        stored = c.set_config(key, None if unset else value, token=token)
    except (ConfigError, PermissionError) as e:
        _fail(str(e))
    _out({key: stored}, f"{key} = {'(absent)' if stored is None else stored}")


@app.command()
def link(
    issuer: str = typer.Option(
        ..., "--issuer", help="The provider's issuer, e.g. https://<project>.supabase.co/auth/v1"
    ),
    client_id: str = typer.Option(
        ..., "--client-id", help="This container's own OAuth client at the provider"
    ),
    sub: str = typer.Option(..., "--sub", help="Your user id at the provider"),
    name: str = typer.Option("owner", "--name", help="A display name for your grant"),
):
    """Link this container to an identity provider (identity.md §4): set its issuer and its own
    client, and grant your provider user everything here. After this, egzos.io can reach the
    container as you, with one sign-in. The owner token keeps working, as the way back in."""
    c = _container()
    token = _admin(c, "linking the container")
    try:
        with c.backend.atomic():
            c.set_config("identity.issuer", issuer, token=token)
            c.set_config("identity.client_id", client_id, token=token)
            grant = c.identity.grant_user(
                sub, name=name, role="admin", scopes=["*"], actor=token.owner,
                principal=token.principal,
            )
    except (ConfigError, PermissionError, ValueError) as e:
        _fail(str(e))
    _out(
        {"issuer": issuer, "client_id": client_id, "grant": grant},
        f"linked to {issuer}\n  client {client_id}\n  {sub} may do everything here (admin over *)",
    )


@grant_app.command("ls")
def grant_ls():
    """Who may sign in here, with what: user grants, the agents registered for them, and the
    terminals they signed in at, each kind apart (identity.md §4). An admin over the whole
    container's view: who else holds access is not served to a narrower grant."""
    c = _container()
    token = _admin(c, "the grant list")
    grants = c.backend.list_user_grants()
    agents = c.identity.registrations("agent")
    terminals = c.identity.registrations("terminal")
    c.ledger.append(
        "context.fetch", actor=OWNER, principal=token.principal, client=token.client,
        view="grant ls", items=[], layers=[], withheld=0,
        grants=[g["sub"] for g in grants], agents=[a["client_id"] for a in agents],
        terminals=[t["client_id"] for t in terminals],
    )
    rows = [
        f"{g['sub']}{' [revoked]' if g['revoked'] else ''}  {g['name']:<14} "
        f"{','.join(g['capabilities']):<45} "
        f"scopes={','.join(_p(c, s) if s != '*' else '*' for s in g['scopes'])}"
        for g in grants
    ] + [
        f"agent {a['client_id']}{' [revoked]' if a['revoked'] else ''} for {a['sub']}  "
        f"{a['name']:<14} {','.join(a['capabilities'])}"
        for a in agents
    ] + [
        f"terminal {t['client_id']}{' [ended]' if t['revoked'] else ''} for {t['sub']}  "
        f"{t['name']:<14}{'  machine=' + t['machine'] if 'machine' in t else ''}"
        for t in terminals
    ]
    _out({"grants": grants, "agents": agents, "terminals": terminals},
         "\n".join(rows) or "(no grants)")


@grant_app.command("rm")
def grant_rm(sub: str = typer.Argument(..., help="The provider user id to revoke")):
    """Revoke a person's grant: it stops working on their next request. The last grant holding
    admin over the whole container stays."""
    c = _container()
    token = _admin(c, "revoking a grant")
    try:
        revoked = c.identity.revoke_user(sub, actor=token.owner, principal=token.principal)
    except LastAdmin:
        _fail("that is the last admin grant over the whole container; it stays")
    if not revoked:
        _fail("no live grant for that user")
    _out({"sub": sub, "revoked": True}, f"revoked {sub}")


@credential_app.command("ls")
def credential_ls():
    """Every confirm credential registered here, whose and for which site. Never the key."""
    c = _container()
    token = _admin(c, "the credential list")
    creds = [x for x in c.backend.list_credentials() if not x["removed"]]
    c.ledger.append(
        "context.fetch", actor=OWNER, principal=token.principal, client=token.client,
        read="credentials", items=[], layers=[], withheld=0,
    )
    rows = [{k: x[k] for k in ("id", "person", "name", "rp_id", "created_at", "last_used")}
            for x in creds]
    _out(rows, "\n".join(f"{r['id']}  {r['person']:<24} {r['name']:<16} {r['rp_id']:<20} "
                          f"last_used={r['last_used'] or '-'}" for r in rows) or "(none)")


@credential_app.command("rm")
def credential_rm(credential_id: str = typer.Argument(..., help="An id from `credential ls`")):
    """Remove a confirm credential: the owner's recovery path (rest.md §4.3), held by the owner
    token. The person then confirms with the button until they enrol again, where buttons are on."""
    c = _container()
    token = _admin(c, "removing a credential")
    cred = c.backend.get_credential(credential_id)
    if cred is None or cred["removed"]:
        _fail("no credential with that id")
    removed = False
    with c.backend.atomic():
        # Removed as it stands under the lock, as the door's removal is: a removal that raced
        # this one and won leaves nothing to remove and nothing to record.
        current = c.backend.get_credential(credential_id)
        if current is not None and not current["removed"]:
            c.confirm.remove(token, current)
            removed = True
    if not removed:
        _fail("no credential with that id")
    _out({"id": credential_id, "removed": True}, f"removed {credential_id} ({cred['person']})")


# -- blob -------------------------------------------------------------------------------------
@blob_app.command("rotate")
def blob_rotate():
    """Replace the grant key (rest.md §6): every download grant and upload address minted before
    now stops verifying, at a running door from its next request, and `blob.rotate` is recorded.
    The owner's act, held by the owner token."""
    c = _container()
    token = _admin(c, "rotating the grant key")

    def held() -> bytes | None:
        try:
            return (c.home / GRANT_KEY_FILE).read_bytes()
        except OSError:
            return None

    before = held()
    try:
        c.trust.rotate(token=token)
    except Exception as e:
        if held() != before:  # said as it is, whatever failed after the key was replaced
            _fail("the grant key was replaced, but no rotation is recorded: run it again")
        if isinstance(e, OSError):
            _fail("the grant key could not be replaced, and nothing is recorded")
        raise
    _out({"rotated": True}, "the grant key is replaced: grants and upload addresses minted "
                            "before now no longer verify")


# -- audit ------------------------------------------------------------------------------------
@audit_app.command("tail")
def audit_tail(n: int = typer.Option(20, "-n")):
    """The last n audit entries — reads included."""
    c = _container()
    token = _owner(c, "the audit chain")
    entries = c.ledger.tail(n)
    c.ledger.append(
        "context.fetch", actor=OWNER, principal=token.principal, client=token.client,
        view="audit tail", items=[], layers=[], withheld=0, entries=len(entries),
    )
    _out(
        entries,
        "\n".join(
            f"{e['seq']:>5}  {e['ts']}  {e['event']:<18} {e['principal']:<11} "
            f"{(e.get('subject') or '-')[:26]:<26} "
            f"{json.dumps(e.get('details') or {}, ensure_ascii=False)[:70]}"
            for e in entries
        )
        or "(empty)",
    )


@audit_app.command("verify")
def audit_verify():
    """Walk the hash chain from genesis. Exit 1 if it is broken."""
    c = _container()
    token = _owner(c, "the audit chain")
    result = c.ledger.verify()
    c.ledger.append(
        "context.fetch", actor=OWNER, principal=token.principal, client=token.client,
        view="audit verify", items=[], layers=[], withheld=0, entries=result["entries"],
    )
    _out(
        result,
        (
            f"chain ok · {result['entries']} entries · head {result['head'][:16]}…"
            if result["ok"]
            else f"CHAIN BROKEN at seq {result['broken_at']}: {result['reason']}"
        ),
    )
    if not result["ok"]:
        raise typer.Exit(1)


# -- deleted ----------------------------------------------------------------------------------
@deleted_app.command("count")
def deleted_count():
    """How many removed files, and how many of their bytes, v0.7 §AW's first run would record, and
    what each of the owner's words would change (storage.md §4). Reads only: it opens no
    container, writes nothing and appends nothing, so it runs before a deploy, on the home's own
    database or a copy of it."""
    from egzos import census

    try:
        answer = census.count(default_home())
    except census.Refused as e:  # by kind alone, never a path or a driver's message
        _fail(str(e), 2)
    _out(answer, census.lines(answer))


# -- serve ------------------------------------------------------------------------------------
@app.command()
def serve(
    mcp: bool = typer.Option(False, "--mcp", help="Speak MCP over stdio."),
    http: bool = typer.Option(False, "--http", help="Serve the REST door: /v1/ and MCP at /mcp."),
    host: str = typer.Option("127.0.0.1", "--host", help="The door's listening address."),
    port: int = typer.Option(7426, "--port", help="The door's port."),
    tls_cert: Path | None = typer.Option(None, "--tls-cert", help="TLS certificate (PEM)."),
    tls_key: Path | None = typer.Option(None, "--tls-key", help="TLS private key (PEM)."),
    token: str | None = typer.Option(
        None, "--token", help="Client token value; default: $EGZOS_TOKEN"
    ),
):
    """Open a door. `--mcp` speaks MCP over stdio as the CLIENT principal it was started with —
    never as you. `--http` serves the REST door, and MCP over HTTP at `/mcp`, where every request
    brings its own credential: a container token, or a sign-in from the provider
    `egzoscore link` set (rest.md, identity.md)."""
    if mcp == http:
        _fail("choose one door: --mcp (stdio) or --http (the REST door)", 2)
    c = _container()
    if http:
        from egzos.api import serve_http

        try:
            serve_http(c, host=host, port=port, tls_cert=tls_cert, tls_key=tls_key)
        except (PermissionError, ValueError) as e:
            _fail(str(e), 2)
        return
    tid = token or os.environ.get("EGZOS_TOKEN")
    if not tid:
        _fail(
            "serve needs a client token: `egzoscore token create --client <name>` "
            "then --token / EGZOS_TOKEN",
            2,
        )
    t = c.auth.use(tid)
    if not t:
        _fail("token unknown or revoked", 2)
    if t.principal == "interactive":
        _fail(
            "refusing to serve on an interactive token — agents never hold the human's principal", 2
        )
    from egzos.mcp.server import serve_stdio

    serve_stdio(c, t)


@app.command()
def web(
    port: int = typer.Option(7425, "--port", help="Loopback port."),
    no_open: bool = typer.Option(False, "--no-open", help="Don't open a browser."),
):
    """The lifeboat: search, items and the pending queue in your browser, on loopback only."""
    c = _container()
    _owner(c, "the lifeboat")
    from egzos.web import serve_web

    serve_web(c, port=port, open_browser=not no_open)


@app.command()
def connect(
    client: str = typer.Argument("claude-code", help="Client to connect: claude-code"),
    role: str = typer.Option("contributor", "--role", help="reader|contributor|operator|curator"),
    scope: list[str] = typer.Option([], "--scope", help="Scopes it may see; default: user:self"),
    apply: bool = typer.Option(False, "--apply", help="Run `claude mcp add` for you."),
):
    """Mint a client token for an MCP client and wire it up (Claude Code by default)."""
    c = _container()
    token = _owner(c, "minting a token")
    if not token.has("admin"):
        _fail("minting a token needs `admin`")
    if role == "admin":
        _fail("connect never mints admin for an agent; use `egzoscore token create` deliberately")
    from egzos.authz.presence import is_terminal

    if not apply and not is_terminal():
        # The printed command carries the client secret: it goes to a person at a terminal, or
        # straight to `claude mcp add` with --apply — never to a program's pipe.
        _fail("connect prints a secret: run it from a terminal, or pass --apply")
    scopes = []
    for ref in scope or ["user:self"]:
        n = _resolve(c, ref, token)
        if not n:
            _fail(f"scope not found: {ref}")
        scopes.append(n.id)
    t = c.auth.mint(
        principal="client",
        owner=OWNER,
        client=client,
        role=role,
        scopes=scopes,
        actor=OWNER,
        by_principal=token.principal,
    )
    egzos_bin = shutil.which(PROG) or PROG
    cmd = [
        "claude", "mcp", "add", "--scope", "user", MCP_NAME,
        "-e", f"EGZOS_TOKEN={t.secret}",
        "-e", f"EGZOS_HOME={c.home}",
        "--", egzos_bin, "serve", "--mcp",
    ]
    if apply:
        # Residual, named: the secret rides `claude mcp add`'s argv while that process runs,
        # readable by other local users on a shared host — the class of the tap URL in the
        # launcher's argv (authz/presence.py). A shell running as the user is the user.
        if not shutil.which("claude"):
            _fail("`claude` is not on PATH; run the printed command once Claude Code is installed")
        # An entry from an earlier run, written when this program's command was `egzos`, holds
        # the same name: take it away first, so the add replaces it and never stops on it. The
        # name is not changed, and an entry that is not there is no error. Status 0 is an entry
        # removed: the person is told, since the token it held is not revoked by its removal.
        replaced = subprocess.run(
            ["claude", "mcp", "remove", "--scope", "user", MCP_NAME],
            check=False, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        ).returncode == 0
        # The add's argv holds the secret, so a failure is read from its status, never raised
        # as an exception whose text is that argv; the token minted for it is revoked.
        added = subprocess.run(cmd, check=False).returncode
        if added != 0:
            c.auth.revoke(t.id, actor=OWNER, principal=token.principal)
            _fail(
                f"`claude mcp add` failed (status {added}); the token minted for it is revoked"
                + (f"; the earlier `{MCP_NAME}` entry is gone, and the token it held stays live "
                   f"until `{PROG} token revoke`" if replaced else "")
            )
    else:
        replaced = False
    payload = {
        "token": t.id,
        "client": client,
        "role": role,
        # Once `claude mcp add` holds the secret, no output repeats it.
        "command": [
            "EGZOS_TOKEN=<registered>" if apply and a.startswith("EGZOS_TOKEN=") else a
            for a in cmd
        ],
        "applied": apply,
    }
    if replaced:
        payload["replaced"] = True
    _out(
        payload,
        f"client token minted for {client} (role {role}, principal client)\n"
        + ("registered with Claude Code." if apply else
           "register it with Claude Code:\n  " + " ".join(shlex.quote(x) for x in cmd))
        + (f"\nreplaced the earlier `{MCP_NAME}` entry; the token it held stays live until "
           f"`{PROG} token revoke` (`{PROG} token ls` lists it)" if replaced else ""),
    )


def _json_requested(args: list[str]) -> bool:
    """Whether `--json` was typed as an option: anywhere before a `--`, after which it is data."""
    return "--json" in (args[: args.index("--")] if "--" in args else args)


def _answer(args: list[str], word: str, code: int) -> int:
    """rest.md §3 in the CLI's channel: the door's word, as JSON to a `--json` caller, and a
    non-zero exit status, never a driver's message."""
    if _json_requested(args):
        typer.echo(json.dumps({"error": word}, indent=2))
    else:
        typer.echo(f"Error: {word}", err=True)
    return code


def main(argv: list[str] | None = None) -> int:
    """Entry point. Returns an exit code (tests call main([]))."""
    args = sys.argv[1:] if argv is None else argv
    if malformed(args):  # U+0000 or ill-formed Unicode, refused first (rest.md §3)
        return _answer(args, "invalid_request", 2)
    try:
        rv = app(args=args or ["--help"], prog_name=PROG, standalone_mode=False)
        return int(rv) if isinstance(rv, int) else 0
    except typer.Exit as e:
        return int(e.exit_code)
    except typer.TyperException as e:
        # A usage error (unknown command or option, missing argument): one line and a hint on
        # stderr, never a traceback. The message can echo what was typed, so it goes through safe.
        msg = e.format_message() if hasattr(e, "format_message") else str(e)
        if _json_requested(args):
            # A `--json` caller gets JSON every time, as `_fail` gives it (#203). Parsing failed
            # before the app callback ran, so the flag is read from the arguments, not `_state`.
            typer.echo(safe(json.dumps({"error": msg}, indent=2, ensure_ascii=False), json=True))
        else:
            ctx = getattr(e, "ctx", None)
            path = safe(ctx.command_path if ctx else PROG)
            typer.echo(f"Error: {safe(msg)}\nTry '{path} --help'.", err=True)
        return int(getattr(e, "exit_code", 2))
    except SystemExit as e:
        return int(e.code or 0)
    except PermissionError as e:
        typer.echo(safe(str(e)), err=True)
        return 2
    except StorageBusy:  # the write lock was not taken in time, so nothing was written
        return _answer(args, "busy", 1)
    except _Malformed:
        return _answer(args, "invalid_request", 2)
    except Exception as e:
        # Anything else is rest.md §3's `internal`: the word and a non-zero status, never a
        # traceback or the exception's message, which can name a path, a driver's detail or a
        # token. The log gets the class at error and the frames at debug, never the message.
        log.error("internal failure: %s", type(e).__name__)
        frames = "".join(traceback.format_tb(e.__traceback__))
        log.debug("internal failure: %s\n%s", type(e).__name__, frames)
        return _answer(args, "internal", 1)
