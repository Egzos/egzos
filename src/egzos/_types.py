# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Shared types — owned by a1p-planner.

The typed face of ``spec/contracts/``. Nothing here is invented: every name below is derived from
the running walking skeleton (``chief/walking-skeleton``) and carries the contract document it
belongs to. Shapes marked in the contracts as *decided, not running* are typed here too, so that
Phase 1 builds against the frozen surface rather than the skeleton's.

**Frozen at 0.3 with the contracts it types** (Chief, 2026-10-08; ``spec/contracts/README.md``).
A change to a vocabulary here is a change to a frozen contract: a ``contract-change`` escalation,
never a drive-by.

Covers all six documents: ``context-item.md``, ``capabilities.md``, ``events.md`` (issue #26),
``storage.md`` (issue #27), ``container.md`` (issue #28) and ``authorization-server.md`` (#67 and
#61, with the 0.3 decisions written in by #109). Consolidated by #30: one naming convention
(``SCREAMING_CASE`` runtime values derived from ``CamelCase`` types), no Literal union defined
twice, and ``__all__`` complete (``tests/_types/test_exports.py``) and isort-sorted (ruff RUF022).
"""

from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
from contextlib import AbstractContextManager
from types import MappingProxyType
from typing import Any, Literal, NamedTuple, NotRequired, Protocol, TypedDict, get_args

# The runtime tuples below are DERIVED from their Literal unions, never written out twice: a
# vocabulary that can drift from its own type is a vocabulary that will.

# --- capabilities, principals, tokens (spec/contracts/capabilities.md) ---------------------

Capability = Literal["fetch", "remember", "organize", "publish", "curate", "admin"]
#: The ladder order. Six is the ENTIRE vocabulary (v0.3 §5, DECIDED); `structure` is a per-node
#: scope-policy floor (F2), not a seventh capability.
CAPABILITIES: tuple[Capability, ...] = get_args(Capability)

Role = Literal["reader", "contributor", "operator", "curator", "admin"]
#: Expanded at mint time — the token carries capabilities, never the bundle name.
ROLE_BUNDLES: dict[Role, frozenset[Capability]] = {
    "reader": frozenset({"fetch"}),
    "contributor": frozenset({"fetch", "remember"}),
    "operator": frozenset({"fetch", "remember", "organize", "publish"}),
    "curator": frozenset({"fetch", "remember", "organize", "publish", "curate"}),
    "admin": frozenset(CAPABILITIES),
}

Principal = Literal["interactive", "client", "none"]
#: `none` is an AUDIT ENTRY's principal, never a token's (capabilities.md §3, [0.3 · 34]): the
#: pre-authorization appends that have no caller to name (authorization-server.md §12.2).
PRINCIPALS: tuple[Principal, ...] = get_args(Principal)

#: What a token, an audience member or an item's provenance can carry: `none` excluded by type, so
#: a token minted for nobody is a type error rather than a value a check has to remember to refuse.
TokenPrincipal = Literal["interactive", "client"]
TOKEN_PRINCIPALS: tuple[TokenPrincipal, ...] = get_args(TokenPrincipal)

#: Outside the capability vocabulary by construction: no token reaches these, `admin` included.
#: A client principal can only propose. Not configurable, at any deployment.
HUMAN_ONLY_ACTS: tuple[str, ...] = ("gate.confirm", "yes.consume", "approve.pending")


class Token(TypedDict):
    """`scopes` are node ids; coverage is computed down the path AT CHECK TIME. `["*"]` = owner."""

    id: str
    principal: TokenPrincipal
    owner: str
    client: str
    capabilities: list[Capability]
    scopes: list[str]
    created_at: str
    last_used: str | None
    revoked: bool
    expires_at: str | None


# --- the item (spec/contracts/context-item.md) ---------------------------------------------

Kind = Literal["memory", "preference", "skill", "artifact", "integration", "alias", "rule"]
KINDS: tuple[Kind, ...] = get_args(Kind)

TrustStatus = Literal["unverified", "verified", "quarantined"]
TRUST_STATUSES: tuple[TrustStatus, ...] = get_args(TrustStatus)

#: Rules are served verified-only at EVERY scope, overriding the per-container serving policy.
VERIFIED_ONLY_KINDS: frozenset[Kind] = frozenset({"rule"})


class TextContent(TypedDict):
    body: str
    auto_title: str
    title_engine: str


class ArtifactContent(TypedDict):
    """`inline` is present ONLY when size <= blobs.inline_max_bytes AND mime matches text/*."""

    sha256: str
    mime: str
    size: int
    filename: str
    auto_title: str
    title_engine: str
    inline: NotRequired[str]


class Provenance(TypedDict):
    """All six keys present, null where unknown — never absent-vs-unset."""

    actor: str | None
    principal: TokenPrincipal | None
    client: str | None
    derived_from: str | None
    imported_from: str | None
    approved_by: str | None


class Trust(TypedDict):
    """`promoted_at`/`manifest` accompany `verified`; `reason`/`at` accompany `quarantined`."""

    status: TrustStatus
    promoted_at: NotRequired[str]
    manifest: NotRequired[str]
    reason: NotRequired[str]
    at: NotRequired[str]


class Lifecycle(TypedDict):
    created_at: str
    updated_at: str
    version: int
    tombstoned: NotRequired[bool]


class ContextItem(TypedDict):
    """`scope` is a LOCATION, not an identity. Unknown fields survive round-trip (see below)."""

    id: str
    kind: Kind
    scope: str
    content: TextContent | ArtifactContent
    key: str | None
    tags: list[str]
    provenance: Provenance
    trust: Trust
    lifecycle: Lifecycle
    visibility: dict[str, Any]


#: Fields an implementation knows. Anything else on the wire MUST be preserved verbatim and written
#: back unchanged — the contract fixes the behaviour, not the carrier the skeleton calls `extra`.
CONTEXT_ITEM_FIELDS: tuple[str, ...] = (
    "id",
    "kind",
    "scope",
    "content",
    "key",
    "tags",
    "provenance",
    "trust",
    "lifecycle",
    "visibility",
)


class ResolvedItem(TypedDict):
    """One item as a resolution returns it (container.md §4).

    `shadowed_by` is a property of THIS resolution, not of the item: the same item is shadowed in
    one chain and the winner in another. It is the id of the item that beat this one on its
    `(kind, key)` pair, or `None` for the winner and for every item without a `key`. `layer` and
    `layer_type` are here for the same reason — where this copy was found is not the item's own
    business. `layer_type` is a `ContainerType` or a `RootType`, as `Node.type` is, and is the key
    `SERVING_POLICY` is read by. Nothing here is ever persisted onto the `ContextItem`.

    The item's trust status is deliberately NOT a key here. It has one home,
    `item["trust"]["status"]`, and a `TrustStatus` restated on the envelope would be the same fact
    in two places with no rule for which wins when they differ — the copy a resolver snapshots
    before serialisation, and serves a quarantined item under. Read it from the item. The walking
    skeleton's resolver does emit a `trust` key here; the 0.3 freeze removed it (container.md §4),
    and Phase 1's resolver drops it.

    The envelope AROUND this list (`{scope, chain, items, withheld}`) is not typed here. A silent
    refusal carries the same four keys, `withheld: 0` included (`container.md` §4).
    """

    item: ContextItem
    layer: str
    layer_type: str
    shadowed_by: str | None


class BlobGrant(TypedDict):
    """Minted by TRUST, never by Store/Vault (F5). Store renders it; it decides nothing.

    `sig` is an HMAC over the descriptor with a container key ([0.3 · 45]); the grant id is not the
    bearer secret. Redeemed at the REST door, once, within `BLOB_GRANT_LIFETIME_SECONDS` (rest.md
    §6).
    """

    sha256: str
    item: str
    token: str
    expires_at: str
    sig: str


#: rest.md §6 — a `BlobGrant`'s `expires_at` is its mint time plus this, and the first verified
#: redemption spends it. A fixed contract value, never a config key: the Chief on #165 item 1,
#: option (a), 2026-10-09. A leaked grant URL is dead after one pull or five minutes at most.
BLOB_GRANT_LIFETIME_SECONDS: int = 300


class UploadAddress(TypedDict):
    """rest.md §4.4 item 2a: the single-use address for an upload's bytes, signed by TRUST under
    §6's key over these fields but `sig`, with `"use": "upload"` beside them, which no `BlobGrant`
    carries. `size` is the declared length as its decimal string, the way the URL writes it."""

    upload: str
    opener: str
    size: str
    sha256: str
    expires_at: str
    sig: str


#: rest.md §4.4 item 2a — an upload address lives this long from its issue, a fixed contract
#: value, and none is issued for an upload with less than this left.
UPLOAD_ADDRESS_LIFETIME_SECONDS: int = 900


# --- what the REST door serves (rest.md §4.6) ------------------------------------------------

#: rest.md §4.6 — `GET /v1/limits`' `contract`: the contract set's version (`spec/contracts/
#: README.md`).
CONTRACT_VERSION: str = "1.1"

#: rest.md §4.6 — every word `GET /v1/limits`' `features` may name, one per thing the door serves
#: beyond the set as release 0.2.0 served it. A door names a word only once its code runs, and
#: only where every condition §4.6 sets for it holds; a client ignores a word it does not know.
DoorFeature = Literal["terminals.machine", "items.rename", "scopes.rename", "grants.own",
                      "scopes.remove", "scopes.tree", "scopes.move", "files.names",
                      "files.names.acts"]
DOOR_FEATURES: tuple[DoorFeature, ...] = get_args(DoorFeature)


# --- the audit chain (spec/contracts/events.md) ---------------------------------------------

Event = Literal[
    "container.init",
    "node.create",
    "item.add",
    "blob.put",
    "context.fetch",
    "blob.pull",
    "item.move",
    "gate.pass.silent",
    "gate.propose",
    "approval.promote",
    "approval.execute",
    "approval.deny",
    "approval.stale",
    "trust.quarantine",
    "step_up",
    "token.mint",
    "token.revoke",
    "item.tombstone",
    "blob.grant",
    "authz.login",
    "authz.redeem",
    "authz.refuse",
    "authz.release",
    "authz.reject",
    "authz.render",
    "authz.tally",
    "authz.revoke_refuse",
    "authz.grant",
    "client.register",
    "config.set",
    "rest.tally",
    "identity.grant",
    "identity.revoke",
    "gate.pass.confirmed",
    "item.copy",
    "identity.credential",
    "upload.put",
    "upload.discard",
    "blob.delete",
    "blob.purge",
    "node.remove",
    "blob.rotate",
    "node.move",
    "node.rename",
    "item.rename",
]
#: An append whose event name is not here MUST be rejected. `approval.stale` is a TOCTOU refusal,
#: split from a human `approval.deny` (freeze item 39); `step_up` runs (the MVP tap, ahead of 2.2);
#: `blob.grant` runs with the REST door's grants (F5, rest.md §6). The eight `authz.*` names that
#: do not run and `client.register` are IN the vocabulary, so a validator built on this tuple
#: accepts them: decided at the 0.3 freeze
#: (authorization-server.md §12 rows (a), (b), (d)–(h), §11.9, §9.3 and §5;
#: [0.3 · 29, 31, 33, 36], #140, #144), with no AS in this tree to emit them; so is `config.set`
#: (container.md §8, [0.3 · 40]), with no config surface; and so is `rest.tally`, the REST door's
#: per-window tally (rest.md §2, the Chief on #165 items 2 and 3), with no REST door in this tree.
#: `config.set` runs since `egzoscore config set` and `egzoscore link` (contract v1.1);
#: `identity.grant` and `identity.revoke` are `identity.md` §4's, running with the grants they
#: record; `blob.delete` is storage.md §4's, running with the move to the place for deleted bytes,
#: and `blob.purge` with the pass that deletes them for good; `node.remove` is rest.md §4.8's,
#: running with the removal of an empty place; `node.move` is its move of a thread, running with
#: `POST /v1/scopes/{id}/move`; `node.rename` is §4.5's rename of a place, appended by the store,
#: and `item.rename` its rename of an item, appended by the store too.
#: events.md §1 says the same thing from the contract's side.
EVENTS: tuple[Event, ...] = get_args(Event)

#: The only events an entry with `principal: none` may carry (events.md §2): the caller-less rows
#: (a), (b), (d), (e) and (h) of authorization-server.md §12.2, and the REST door's tally (rest.md
#: §2, #165). An append with `principal: none` under any other event MUST be rejected — a read or an
#: act is never unattributed. The converse binds too: an append under one of these six MUST carry
#: `principal: none` (events.md §2). [0.3 · 34]
PRINCIPAL_NONE_EVENTS: tuple[Event, ...] = (
    "authz.login",
    "authz.redeem",
    "authz.refuse",
    "authz.release",
    "authz.tally",
    "rest.tally",
)

#: Genesis `prev_hash`: 64 ASCII zeros.
GENESIS_HASH: str = "0" * 64


class AuditEntry(TypedDict):
    """hash = sha256(prev_hash || canonical(entry minus `hash` and `seq`)).

    `canonical` is contract, not implementation: sorted keys, no whitespace, non-ASCII preserved.
    Never put a token value, a grant signature or blob bytes in `details`.
    """

    seq: int
    ts: str
    event: Event
    actor: str
    principal: Principal  # `none` only under PRINCIPAL_NONE_EVENTS (events.md §2)
    subject: str | None
    scope: str | None
    details: dict[str, Any]
    prev_hash: str
    hash: str


# --- containers, the chain and the gate (spec/contracts/container.md) -----------------------

ContainerType = Literal["inbox", "thread", "project", "team", "org", "exo", "uxo", "global"]
#: Declaration order IS ring rank. `enterprise` is omitted from the vocabulary (v0.5 §A); `uxo`
#: keeps rank 6 and is never instantiated (R11), so the ranks around it stay stable.
CONTAINER_TYPES: tuple[ContainerType, ...] = get_args(ContainerType)
#: An ATTRIBUTE — UI order and the gate's outward test — never the resolution order (container.md
#: §1). The chain is the tree walk, and its ranks need not be monotonic.
RING_RANK: dict[ContainerType, int] = {t: i for i, t in enumerate(CONTAINER_TYPES)}

RootType = Literal["user", "global"]
#: Tree roots. `user` is the personal tree (`user:self`) and is NOT a ring: it has no entry in
#: RING_RANK and still rides along in every chain (container.md §2).
ROOT_TYPES: tuple[RootType, ...] = get_args(RootType)

ServingPolicy = Literal["serve-unverified", "verified-only"]
#: Keyed by container type AND by the `user` root (F4). A type absent from this mapping MUST be
#: treated as `verified-only`: the lookup fails closed, so a forgotten entry withholds, never leaks.
SERVING_POLICY: dict[str, ServingPolicy] = {
    "inbox": "serve-unverified",
    "thread": "serve-unverified",
    "project": "serve-unverified",
    "team": "verified-only",
    "org": "verified-only",
    "exo": "verified-only",
    "uxo": "verified-only",
    "global": "verified-only",
    "user": "verified-only",  # F4 — the personal root rides along everywhere: reach → verification
}


class Node(TypedDict):
    """A container. `parent` is the ONLY location state; the path is computed from it, so moving a
    node is a metadata update (v0.4 §16). `type` is a `ContainerType` or a `RootType`.
    """

    id: str
    type: str
    name: str
    parent: str | None
    created_at: str


class AudienceMember(TypedDict):
    """One live token whose coverage reaches a node — people AND agents, never a count."""

    token: str
    owner: str
    client: str
    principal: TokenPrincipal
    role: Role


ProposalStatus = Literal["open", "executed", "denied", "stale"]
#: `stale` is written when approval recomputes the manifest and it no longer matches — the TOCTOU
#: close is contract, not an implementation detail (container.md §6).
PROPOSAL_STATUSES: tuple[ProposalStatus, ...] = get_args(ProposalStatus)


class Proposal(TypedDict):
    """A move parked at the gate: nonzero audience delta, awaiting a human-only confirm. `manifest`
    binds the approval to `{items, target, audience}`; `execute` recomputes it and refuses on
    mismatch. `approved_by`/`executed_at` appear only once executed.
    """

    id: str
    status: ProposalStatus
    kind: Literal["move"]
    items: list[str]
    from_: str
    to: str
    from_path: str
    to_path: str
    audience: list[AudienceMember]
    audience_delta: list[AudienceMember]
    blast_radius: int
    manifest: str
    proposed_by: dict[str, Any]
    reason: str
    created_at: str
    executed_at: NotRequired[str]
    approved_by: NotRequired[str]


#: The wire key is `from`, which is a Python keyword; `Proposal` spells it `from_` and every
#: (de)serializer MUST map the two. Named here so no implementation invents a third spelling.
PROPOSAL_WIRE_KEY_FROM: str = "from"

StructureFloor = Literal["thread", "project", "team", "org", "exo"]
#: F2: a per-node scope-policy floor, NOT a seventh capability. Creating a container strictly above
#: the floor by ring rank, at that parent, needs `admin`. Keeps the vocabulary six wide.
STRUCTURE_FLOORS: tuple[StructureFloor, ...] = get_args(StructureFloor)

PersonalRootMode = Literal["between", "sovereign"]


class ContainerConfig(TypedDict):
    """The one config object F1, F2, F5 and R11 each needed (container.md §8).

    *Decided, not running* — the skeleton has no config surface and every value below is a constant
    in `model.py`. `CONTAINER_CONFIG_DEFAULTS` is exactly what it runs, so the shipped default and
    the observed behaviour are the same thing.
    """

    #: F1 — `sovereign` puts the personal root before the org ancestors. Per container.
    chain_personal_root: PersonalRootMode
    #: F1 — an org forbids the inversion inside its own subtree. Per org node.
    org_policy_sovereign_chain: Literal["allow", "deny"]
    #: F2 — per node, inherited by the subtree.
    node_policy_structure_floor: StructureFloor
    #: F5 — at or below this, and `text/*` only, a fetch carries the bytes inline.
    blobs_inline_max_bytes: int
    #: R11 as v0.7 §Z amends it — staged blobs: 30 days, then ask; nothing is deleted on a timer.
    blobs_staging_retention_days: int
    #: R11 — per source→destination ring pair, manifest-shape bounded, org-configurable to ZERO.
    step_up_window_seconds: int
    #: identity.md §2 — the issuer URL; absent, no provider (the container's own `Token` only).
    identity_issuer: str | None
    #: identity.md §2 — this container's own OAuth client at the provider (§3a).
    identity_client_id: str | None
    #: identity.md §2 — the `aud` an access token must carry.
    identity_audience: str
    #: identity.md §2 — the signing algorithms accepted, space-separated; never `none` or `HS*`.
    identity_algorithms: str
    #: identity.md §2 — the origins the REST door answers CORS for (§6), space-separated.
    identity_browser_origins: str
    #: identity.md §2 — the origin clients reach the container at; absent, the one `serve` binds.
    identity_origin: str | None
    #: identity.md §2, §5 — whether the confirm accepts the button proof; `false`: biometric only.
    confirm_allow_button: bool
    #: rest.md §4.4 — the largest artifact one upload may carry, in bytes.
    blobs_upload_max_bytes: int
    #: rest.md §4.4 — the bytes the uploads one agent opened may keep, counted per agent.
    blobs_agent_kept_max_bytes: int


CONTAINER_CONFIG_DEFAULTS: ContainerConfig = {
    "chain_personal_root": "between",
    "org_policy_sovereign_chain": "allow",  # Chief decision [0.3 · 4], container.md §8
    "node_policy_structure_floor": "project",
    "blobs_inline_max_bytes": 64 * 1024,
    "blobs_staging_retention_days": 30,
    "step_up_window_seconds": 300,
    "identity_issuer": None,
    "identity_client_id": None,
    "identity_audience": "authenticated",
    "identity_algorithms": "ES256 RS256",
    "identity_browser_origins": "https://egzos.io",
    "identity_origin": None,
    "confirm_allow_button": True,
    "blobs_upload_max_bytes": 100 * 1024 * 1024,
    "blobs_agent_kept_max_bytes": 1 << 30,
}

#: Wire key -> `ContainerConfig` field. **The dotted names are canonical** (container.md §8): they
#: are what a config file and the wire carry, and no other spelling of them is a key.
#: `ContainerConfig` underscores them only because a dotted name is not a Python identifier — the
#: same situation as the wire's `from` against `Proposal.from_`, named by `PROPOSAL_WIRE_KEY_FROM`.
#:
#: A loader that does not consult this mapping does not read §8's keys at all: it silently ignores
#: every one of them and serves `CONTAINER_CONFIG_DEFAULTS`. That is the failure this constant
#: exists to prevent — an org that sets `step_up.window_seconds` to `0` gets `0`, not the 300 it
#: refused.
#:
#: Loading rule, from the same clause: **absence is tested by absence, never by truthiness.** `0`,
#: `""` and `False` are values. `cfg.get(wire_key) or default` is wrong for every row below and
#: silently wrong for the one row where it matters most.
CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY: dict[str, str] = {
    "chain.personal_root": "chain_personal_root",
    "org.policy.sovereign_chain": "org_policy_sovereign_chain",
    "node.policy.structure_floor": "node_policy_structure_floor",
    "blobs.inline_max_bytes": "blobs_inline_max_bytes",
    "blobs.staging_retention_days": "blobs_staging_retention_days",
    "step_up.window_seconds": "step_up_window_seconds",
    "identity.issuer": "identity_issuer",
    "identity.client_id": "identity_client_id",
    "identity.audience": "identity_audience",
    "identity.algorithms": "identity_algorithms",
    "identity.browser_origins": "identity_browser_origins",
    "identity.origin": "identity_origin",
    "confirm.allow_button": "confirm_allow_button",
    "blobs.upload_max_bytes": "blobs_upload_max_bytes",
    "blobs.agent_kept_max_bytes": "blobs_agent_kept_max_bytes",
}


# --- what the retired authorization server left (authorization-server.md, identity.md §9) -------
#
# The AS is retired and its code removed (identity.md §9). What stays is what a living contract
# still names: the throttle vocabulary and rates the REST door runs on (rest.md §2 item 7), and the
# closed cause and decision vocabularies `events.md` §1 cites for its `authz.*` rows. The AS-only
# shapes (client registrations, metadata, codes, sessions, user codes, lifetimes) went with it.

#: §12.1 rule 5 — the closed `surface` vocabulary a throttle-release entry carries, and (§12.2)
#: a1p's reading of what `actor` carries on every pre-authorization append, as a `Literal` alias
#: read back with `get_args`, matching the pattern `Capability`/`CAPABILITIES` and
#: `Principal`/`PRINCIPALS` already use above: a typo at a call site that writes `details.surface`
#: is a type error, not a string `str` would accept silently. `tap` is the step-up tap's page,
#: throttled unconditionally by `consent.md`'s D-C6 rather than by this contract; if §10.5's
#: `[LEAN]` is not taken the tap rides a channel of its own instead of these AS endpoints, but the
#: word is still used there — D-C6's release entry is `consent.md` §14.8 (e), the same event this
#: vocabulary pins, and the tap spec §14.5 binds to it by citing the decision rather than restating
#: it in an entry of its own — never unused, only ridden elsewhere. `revoke` is §11.9's page
#: (decided at §9.2), the fifth word ([0.3 · 11]). `rest` is the REST door's, the sixth: one surface
#: covering the sweep at its 401 and descriptor redemption (rest.md §2, the Chief on #165 item 3).
#: The caller's network identifier is NEVER the actor ([0.3 · 34]): a network identifier may key a
#: throttle bucket (§11.0, [0.3 · 24]) and never enters the chain. The event NAMES these entries
#: append under are `Event`'s `authz.*` members (§12, [0.3 · 33]), and `rest.tally` for the REST
#: door's per-window tally.
ThrottleSurface = Literal["login", "device", "authorize", "tap", "revoke", "rest"]
AS_THROTTLE_SURFACES: tuple[ThrottleSurface, ...] = get_args(ThrottleSurface)

#: §11.0 and rest.md §2 item 7 (#141): every surface counts over one fixed window, and a bucket that
#: engages holds until its window closes. Decided by the Chief on #141, 2026-10-09.
AS_THROTTLE_WINDOW_SECONDS: int = 300


class ThrottleRate(NamedTuple):
    """§11.0's two buckets, both enforced: counted attempts admitted per window."""

    container_global: int
    per_source: int  # keyed on the transport source address, never on a caller-supplied value


#: §11.0's rate table, all six decided: `rest` by the Chief on #141, the five AS surfaces as a1p
#: proposed them, confirmed by the Chief on #184 (2026-10-09), tightest on `login` and `device`.
#: rest.md §2 item 7's per-token bucket is not here: its rate is open on #141. Read-only, so no
#: caller can loosen a bound at runtime.
AS_THROTTLE_RATES: Mapping[ThrottleSurface, ThrottleRate] = MappingProxyType(
    {
        "login": ThrottleRate(container_global=30, per_source=5),
        "device": ThrottleRate(container_global=30, per_source=5),
        "authorize": ThrottleRate(container_global=300, per_source=30),
        "tap": ThrottleRate(container_global=60, per_source=10),
        "revoke": ThrottleRate(container_global=120, per_source=20),
        "rest": ThrottleRate(container_global=300, per_source=30),
    }
)

#: §12's table, rows (a), (b), (d) and (f) — the closed `details.cause` vocabulary each pre-token
#: effect appends under, as `Literal` aliases read back with `get_args`, matching the pattern
#: `Capability`/`CAPABILITIES` and `Principal`/`PRINCIPALS` already use above: a typo at a call site
#: that writes `details.cause` is a type error, not a string `str` would accept silently. Row (d)'s
#: `token_presented` is this Part's own addition over `consent.md` §14.8 (d)'s six — named as the
#: addition it is at row (d) itself, not silently absorbed into the tuple. Row (f)'s two, not three:
#: `expiry` is not a cause here, because §11.5 clamps an over-long expiry rather than ever rejecting
#: it for that reason alone (row (f)'s own paragraph). These four are closed; the event *names*
#: these causes travel under are §12's ([0.3 · 33]): `authz.login`, `authz.redeem`, `authz.refuse`
#: and `authz.reject` in `Event`.
LoginCause = Literal["wrong", "unknown", "throttled"]
AS_LOGIN_CAUSES: tuple[LoginCause, ...] = get_args(LoginCause)

DeviceRedemptionCause = Literal["invalid", "expired", "used", "malformed", "throttled"]
AS_DEVICE_REDEMPTION_CAUSES: tuple[DeviceRedemptionCause, ...] = get_args(DeviceRedemptionCause)

AuthorizePretrustCause = Literal[
    "unknown_client",
    "redirect_mismatch",
    "malformed",
    "missing_pkce",
    "throttled",
    "replayed",
    "token_presented",
]
AS_AUTHORIZE_PRETRUST_CAUSES: tuple[AuthorizePretrustCause, ...] = get_args(AuthorizePretrustCause)

AuthorizePosttrustCause = Literal["vocabulary", "scope"]
AS_AUTHORIZE_POSTTRUST_CAUSES: tuple[AuthorizePosttrustCause, ...] = get_args(
    AuthorizePosttrustCause
)

#: §11.9 item 3 — the closed `details.cause` of `authz.revoke_refuse`, the owner-path revoke
#: refusal (#144, a1p). `unknown`: no token has that id; `unreachable`: one exists and the session
#: may not reach it; `throttled`: the attempt that engages the `revoke` throttle (§12.1 rule 3).
#: Both of the first two get the same response (§7.1); the cause is the owner's ledger's, never
#: the page's.
RevokeRefusalCause = Literal["unknown", "unreachable", "throttled"]
AS_REVOKE_REFUSAL_CAUSES: tuple[RevokeRefusalCause, ...] = get_args(RevokeRefusalCause)

#: §9.3 — `authz.grant`'s closed `details.decision` ([0.3 · 29]). One event with two outcomes, not
#: an `authz.grant`/`authz.deny` pair: the halves carry identical fields and differ only in outcome.
GrantDecision = Literal["granted", "denied"]
AS_GRANT_DECISIONS: tuple[GrantDecision, ...] = get_args(GrantDecision)

#: §5 — `client.register`'s closed `details.op` ([0.3 · 31]). `redirect_uris` beside it is the
#: allowlist AFTER the change, empty on `remove`.
ClientRegisterOp = Literal["add", "amend", "remove"]
AS_CLIENT_REGISTER_OPS: tuple[ClientRegisterOp, ...] = get_args(ClientRegisterOp)


# --- the storage boundary (spec/contracts/storage.md) ---------------------------------------
#
# F3 splits the skeleton's ONE wide `Backend` Protocol into `ItemStore` (pluggable, delegable) and
# `ContainerState` (never delegated); `BlobStore` was already separate. The METHODS below are
# verbatim from the running code; the PARTITION is decided, not running. `audit_append` sits in
# `ContainerState` so the chain's integrity never depends on whoever wrote the backend — this
# amends v0.4 §11. See storage.md §1.
#
# These Protocols stay HERE when Phase 5 moves the implementations to Vault (R5): the seam is the
# type, and the type sits above both modules, so Store/Trust/Ledger never import Vault for a name.

# `Node` and `Proposal` are defined above, with `container.md`. `storage.md` §3's signatures were
# final before their referents existed and carried provisional `dict[str, Any]` aliases; issue #28
# replaces the aliases, and no signature below changed.


class ItemStore(Protocol):
    """Pluggable and delegable: sqlite -> postgres+pgvector -> mem0/zep.

    A filter, never a decision. The backend returns CANDIDATES; the resolver applies precedence,
    trust and key-override above it (v0.4 §11). Every getter returns `None`/a shorter list for
    absent, tombstoned and out-of-coverage alike — a distinguishable "exists but forbidden" is
    enumeration by another name (storage.md §5).
    """

    def put(self, item: ContextItem) -> None: ...
    def get(self, item_id: str) -> ContextItem | None: ...
    def query(
        self,
        scopes: Iterable[str],
        *,
        kinds: Iterable[Kind] | None = None,
        key: str | None = None,
        statuses: Iterable[TrustStatus] | None = None,
        text: str | None = None,
        include_tombstoned: bool = False,
    ) -> list[ContextItem]: ...
    def tombstone(self, item_id: str) -> bool: ...
    #: ^ internal to this boundary. No surface may reflect it to an external caller.
    def items_naming(self, sha256: str) -> list[ContextItem]: ...
    #: ^ every item naming this address, tombstoned ones included, from an index (storage.md §2)
    def items_naming_any(self, sha256s: Iterable[str]) -> list[ContextItem]: ...
    #: ^ the same for several addresses in one read of that index
    def put_items(self, items: Iterable[ContextItem]) -> None: ...
    #: ^ what `put` writes for each item, in their order, in one statement


class ContainerState(Protocol):
    """The container's own state: nodes, tokens, proposals and the audit chain.

    sqlite by default, postgres at Phase 5, **never delegated to a third-party store** (F3).
    """

    # nodes
    def put_node(self, node: Node) -> None: ...
    def get_node(self, node_id: str) -> Node | None: ...
    def list_nodes(self, parent: str | None = None, type: str | None = None) -> list[Node]: ...
    def find_root(self, type: str) -> Node | None: ...
    def put_nodes(self, nodes: Iterable[Node]) -> None: ...
    #: ^ what `put_node` writes for each node, in their order, in one statement

    # tokens
    def put_token(self, token: Token) -> None: ...
    def get_token(self, token_id: str) -> Token | None: ...
    def list_tokens(self) -> list[Token]: ...

    # pending proposals (cross-audience moves, staged artifacts)
    def put_proposal(self, proposal: Proposal) -> None: ...
    def get_proposal(self, proposal_id: str) -> Proposal | None: ...
    def list_proposals(self, status: str | None = None) -> list[Proposal]: ...

    # audit chain — append-only; the LEDGER computes the chain, the store only appends
    def audit_append(self, entry: AuditEntry) -> AuditEntry: ...
    #: ^ the input carries no `seq`: the store assigns it, returns the stored entry (events.md §3),
    #:   and raises `ChainConflict` when an entry already follows its `prev_hash` (storage.md §3.6)
    def audit_append_all(self, entries: list[AuditEntry]) -> list[AuditEntry]: ...
    #: ^ a run of entries, each chained onto the one before it, appended in one call, all or
    #:   none: `ChainConflict` and nothing appended where any of them conflicts (storage.md §3)
    def audit_last(self) -> AuditEntry | None: ...
    def audit_at(self, seq: int) -> AuditEntry | None: ...
    #: ^ the entry the store gave that `seq`, read by its key, or None where it holds none
    #:   (storage.md §3)
    def audit_iter(self) -> Iterator[AuditEntry]: ...
    def audit_tail(self, n: int) -> list[AuditEntry]: ...
    def audit_newest_each(self, wanted: Iterable[Mapping[str, Any]]) -> list[AuditEntry | None]: ...
    #: ^ for each description, the newest entry that has the values it names, or None, read
    #:   without a walk of the whole chain where the store can (storage.md §3)


class BlobStore(Protocol):
    """Content-addressed bytes over `sha256/<hash>`, staged under `staging/<hash>`.

    Issues NOTHING. Trust mints a `BlobGrant`; Store/Vault renders it and decides nothing (F5) —
    signed-URL issuance passes Trust's capability check, because artifact download IS fetch. The
    mint (`blob.grant`) and the redemption (`blob.pull`) are two separate audit events.

    The staging prefix is invisible to resolution: `get`/`exists` address `sha256/<hash>` ONLY, and
    no flag or alternate method reads `staging/`. A staged blob is unaddressable until `promote`.
    The place for deleted bytes, `deleted/<hash>`, is a third location no reader addresses either.

    Moves to Vault whole at Phase 5 (R5) — no back-reference into nodes, resolver or items, and
    addressing is by `sha256` alone.
    """

    def put(self, data: bytes) -> str: ...
    def stage(self, data: bytes) -> str: ...
    def stage_as(self, name: str, data: bytes | bytearray) -> None: ...
    def settle(self, name: str, sha: str) -> None: ...
    #: ^ `stage_as` writes outside the lock under a transfer's own name, which `settle` moves.
    def promote(self, sha: str) -> bool: ...
    #: ^ True if staged bytes moved, False if nothing was staged there. Internal caller only
    #:   ([0.3 · 43]): the result never crosses an external boundary.
    def get(self, sha: str) -> bytes | None: ...
    def pieces(self, sha: str) -> AbstractContextManager[Any]: ...
    #: ^ what `get` reads, as a block: what the block hands its caller is a read that answers the
    #:   next 1 MiB or less and `b""` at the end, or None where there is nothing (both stores
    #:   type it so). It judges nothing: its caller hashes and counts (rest.md §6).
    def exists(self, sha: str) -> bool: ...
    #: ^ an existence oracle over guessable addresses: never reachable from an external path.
    def discard(self, sha: str) -> bool: ...
    #: ^ deletes STAGED bytes only, never promoted ones ([0.3 · 44]); True if there were any.
    #:   Internal: rest.md §4.4's discard of an orphan and a staged item's tombstone.
    def set_aside(self, sha: str) -> bool: ...
    #: ^ promoted bytes copied whole to `deleted/<hash>`; False where none. Internal: the move.
    def purge(self, sha: str) -> bool: ...
    #: ^ deletes `deleted/<hash>` only; True if there was a copy. Internal: the place's pass.


#: The two contracts F3 split out of the skeleton's union, and the third seam that was already
#: separate. Ordered as storage.md §1 lists them.
STORAGE_CONTRACTS: tuple[str, ...] = ("ItemStore", "ContainerState", "BlobStore")


# --- the door's throttle state (storage.md §3.1) --------------------------------------------
#
# The retired authorization server's `ASState` and `ASGateState` are gone (identity.md §9). Their
# throttle counters stay, because the REST door runs on them (rest.md §2 item 7): durable container
# state on the `ContainerState` substrate, never process memory (the Chief on #173, option (A)).


class ThrottleState(Protocol):
    """The door's throttle counters (rest.md §2 item 7). No rate and no window length here: those
    are `AS_THROTTLE_RATES` and `AS_THROTTLE_WINDOW_SECONDS`, read by the door; the three keys are
    opaque to the store."""

    def throttle_incr(self, surface: ThrottleSurface, bucket_key: str, window_key: str) -> int: ...
    #: ^ increments and returns the new count, atomically
    def throttle_count(self, surface: ThrottleSurface, bucket_key: str, window_key: str) -> int: ...
    def throttle_buckets(
        self, surface: ThrottleSurface, window_key: str
    ) -> list[tuple[str, int]]: ...
    #: ^ every bucket counted in one window, with its count: what a window's close reads
    def throttle_windows(self, surface: ThrottleSurface) -> list[str]: ...
    #: ^ every window with a counter on this surface
    def throttle_forget(self, surface: ThrottleSurface, window_key: str) -> None: ...
    #: ^ drops one window's counters: a closed window's, once its release and tally are appended


# --- who may call the container, and its settings (storage.md §3.2) -------------------------
#
# identity.md §4's two records and container.md §8's settings, durable container state on the
# `ContainerState` substrate and never delegated (F3), like the throttle above.


class UserGrant(TypedDict):
    """identity.md §4: what a provider user may do here. `sub` is the provider's user id."""

    sub: str
    name: str  # rest.md §4.3's display name; untrusted display data
    capabilities: list[Capability]
    scopes: list[str]
    created_at: str
    revoked: bool


#: identity.md §4: the two kinds of registration, told apart by `kind`.
RegistrationKind = Literal["agent", "terminal"]
REGISTRATION_KINDS: tuple[RegistrationKind, ...] = get_args(RegistrationKind)


class AgentRegistration(TypedDict):
    """identity.md §4: an agent's OAuth client, admitted here for the one user it serves. A
    record kept before terminals were registered carries no `kind`, and is an agent's
    (storage.md §3.2)."""

    client_id: str
    sub: str
    kind: NotRequired[Literal["agent"]]
    name: str
    capabilities: list[Capability]
    scopes: list[str]
    created_at: str
    revoked: bool


class TerminalRegistration(TypedDict):
    """identity.md §4: a terminal's own OAuth client, the person it serves at that terminal. It
    holds no capabilities or scopes: its token holds its person's grant as it stands."""

    client_id: str
    sub: str
    kind: Literal["terminal"]
    name: str  # the terminal's own claim; untrusted display data
    machine: NotRequired[str]  # the terminal's own claim, as the name is; absent when it gave none
    created_at: str
    revoked: bool


#: Either registration, as storage.md §3.2's three methods take and return it.
Registration = AgentRegistration | TerminalRegistration


class IdentityState(Protocol):
    """identity.md §4's grants and registrations. The getters return revoked records too: the
    caller judges liveness, and a revoked record is kept so its history reads back. The three
    registration methods keep both kinds under one key; a caller that wants one kind filters on
    `kind` (storage.md §3.2)."""

    def put_user_grant(self, grant: UserGrant) -> None: ...
    #: ^ insert or replace, keyed on `sub`
    def get_user_grant(self, sub: str) -> UserGrant | None: ...
    def list_user_grants(self) -> list[UserGrant]: ...
    def put_agent_registration(self, registration: Registration) -> None: ...
    #: ^ insert or replace, keyed on `(client_id, sub)`
    def get_agent_registration(self, client_id: str, sub: str) -> Registration | None: ...
    def list_agent_registrations(self, client_id: str | None = None) -> list[Registration]: ...


class ConfigState(Protocol):
    """container.md §8's object as set: wire key -> value. A key never set is absent, and the
    reader serves `CONTAINER_CONFIG_DEFAULTS` for it (absence by absence, never by truthiness)."""

    def get_config(self) -> dict[str, Any]: ...
    def put_config(self, key: str, value: Any) -> None: ...


class ConfirmChallenge(TypedDict):
    """rest.md §4.2: a challenge the confirm's first leg issued, bound to that one request."""

    id: str
    principal: str  # the `Token.id` the first leg answered (a grant's is `user:<sub>`, …)
    act: str  # `move`, `copy`, `approve`, `deny`, `promote`
    subject: str  # the item or proposal
    destination: str | None  # the scope a move or copy lands in
    delta: list[str]  # the audience members who would newly see it, sorted
    expires_at: str
    spent: NotRequired[bool]


class ConfirmCredential(TypedDict):
    """identity.md §5: a WebAuthn credential a person registered for the confirm. Public: the key
    verifies an assertion and proves nothing by itself. Never served (rest.md §4.3's shape omits
    the key and the credential id)."""

    id: str  # this container's id for it
    person: str  # the interactive principal's owner: `user:<sub>`, or the owner token's
    credential_id: str  # base64url, as the authenticator names it
    public_key: str  # base64url COSE key
    sign_count: int
    rp_id: str  # the relying party it was created for: the browser origin's host
    name: str  # display data the person chose
    created_at: str
    last_used: str | None
    removed: bool


class ConfirmState(Protocol):
    """rest.md §4.2's challenges and §4.3's credentials, on the `ContainerState` substrate
    (storage.md §3.3)."""

    def put_challenge(self, challenge: ConfirmChallenge) -> None: ...
    def spend_challenge(self, challenge_id: str) -> ConfirmChallenge | None: ...
    #: ^ marks it spent and returns it AS IT STOOD, atomically: of two concurrent spends of one
    #:   challenge, exactly one sees `spent` false. `None` for an id never issued.
    def forget_challenges(self, expired_before: str) -> None: ...
    #: ^ drops every challenge that expired before this time, spent or not
    def put_credential(self, credential: ConfirmCredential) -> None: ...
    #: ^ insert or replace, keyed on `id`
    def get_credential(self, credential_id: str) -> ConfirmCredential | None: ...
    def list_credentials(self, person: str | None = None) -> list[ConfirmCredential]: ...
    #: ^ every credential the person registered (everyone's, with no person), removed ones
    #:   included; the caller judges


class UploadRecord(TypedDict):
    """rest.md §4.4: one artifact upload, from its open to its item or its discard."""

    id: str
    principal: str  # the `Token.id` that opened it: its bytes and its item are that caller's alone
    actor: str
    scope: str
    name: str  # untrusted display data
    mime: str
    size: int
    sha256: str
    opened_at: str
    expires_at: str
    staged: bool  # its bytes are staged (the `PUT` spent)
    item: str | None  # the item written from it (the item step spent)
    promoted: bool  # its item's bytes were promoted at once: a person's (§4.4 item 3)
    discarded: bool
    client: NotRequired[bool]  # a `client` principal opened it; absent, read as false (§4.4 item 1)
    receiving: NotRequired[dict[str, Any]]  # a transfer's mark (§4.4 item 2): by, until, admitted
    replaced_at: NotRequired[str]  # when its opener's own save set its file's bytes aside (§4.4)
    opened_as: NotRequired[str]  # the name it was opened with, where its item took another (§4.4)


class UploadState(Protocol):
    """rest.md §4.4's uploads (storage.md §3.4)."""

    def put_upload(self, upload: UploadRecord) -> None: ...
    def get_upload(self, upload_id: str) -> UploadRecord | None: ...
    def list_uploads(self, principal: str | None = None, *, receiving: bool = False
                     ) -> list[UploadRecord]: ...
    #: ^ With `receiving`, only the records that hold a transfer's mark (§4.4 item 2), lapsed or
    #:   not, chosen by the substrate from the stored text.
    def spend_upload(self, upload_id: str, step: str) -> bool: ...
    #: ^ `step` is `bytes` or `item`: marks it, atomically, and is True only for the call that
    #:   found it unmarked, so of two concurrent spends of one step exactly one proceeds. The
    #:   caller writes the outcome (`staged`, `item`) with `put_upload` in the same transaction.
    def upload_of(self, item_id: str) -> UploadRecord | None: ...
    #: ^ the record whose `item` is this item, from an index, never a scan; `NotIndexed` where none


class GrantState(Protocol):
    """rest.md §6's spent grants (storage.md §3.5), keyed on the sha256 of a descriptor's `sig`,
    never the `sig`: with the other four fields it is the credential."""

    def spend_grant(self, sig_hash: str, expires_at: str) -> bool: ...
    #: ^ records it, atomically, and is True only for the call that found it unrecorded: of two
    #:   concurrent spends of one grant exactly one proceeds. It commits on its own: never called
    #:   inside a transaction that may roll back, since a later refusal still spends the grant.
    def forget_grants(self, expired_before: str) -> None: ...
    #: ^ drops the records of grants that expired before this time


#: storage.md §3.1–§3.5. Kept apart from `STORAGE_CONTRACTS`, which is the frozen 0.3 set.
DOOR_STATE_CONTRACTS: tuple[str, ...] = (
    "ThrottleState", "IdentityState", "ConfigState", "ConfirmState", "UploadState", "GrantState"
)


# --- one writer per container (storage.md §3.6, v0.7 §AF) -----------------------------------
#
# The skeleton's `Backend` already runs `atomic()` and raises `ChainConflict`; both are declared
# here so a second substrate builds against the type, not against `backends/`. Kept out of
# `STORAGE_CONTRACTS` and `DOOR_STATE_CONTRACTS`: F3's three stand, and so does §3's count.


class ChainConflict(Exception):
    """`audit_append` lost a race: another writer appended after the same head. The ledger
    re-reads the head and re-chains; the chain never forks."""


class StorageBusy(Exception):
    """The container's write lock was not taken within its bound, or the store ended a block in a
    way that left nothing written and the same act safe to send again: its connection ended
    before the COMMIT, or the COMMIT was refused as busy (storage.md §3.6). Every backend raises
    this, never its driver's own error; nothing was written, and the door answers `503`."""


class StorageAway(Exception):
    """A read outside any block found no connection to the database to run on (storage.md §3.6).
    Never `StorageBusy`: the backend cannot know whether its caller's act had written before the
    read. The door answers it `busy` only before a route runs (`rest.md` §3); anywhere else it is
    a failure like any other."""


class NotIndexed(Exception):
    """A lookup found no index to read (storage.md §3.8): it reads nothing, rather than scan."""


class DeletedRecord(TypedDict):
    """storage.md §3.8: one address in the place for deleted bytes. No field holds a secret."""

    sha256: str
    purge_after: str  # UTC, as the chain's `ts` is written: 30 days after the latest removal
    settled: bool  # the after-COMMIT block, or the pass, has re-checked the promoted copy
    purged: bool  # its deleted copy is deleted for good
    item: str  # the item whose removal moved it last
    delete: int  # the `seq` of the latest `blob.delete` of the address
    actor: str  # that removal's, as its `blob.delete` names them
    principal: str


class DeletedState(Protocol):
    """The place for deleted bytes' records (storage.md §3.8), never delegated (F3)."""

    def deleted_ready(self, role: str | None = None) -> bool: ...
    #: ^ whether the substrate holds every object the place needs, as the schema step defines them,
    #:   valid, and usable by `role` (the connection's own by default); False on any doubt
    def get_deleted(self, sha256: str) -> DeletedRecord | None: ...
    def put_deleted(self, record: DeletedRecord) -> None: ...
    #: ^ insert or replace on `sha256`: one record per address, and none is ever deleted
    def put_deleted_all(self, records: Iterable[DeletedRecord]) -> None: ...
    #: ^ `put_deleted` for each record, in their order, in one call
    def deleted_due(self, now: str) -> list[str]: ...
    #: ^ settled, not purged, `purge_after` at or before `now`, by time then address, from an index:
    #:   each record's document as stored, not parsed, so one that cannot be read fails alone
    def deleted_unsettled(self) -> list[str]: ...
    #: ^ every record not settled, from an index, each as its document is stored
    def copy_entry(self, item_id: str, *, made: bool = False) -> AuditEntry | None: ...
    #: ^ the earliest chain entry about the item, from an index, where it is its `item.copy`
    #:   (a copy's first entry), or with `made` the entry that made it (`item.add`, `item.copy`
    #:   or a place's `node.create`); None for any other
    def copy_entries(self, item_ids: Iterable[str], *, made: bool = False
                     ) -> dict[str, AuditEntry]: ...
    #: ^ what `copy_entry` answers for each item, in one read of that index; an item it answers
    #:   None for is not in the map
    def removed_files(self, after: str, limit: int) -> list[tuple[str, str]]: ...
    #: ^ the tombstoned artifacts whose id comes after `after`, byte-wise, in that order, at most
    #:   `limit`, by the items' key: each row's id and document as stored, not parsed, so one that
    #:   cannot be read fails alone (v0.7 §AW: the first run and the count)
    def tombstone_entries(self, item_ids: Iterable[str]) -> dict[str, AuditEntry]: ...
    #: ^ each item's newest `item.tombstone`, by the chain's index on subject and seq; an item
    #:   with none is not in the map


class Transactional(Protocol):
    """The container's one write lock, on the `ContainerState` substrate (storage.md §3.6).

    `atomic()` holds it from entry to exit, taken before the block's first read, so a check that
    reads, then writes, still holds at its write. A nested block joins the outer one, never a
    savepoint: the act commits once, when the outermost block exits, and an exception leaving that
    block rolls back every write to this substrate inside it; a `BlobStore` call is not one. A
    block is one caller's, on the connection that holds the lock. A write outside any block
    commits alone, under the same lock. A writer waits a bounded time for the lock, then raises.

    `close()` lets the substrate's connection go, on purpose: a block still open is rolled back,
    never committed, and a second call does nothing.
    """

    def atomic(self) -> AbstractContextManager[None]: ...
    def close(self) -> None: ...


__all__ = [
    "AS_AUTHORIZE_POSTTRUST_CAUSES",
    "AS_AUTHORIZE_PRETRUST_CAUSES",
    "AS_CLIENT_REGISTER_OPS",
    "AS_DEVICE_REDEMPTION_CAUSES",
    "AS_GRANT_DECISIONS",
    "AS_LOGIN_CAUSES",
    "AS_REVOKE_REFUSAL_CAUSES",
    "AS_THROTTLE_RATES",
    "AS_THROTTLE_SURFACES",
    "AS_THROTTLE_WINDOW_SECONDS",
    "BLOB_GRANT_LIFETIME_SECONDS",
    "CAPABILITIES",
    "CONTAINER_CONFIG_DEFAULTS",
    "CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY",
    "CONTAINER_TYPES",
    "CONTEXT_ITEM_FIELDS",
    "CONTRACT_VERSION",
    "DOOR_FEATURES",
    "DOOR_STATE_CONTRACTS",
    "EVENTS",
    "GENESIS_HASH",
    "HUMAN_ONLY_ACTS",
    "KINDS",
    "PRINCIPALS",
    "PRINCIPAL_NONE_EVENTS",
    "PROPOSAL_STATUSES",
    "PROPOSAL_WIRE_KEY_FROM",
    "REGISTRATION_KINDS",
    "RING_RANK",
    "ROLE_BUNDLES",
    "ROOT_TYPES",
    "SERVING_POLICY",
    "STORAGE_CONTRACTS",
    "STRUCTURE_FLOORS",
    "TOKEN_PRINCIPALS",
    "TRUST_STATUSES",
    "UPLOAD_ADDRESS_LIFETIME_SECONDS",
    "VERIFIED_ONLY_KINDS",
    "AgentRegistration",
    "ArtifactContent",
    "AudienceMember",
    "AuditEntry",
    "AuthorizePosttrustCause",
    "AuthorizePretrustCause",
    "BlobGrant",
    "BlobStore",
    "Capability",
    "ChainConflict",
    "ClientRegisterOp",
    "ConfigState",
    "ConfirmChallenge",
    "ConfirmCredential",
    "ConfirmState",
    "ContainerConfig",
    "ContainerState",
    "ContainerType",
    "ContextItem",
    "DeletedRecord",
    "DeletedState",
    "DeviceRedemptionCause",
    "DoorFeature",
    "Event",
    "GrantDecision",
    "GrantState",
    "IdentityState",
    "ItemStore",
    "Kind",
    "Lifecycle",
    "LoginCause",
    "Node",
    "NotIndexed",
    "PersonalRootMode",
    "Principal",
    "Proposal",
    "ProposalStatus",
    "Provenance",
    "Registration",
    "RegistrationKind",
    "ResolvedItem",
    "RevokeRefusalCause",
    "Role",
    "RootType",
    "ServingPolicy",
    "StorageAway",
    "StorageBusy",
    "StructureFloor",
    "TerminalRegistration",
    "TextContent",
    "ThrottleRate",
    "ThrottleState",
    "ThrottleSurface",
    "Token",
    "TokenPrincipal",
    "Transactional",
    "Trust",
    "TrustStatus",
    "UploadAddress",
    "UploadRecord",
    "UploadState",
    "UserGrant",
]
