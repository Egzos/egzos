# Contract · containers, the chain, serving policy and the gate

**Status: frozen at 0.3 (Chief, 2026-10-08).** Law: a change is a `contract-change` escalation to
a1p-planner, batched at a phase boundary (`spec/contracts/README.md`). The freeze is the Chief's merge of
the commit that set this line, dated by that merge; a1p-planner prepared the text and did not declare it.

**Derivation.** The walking skeleton (`chief/walking-skeleton`, `docs/build/WALKING-SKELETON.md`
§2–§5, §9). Code: `model.py` (`CONTAINER_TYPES`, `RING_RANK`, `ROOT_TYPES`, `BASELINE_CREATE`,
`SERVING_POLICY`, `VERIFIED_ONLY_KINDS`), `store/nodes.py`, `resolver.py`, `trust.py`. Freeze
decisions **F1, F2, F4, F5** (Chief, 2026-09-21) and handoff **R11**.

**The authorization-server surface is not here** — it is `authorization-server.md` (issue #29), a
sibling document in this set. This document fixes containers, addressing, the chain, serving policy,
trust statuses, the gate and the container-config object; nothing about how a client obtains a
token.

Every clause is marked **running** (observed in the skeleton), **decided, not running** (a freeze
decision the skeleton does not execute). A `[0.3 · N]` marking cites item `N` of the Chief's freeze
record on #31 (2026-10-03). The open→0.3 marking the draft carried is gone from `spec/contracts/`
and `src/`: the record answered every one. The design specs still carry the retired marker;
design-gap #157 tracks their revision by A2 (`README.md`).

## 1 · Container types and ring rank

`inbox 0 · thread 1 · project 2 · team 3 · org 4 · exo 5 · uxo 6 · global 7` — eight types, ring
rank fixed by declaration order. **running** (`model.CONTAINER_TYPES`, `model.RING_RANK`).

**`enterprise` is omitted from the vocabulary** (v0.5 §A). Said here rather than silently absent, so
the freeze review reads a decision and not an oversight: a reviewer who expects `enterprise` between
`org` and `exo` should find this sentence instead of a gap. **`uxo` keeps its slot and is never instantiated** (R11) — undefined, with #1 open and explicitly
non-blocking for v0.1. The slot is held rather than reclaimed **so the ranks around it stay stable**:
reclaiming rank 6 would move `global` to 6, and ring rank is persisted on items as `visibility.ring`
and compared numerically. `NodeService.create` refuses `uxo`. **running.**

**Ring rank is an attribute, not the chain.** It orders containers for the UI and answers the
**outward test** — whether `RING_RANK[to] > RING_RANK[from]` (v0.4 §2). It does **not** define
resolution order: the chain is the *tree walk* of §3, and a chain's ranks need not be monotonic. Two
clauses depend on this being said plainly: the personal root has **no ring rank at all** (§2) and
still appears in every chain; and the outward test is a recorded detail on `gate.pass.silent`,
**not** what decides the gate — the audience delta is (§6). **running.**

## 2 · Roots, the inbox, and addressing

Two tree roots exist from `init` (`NodeService.ensure_roots`): **`user`** — the personal tree,
`user:self`, rooted at identity and peer to org trees — and **`global`**. **running.**

**`user` is not a ring.** It is absent from `CONTAINER_TYPES` and from `RING_RANK`
(`ring_rank` returns `None`); it is a *root type*, not a container type. It rides along in every
chain (§3) and carries its own serving policy (§4, **F4**). Any code that ranks the personal root,
compares it outward, or offers it in a container-type menu is wrong against this clause. **running.**

**The inbox is a node of type `inbox` under the personal root** — not a root, not a resolver special
case. `init` creates it and there is one; pure capture opens an auto-created, auto-titled `thread`
under it (R11). **running.**

A person removes an empty `project` or `thread` at once, and one that holds things, where they
made it, with the confirm, with every place and item in it, never where another person's place
or item is in it or under it (`rest.md` §4.8); `init`'s nodes are never
removed. A removed node is marked, never read again, and covers nothing. **decided** (v0.7 §AO,
§AP): **running** for an empty place, for `init`'s nodes, for a removed node and for a place
that holds things that no other's access names; **not running** for one another's access names.

### Paths are computed, never stored

A node persists `{id, type, name, parent, created_at}`, with `made_by`, `named_by` and `made_for`
where an agent made or named it (`rest.md` §4.8; **decided, not running**, v0.7 §AO) and
`removed_at` once a person removed it (**a1p**, **running**): **the parent pointer is the only
location state**, and the path is derived by walking it (`NodeService.path`). Moving a node is a
metadata update — zero bytes move (v0.4 §16). Each ancestor renders root-first as `type:name`,
except `global`, which renders bare: `user:self/org:acme/project:p`. **running.** A person moves a
thread into another project only as `rest.md` §4.8 has it, and no other node moves; the move
changes the thread's parent alone, so its path, and every path beneath it, names its new project
at once, to whoever reads it (v0.7 §AS; **a1p**, **running**). `resolve_ref` accepts **either a node id or a path tail** — `project:health`,
`user:self/project:health`, or the bare `health`. A tail matches when each segment equals the full
`type:name` label or the name alone, against the same number of trailing path segments. **running.**

**A tail that matches more than one node is refused, and nothing is picked. [0.3 · 1, as revised by
the Chief on 2026-10-03]** The refusal names the matching paths, and the caller answers with a
longer path or the node id. Any rule that picks — recency of creation or of activity — can be
steered by whoever writes into one of the candidates, so **recency never disambiguates a path.**
**The candidates are only the nodes the caller can see**: a node the caller's token does not cover
answers exactly like an absent one, never makes a reference ambiguous, and is never named in the
refusal (`capabilities.md` §6). The names are listed sorted by path. **running**:
`NodeService.resolve_ref` raises `AmbiguousRef`, and the CLI and the MCP door answer with the
matches (#115).

**Auto-thread naming is fixed at creation. [0.3 · 2]** Pure capture names the thread from the
**first item's auto-title**, and the name does not change on its own. A later title pass may only
**propose** a rename, as a proposal the owner decides; it never renames. A thread that renamed
itself would change its own path, and paths are the addressing surface. **running** for the
first-item name; the rename proposal is **decided, not running**.

**The container's admin may rename a `project` or a `thread`** (`rest.md` §4.5; v0.7 §AK). The rule
above binds a rename that happens on its own, which stays a proposal; this rename is a person's own
act. It keeps the node's id and changes every path through the node. After a rename a path names
whatever bears the name now: a reference held as a path may stop resolving, or may come to name
another node that now bears the name, and nothing redirects from an old name. A rename can therefore
re-point a name, and the name it frees may be borne by a place that anyone whose token covers a
parent makes, a person or an agent, before the rename or after it; a read, a write or a grant still
addressed by the old path then reaches that place (`rest.md` §4.5). So a rename is kept to the
container's admin, as a confirmed act the chain records with the old and the new name, and a client
keeps ids. A place of any other type is not renamed: the inbox, the personal root and `global`
never, and the other types not in this change. **a1p**, **running** (`PATCH /v1/scopes/{id}`).
A place's name, made or
renamed on any surface, keeps `rest.md` §4.5's rule, and pure capture names a thread from a title by
that section's three steps (v0.7 §AK amends [0.3 · 2]). **a1p**, **running** where a place is made
(`NodeService.create`, the door, `egzoscore mk` and pure capture). **A client that keeps a place to act
on keeps its id, never its path, and acts on the id a path resolved to at once, never keeping a
path's resolution across a confirm or a later act**: what a path names may have changed, and what an
id names has not. **a1p**, **not running.**

## 3 · The chain

`NodeService.chain(scope, include_global=True)` returns the chain **innermost first**: (1) the scope,
then each ancestor up the tree, **stopping at and including an `exo` ancestor**, which ends the
*tree walk*; (2) then the **personal root**, if not already present; (3) then **`global`**, unless
`--no-global` (`include_global=False`). **running.**

**An `exo` ancestor ends the tree walk, not the chain.** `exo` is a branch beside the org tree and
**never inherits inward** (v0.4 §2), so the walk stops — but steps 2 and 3 still run: a chain under
an `exo` is `…/exo:x` → `user:self` → `global`, never `…/exo:x` alone. **running.**

### F1 · where the personal root sits

The ordering above **is F1's `between`**: the personal root lands after the org ancestors and before
`global`. Where `org:acme` sits under `user:self`, step 1 already produces it there; where org trees
are peers of the personal tree, step 2 appends it to the same position. Both yield `between`.
**running** — the only mode the skeleton has.

**F1** makes this a config key, `chain.personal_root: between | sovereign`, default `between` (§8).
**`sovereign`** inserts the personal root **immediately after the scope's own ring and before the
org ancestors** — personal preference beats org policy everywhere. **decided, not running.**
**The rationale, carried verbatim from F1 so it survives the freeze:** under `between`, *org policy
overrides personal preference inside org scopes, and personal preference still beats global
defaults*. That is why the default is `between`, and why the personal layer is inside the chain at
all rather than beside it (v0.3 §2 reason (2): the personal layer must ride along in every fetch).

**An org may forbid the inversion in its own branches**: `org.policy.sovereign_chain: deny` (§8).
Where an org denies it, the chain is `between` inside that subtree whatever the container-level key
says. **decided, not running.**

## 4 · Serving policy and resolution

Exactly as `model.SERVING_POLICY` runs it — `serve-unverified` at **`inbox`, `thread`, `project`**;
`verified-only` at **`team`, `org`, `exo`, `uxo`, `global`, and the personal root `user`** (**F4**).
**running.** A type absent from the mapping resolves to **`verified-only`**: the lookup is
`SERVING_POLICY.get(type, "verified-only")` and it **fails closed**, so a new container type that
forgets its entry withholds rather than leaks. **running.**
**F4's rationale, carried:** the personal root **rides along in every chain** (§3), so an unverified
item there reaches further than an unverified item in any org scope. **Reach implies verification** —
the same logic behind team-and-outward and behind rules-everywhere. The cost the Chief accepted: the
owner's own `add --scope user:self`, the rarest write in the system, costs one `trust approve`.

### Three invariants above the policy

1. **Rules are verified-only at every scope.** `kind: rule` is served only when
   `trust.status == verified`, at `inbox` and `thread` too. This is an **invariant, not a policy
   row** — it *overrides* the policy wherever that says `serve-unverified`
   (`VERIFIED_ONLY_KINDS`, `Resolver.serve`). **running.**
2. **Quarantined items are never served** — at any scope, under any policy, in **any status query**.
   `quarantined` is checked before the kind and before the policy, and no filter, flag or status
   argument reaches past it on a read path. **running.**
3. **Coverage is checked per layer, and an uncovered layer is absent — never an error.** The
   resolver skips a layer the token does not cover (`TrustEngine.covers`) and that layer does not
   appear in the response: **the token never learns the layer exists.** A partial chain and a chain
   with nothing in those layers are indistinguishable — silence-not-errors stated at the resolver
   boundary (`capabilities.md` §6, `storage.md` §5). Every layer is filtered **server-side, before
   serialization**: a surface that received the full chain and filtered it for display would
   satisfy the letter of this clause and break it. **running.**

### Most-specific-wins, and the visible chain

For each `(kind, key)` pair the **innermost** item wins. Outer items with the same pair are **still
returned**, each carrying `shadowed_by` set to the id of the item that beat it; the winner carries
`shadowed_by: null`. Items without a `key` never shadow and are never shadowed. **running.**

**`shadowed_by` is not a field of the item.** It is a property of *this resolution* — the same item
is shadowed in one chain and the winner in another — so it rides on the envelope the resolver wraps
each item in, never on the stored `ContextItem`. The envelope is `{item, layer, layer_type,
shadowed_by}`, typed as `ResolvedItem` in `_types.py`, and `layer`/`layer_type` are there for the
same reason: they say where this copy was found, which is also not the item's own business. An
implementation that persisted `shadowed_by` onto the item would have to rewrite stored items on
every resolution, and would serve one chain's answer to another chain. **running** for
`shadowed_by`, `layer` and `layer_type` (F10 — the clause ran in the skeleton with no typed home; it
has one now); the skeleton's fourth key, `trust`, is removed by the next paragraph.

**The item's trust status is not restated on the envelope. `ResolvedItem.trust` is removed** (the
Chief at the 0.3 freeze, taking a1p's reading in #104). It
is the item's own fact and has one home, `item.trust.status`; a surface that branches on invariant 2
above or on the serving policy reads it there and nowhere else. A second spelling of the same
status, nested one level outside the first, is the one a resolver could snapshot before
serialisation and serve stale — an envelope saying `verified` around an item quarantined in between
is exactly the read invariant 2 forbids, and the contract removes the field rather than naming which
copy wins. **decided, not running.** The walking skeleton's `Resolver.resolve` (`resolver.py`)
**does** emit a `trust` key beside `item` on every envelope, so this clause removes a running key,
not an unbuilt one. The skeleton shows no bug — `trust` and `item` are copied from the same
`item.status` in one pass, so they cannot differ there — and the removal is for the resolver Phase 1
builds, where the two reads need not be one. Phase 1 drops the key; a consumer of the envelope's
`trust` moves to `item.trust.status`.

**Clients may see the full chain, overridden values included** (v0.4 §7) — `shadowed_by` is the
mechanism, and it is deliberate: a client that sees only the winner cannot explain *why* a preference
took the value it did. Not a leak — every returned layer already passed coverage and the policy.

When the token lacks `fetch`, or does not cover the scope, `Resolver.resolve` returns
`{"scope": None, "chain": [], "items": [], "withheld": 0}`: the refusal carries every key a result
carries, `withheld` included, so no missing key is an oracle. **a1p** (#486); **running**
(`tests/test_skeleton.py`).

## 5 · Trust statuses

`unverified · verified · quarantined` (`context-item.md` §5). **running.**

**Writes land unverified — human and agent alike.** No capability, principal or flag makes a write
land verified. The owner's own `add` is unverified exactly as an agent's is; the difference between
them is the audit trail, not the status. **running.**

**Promotion is human-only.** `promote` demands the **interactive** principal and raises `HumanOnly`
otherwise — `approve.pending` sits outside the capability vocabulary, so a maximally granted client
(`admin` included) cannot reach it (`capabilities.md` §4). It stamps `trust.promoted_at`,
`trust.manifest` (§6's hash) and `provenance.approved_by`, and increments `lifecycle.version`. A
**quarantined item is not promoted** — lifting a quarantine is a separate deliberate act. **running.**

**Quarantine requires `curate`** and **propagates via `derived_from`**: quarantining an item also
quarantines every item derived from it, through every generation: each item whose
`provenance.derived_from` names it, each item derived from one of those, and so on, with reason
`derived from <id>`, the id of the item the quarantine was made on. An item already quarantined
keeps its own reason and a deleted item is not written again; the items derived from either are
reached through it. A chain of sources that comes back on itself is walked once. Every affected id
is recorded on the single `trust.quarantine` event (`events.md` §1), and the caller is told each
affected item it covers, one reached through an item it does not cover included. **running**;
every generation is **a1p**'s reading of v0.3 §5, which says a quarantine "propagates immediately
to descendants" (#486). `TODO(a1p)`: a chain that passes through an item removed with its place
(`rest.md` §4.8) ends at that item, because no read of the store lists the items of a removed
place (`storage.md` §3); going on past it needs one.

## 6 · The gate

**audience(node)** = every **live token whose coverage reaches that node** — people *and* agents,
each as `{token, owner, client, principal, role}`, ordered by token id. Coverage is computed down
the path at check time; a revoked token is never in an audience. **delta** = audience(to) −
audience(from), by token id. **running.**

**Zero delta** → the move executes and is **silently logged**: `gate.pass.silent` with
`audience_delta: none`. **Nonzero delta** → the move **does not execute**; a proposal is parked in
pending and `gate.propose` is logged. **running.** "Silently" means without interrupting the user,
**never** without an audit event: a zero-delta move that produced no `gate.pass.silent` entry is a
finding (`events.md` §4). A parked proposal carries, at minimum:

```
{items, from, to, from_path, to_path, audience, audience_delta, blast_radius,
 manifest, proposed_by{actor, principal, client}, reason, status, created_at}
```

`audience_delta` names **client, role and principal** for each newly-reached token — the gate shows
*who* gains sight, not a count. `blast_radius` is the number of current descendants of the target
that inherit what lands there. **The gate parks even for the interactive owner**: a nonzero delta is
a publish, and the confirm is a separate human act, never an inferred one. **running.**

### Inward is instant, and is not special-cased

**"Inward moves are instant" falls out of the delta rule rather than being implemented.** Audience
only grows outward, so moving inward can only *shrink* the set of tokens that reach the item;
audience(to) − audience(from) is empty and the zero-delta branch takes it. **There is no inward check
anywhere in the gate, and there must not be one** — the `outward` flag on `gate.pass.silent` is a
recorded detail, never a branch condition. `WALKING-SKELETON.md` §5 asks for this sentence by name;
it is here so an implementation cannot "optimize" the gate by testing ring rank and thereby make
inward-ness the rule instead of its consequence. **running.**

### Approval recomputes the manifest — TOCTOU is closed in the contract

`manifest = sha256(canonical({items: sorted(item_ids), target, audience}))`. **running.**

`trust approve <proposal>` **recomputes the manifest from current state and refuses on mismatch**:
the proposal moves to status **`stale`**, an **`approval.stale`** event is written (a TOCTOU refusal
is not a human "no" — freeze item 39, `events.md` §1), and nothing moves. The approver must re-propose against the audience they can actually see. `execute` and
`deny` are both **human-only** (`gate.confirm`); a client principal can only propose. **running.**
This is **contract text, not an implementation detail.** What the Chief approved was a named
audience; a token minted between proposal and approval makes the approval one for a different act
than the one displayed. An implementation that executed against the *stored* manifest would pass
every test that does not mint a token mid-flight — and would break the only thing the gate is for.

### Proposing carries the same floor as moving — `organize` (#94)

**Both branches of the gate require `organize` at the source scope.** Parking a proposal is not a
cheaper way to touch an item than moving it. **running** (Chief, 2026-10-03, resolving #94). A
widening move also needs **`publish`** (freeze item 3, `capabilities.md` §1); that check comes after
the delta, and it refuses with **the same text** as the `organize` floor, so neither refusal says
which branch the move would have taken.

**The capability is checked before the delta is computed**, and that order is part of the clause.
A token without `organize` is refused identically whichever branch its move would have taken, so it
never learns from the refusal whether the destination's audience is wider than the source's. Check
the delta first and the gate answers a question about who can see what, to a caller that may not
move the item at all — §4 invariant 3's rule arriving at the gate.

The reason the floor is the *same* one rather than a lower one: a proposal **is** a move the mover
is asking a human to confirm, so it cannot cost less than the move. Were the nonzero path uncapped,
a `reader` token holding only `fetch` could fill the owner's pending queue — the one surface the
owner approves from — and the cheapest token in the vocabulary would hold a write-shaped channel
into the owner's attention. That is a denial-of-attention surface built out of the gate that exists
to protect attention.

The floor is not a second human-only rule and does not weaken the first: `organize` buys the right
to **ask**, and `gate.confirm` stays human-only (§6 above, `capabilities.md` §4), so a token holding
`organize` — `admin` included — still cannot execute what it parked.

## 7 · Structure creation — a floor, not a capability (F2)

Creating a container is governed by a **per-node scope-policy floor**, not a seventh capability:
`node.policy.structure_floor ∈ {thread, project, team, org, exo}`, default **`project`** (§8).
Creating a container whose type is **strictly above the floor by ring rank**, at that parent,
requires **`admin`**; at or below the floor the baseline applies and no `admin` is needed.

With the default floor `project` (rank 2), `thread` and `project` are baseline while `team`, `org`
and `exo` need `admin` — which is v0.3 §2's sentence exactly. **running** as the default floor
(`BASELINE_CREATE`, `NodeService.create`); the **per-node policy object is decided, not running**.
**This is what keeps the vocabulary six wide.** *"Six capabilities are the ENTIRE vocabulary"* is a
DECIDED sentence (v0.3 §5); a seventh `structure` capability would break it and hand an agent
structural power without the `admin` warning attached. `token ls` stays six columns
(`capabilities.md` §1). `inbox` and `global` are **never created** through this path — they exist
from `init`, and `create` refuses both, as it refuses `uxo` (§1). **running.**

For an agent's grant (`rest.md` §4.8) the floor is not all: it creates a container only holding
`organize` and `fetch` at that parent (**decided, not running**, v0.7 §AO), and only a `thread` in
a `project` or a `project` in a `project` or the personal root (**a1p**, **not running**), within
its bound (**decided, not running**). The floor is unchanged for a person and for a container
token.

`NodeService.create` answers a parent the token does not cover as it answers an absent one, before
it looks at `admin`: a token scoped to `project:a` cannot create an `org` beside `project:b`, so
`admin` is held at that parent and never scope-free. **a1p** (#486); **running**
(`tests/test_skeleton.py`).

## 8 · The container-config object

**Four of the freeze's six are decided, not running** (five until #117, **a1p**): nothing sets
them, and each is a constant in `model.py`. F1 needs **two** configurable values, F2 and F5 one
each, and R11 **two** more, so the freeze introduced **one object** rather than six ad-hoc settings,
defined here. The sixth, `blobs.staging_retention_days`, **runs** with the upload (`rest.md` §4.4):
`GET /v1/pending` reads it. Another, `step_up.window_seconds`, **runs** too (**a1p**, #117,
running): `egzoscore config set` sets it to a whole number of seconds from `0` to `300`, its
default, one length for every ring pair's window (each window still covers only its pair and shape),
so the key shortens the window or puts the default back and never lengthens it: a deployment can
make the gate stricter than the default, never weaker (the upper bound is this reading's, not the
freeze's). **a1p** (#117, running): setting it is an admin's act by the owner's token, recorded
by `config.set` as every key here is, and is not itself confirmed, so putting the default back
after `0` needs no presence proof. **a1p** (#117, running): the step-up window and the confirm's
challenge read it as it stands at each act, and a window a press opens lasts no longer than the
page pressed on stated, nor than the key as it stands at the press: a key raised between the page
and the press opens nothing the person was not shown. Contract
v1.1 adds the provider's five, the container's public origin and the confirm's one
(`identity.md` §2) and the upload's `blobs.upload_max_bytes` and `blobs.agent_kept_max_bytes`
(`rest.md` §4.4), and those **run**:
`egzoscore config set` and `egzoscore link` set them, `config.set` records each change, and the
identity, door, confirm and upload code reads them on every request. That is **fifteen keys**; the
table below has fifteen rows. (The counts are
spelled out because a sentence here once outlived its table.) Only a key some code reads is
settable: a key set but never read would tell the owner something false.

| key | default | applies at | may a deployment change it? |
|---|---|---|---|
| `chain.personal_root` | `between` | container | **yes** — F1's inversion key (§3) |
| `org.policy.sovereign_chain` | `allow` | org node | **yes** — forbids inversion in that subtree (§3) |
| `node.policy.structure_floor` | `project` | node | **yes** — set on an org, inherited by its subtree (§7) |
| `blobs.inline_max_bytes` | `65536` (64 KiB) | container | **yes** — F5 (`storage.md` §4) |
| `blobs.staging_retention_days` | `30` | container | **yes** — R11, as amended by v0.7 §Z: 30 days, then ask (`rest.md` §4.4) |
| `step_up.window_seconds` | `300` (≈5 min) | container, per source→destination **ring pair** | **yes, including `0`** — R11; `0` is *no grace period*, never *no check* |
| `identity.issuer` | absent | container | **yes** — the provider's issuer URL; absent, the container accepts only its own `Token` (`identity.md` §1–§2) |
| `identity.client_id` | absent | container | **yes** — this container's own OAuth client at the provider (`identity.md` §3a) |
| `identity.audience` | `authenticated` | container | **yes** — the `aud` an access token must carry (`identity.md` §3) |
| `identity.algorithms` | `ES256 RS256` | container | **yes** — asymmetric algorithms only; never `none`, never `HS*` |
| `identity.browser_origins` | `https://egzos.io` | container | **yes** — the origins the REST door answers CORS for (`identity.md` §6) |
| `identity.origin` | absent | container | **yes** — the origin clients reach the container at; absent, the origin `serve` binds (`identity.md` §2, §7) |
| `confirm.allow_button` | `true` | container | **yes** — whether the confirm accepts the button; `false` requires Face ID / Touch ID (`identity.md` §5) |
| `blobs.upload_max_bytes` | `104857600` (100 MiB) | container | **yes** — the largest artifact one upload may carry (`rest.md` §4.4) |
| `blobs.agent_kept_max_bytes` | `1073741824` (1 GiB) | container | **yes** — the bytes the uploads one agent opened may keep (`rest.md` §4.4's bound) |

A deployment that omits the object gets the defaults, and the defaults are exactly what the skeleton
runs as constants — so `between` + floor `project` + 64 KiB is both the shipped default and the
observed behaviour. The identity keys' defaults leave a container with no provider: it accepts only
its own `Token`, exactly as before v1.1.

### The dotted keys above are the names on the wire

**The left column is canonical.** `chain.personal_root`, `org.policy.sovereign_chain`,
`node.policy.structure_floor`, `blobs.inline_max_bytes`, `blobs.staging_retention_days` and
`step_up.window_seconds` are what a config file carries and what the wire carries; no other spelling
of them is a key. `_types.py`'s `ContainerConfig` spells each with underscores because a dotted name
is not a Python identifier, and it carries **one named mapping**,
`CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY`, from the key here to the field there — the same device as
`PROPOSAL_WIRE_KEY_FROM` for the wire's `from` against `Proposal.from_`. A loader that does not
consult the mapping does not read this table's keys at all; it silently ignores every one of them
and serves the defaults. **decided, not running** (Chief, 2026-10-03).

**A key that is present with the value `0` is a value.** Loaders coerce, and in Python `0` is falsy:
`config.get(key) or DEFAULT` returns `300` for an org that set `step_up.window_seconds` to `0` —
the strictest setting in the table silently replaced by the laxest one the deployment refused. The
rule is therefore stated rather than assumed: **absence is tested by absence, never by
truthiness**, for every key here, and `0` reaches the reader as `0`. For
`step_up.window_seconds` specifically, **`0` means no grace period** — every human-only act then
needs presence proven at the act itself, which is the *strictest* reading and the one
`authorization-server.md` §10 enforces; it never means the check is off. It fails safe in the only
direction that matters.

Four notes the table cannot carry:

- **`chain.personal_root`** is per-deployment by F1 and "invertible **per user**" by R11 — the same
  key in a single-owner container, which is all v0.1 has. Recorded so the freeze reads a known
  equivalence rather than a contradiction.
- **`org.policy.sovereign_chain` defaults to `allow`** ([0.3 · 4]): F1 says an org *may* forbid
  inversion, and a permission that must first be granted before it can be withheld is not a
  permission to withhold.
- **`step_up.window_seconds`** is per source→destination ring pair and **manifest-shape bounded**
  (R11) — a window opened for one shape of act does not cover another. **Zero is supported, and
  means no grace period** (above). Because the key is per pair, **the window that gates a human-only
  act is the window of the ring pair that act crosses**, source → destination — never a single
  global window; `authorization-server.md` §10 states this at `yes.consume`, where the window is
  read. `step_up` runs (`events.md` §1: the MVP tap, ahead of Phase 2.2); the *key* is frozen
  (its name; it runs since #117, **a1p**).
  **a1p** (#117, running): the environment variable `EGZOS_STEP_UP_WINDOW_SECONDS` is no key and no
  second spelling of this one: no config file and no wire carries it, and nothing writes it. It is
  one process's way to shorten the window further, for an operator and for tests: set to a number,
  that process's window is the smaller of it and the key (stored, else the default), so it never
  lengthens what the owner stored and the stored key is always read; unset or empty, the key alone
  is the window. `config get` shows the key, never the variable.
- **`blobs.staging_retention_days`** closes `storage.md` §4's `TODO(a1p)` on abandoned staged bytes,
  written before this key existed: R11 ratified 30 days cold, then purge, and v0.7 §Z amends it to
  30 days, then ask — nothing is deleted on a timer (`rest.md` §4.4). It covers **staged**
  bytes only. v1.0 never deletes *promoted* bytes behind a tombstoned item, but for an agent's kept
  file that no person promoted, whose bytes stay 30 days in the place for deleted bytes, a fixed
  span no key changes (`storage.md` §4, v0.7 §AN); an owner purge act is `[v1.1]` ([0.3 · 44];
  `storage.md` §4). Once v0.7 §AW runs, a removed file's bytes in the promoted store also stay 30
  days in the place for deleted bytes and are then erased where the remover saved it (`storage.md`
  §4; **decided**, the Chief, 2026-12-02; **not running**), the same fixed span.

**The object lives in `ContainerState`, and changing a key is an `admin` act that emits
`config.set`. [0.3 · 40]** The config is read on the resolution path (`chain.personal_root`), the
structure path (`structure_floor`) and the blob path (`inline_max_bytes`), so it is never delegated
(F3). Trust gates the change on `admin`, because **a config surface Trust does not gate is a way to
widen an audience without passing the gate.** `config.set`'s shape is `events.md` §1's.
**decided, not running.** TODO(a1p): `storage.md` §3 lists only running methods, so the config
method group's signatures arrive with the Phase 1 issue that builds the config surface.

**A config key MUST NOT hold a secret value.** `config.set` writes the value after the change into
the chain (`events.md` §1), and the chain is exported with the container and read by its audience,
so a secret held as a key would be published by the act that set it. The container's own secrets —
the browser-login secret (`authorization-server.md` §11, [0.3 · 7]) and the `BlobGrant` MAC key
(`context-item.md` §3, [0.3 · 45]) — are therefore never config keys, and a key added to the table
later is added only if its value is not a secret. **a1p**, the binding of [0.3 · 40] onto
`events.md` §4 invariant 4.

## 9 · What this document does not fix

The item's own shape, `visibility.ring` and `content` → `context-item.md`. Capabilities, role
bundles, principals, tokens, coverage and human-only acts → `capabilities.md`. The event list, the
entry shape and the hash chain → `events.md`. How nodes, tokens and proposals are **persisted**, and
`BlobGrant`'s rendering → `storage.md`. **Who may call the container, and the confirm, are `identity.md`** (v1.1; the
retired `authorization-server.md` is the 0.3 record); nothing above constrains them beyond §5's
human-only clause.
Presence is the confirm (`identity.md` §5, v1.1), which retires the localhost step-up tap; the agent
consent page is egzos.io's. `step_up.window_seconds` and the `step_up` event (running since the MVP
tap) stay frozen.
