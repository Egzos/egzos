# Contract · Storage

**Status: frozen at 0.3 (Chief, 2026-10-08).** Law: a change is a `contract-change` escalation to
a1p-planner, batched at a phase boundary (`spec/contracts/README.md`). The freeze is the Chief's merge of
the commit that set this line, dated by that merge; a1p-planner prepared the text and did not declare it.

**Derivation.** The walking skeleton (`chief/walking-skeleton`, `docs/build/WALKING-SKELETON.md` §7)
runs **one wide `Backend` Protocol** — `src/egzos/backends/base.py`, implemented by
`src/egzos/backends/sqlite.py`. Blobs are already a separate class, `src/egzos/store/blobs.py`.

**This document specifies a split the skeleton does not run.** Freeze decision **F3** (Chief,
2026-09-21) divides the union into two contracts along the method groups already present in
`base.py`; the third, `BlobStore`, is separate in the skeleton already. Every method set below is
verbatim from the running code — the *methods* are running, the *partition* is decided. The 0.3
review must read §1–§3 knowing it is reading a **decided split, not a running one**.

Every clause is marked **running** (observed in the skeleton), **decided, not running** (a Chief
freeze decision F1–F5 or 0.3 decision, or from contract v1.1 a v0.7 one, the skeleton does not yet
execute) or **a1p** (the operator's binding of a decision, a proposal the review reads as one, as in
`identity.md`). A `[0.3 · N]` marking
cites item `N` of the Chief's freeze record on #31 (2026-10-03). The open→0.3 marking the draft
carried is gone from `spec/contracts/` and `src/`: the record answered every one. The design specs
still carry the retired marker; design-gap #157 tracks their revision by A2 (`README.md`).

## 1 · Three contracts, not one (F3)

| contract | method groups | delegable to a third party? |
|---|---|---|
| `ItemStore` | items | **yes** — sqlite → postgres+pgvector → mem0/zep |
| `ContainerState` | nodes, tokens, proposals, **the audit chain** | **never** |
| `BlobStore` | content-addressed bytes, staging | no (own substrate) |

**decided, not running** — the skeleton's `Backend` Protocol is the union of the first two.
The split introduces no method, removes none, and renames none.

### Why `audit_append` sits in `ContainerState`

`audit_append / audit_last / audit_iter / audit_tail` belong to `ContainerState`, **not** to the
pluggable contract, because **the ledger's integrity must not depend on whoever wrote the backend**.
A delegated item store is a third party's code holding a third party's substrate; an append-only
hash chain that lives there is append-only at that third party's discretion. Append-only is enforced
by the store — triggers in the sqlite backend, no update or delete path at all — and verified
independently by walking the chain (`events.md` §4). Neither half of that survives delegation.

**This amends v0.4 §11 (DECIDED)**, which placed `audit_append` in the single pluggable backend
contract. The amendment is stated here rather than left to be discovered: the freeze review is
reading a change to a previously decided sentence, and should review it as one. The second-order
effect the Chief named: a mem0 or zep backend is no longer "partial by construction", because the
part it could not honestly implement is no longer in the contract it implements.

**`ContainerState` may run on the operator's own self-hosted postgres. [0.3 · 5]** Operating a
substrate is not delegating to one: a container's own postgres, run by the operator who runs the
container, is not a "third-party store" in F3's sense. **Delegation to a third-party store stays
forbidden** — mem0, zep, a hosted vector database, or any service whose operator is not the
container's. The line is who operates the substrate, not which engine it is. **decided, not
running** (postgres is Phase 5).

**A managed postgres that only the container's operator administers is the operator's own
substrate** under [0.3 · 5], so `ContainerState` may live on Supabase's postgres, in the container's
own project (§3.7). The database vendor joins the ledger's trust path, as v0.7 §T records for the
identity provider. **decided, not running** (v0.7 §AF). For a container egzos hosts, that operator
is egzos: egzos, the vendor and the host join its trust path, for reading as for writing. The chain
records acts, not the state they leave: tokens, grants, registrations and config are rows it does
not cover, so whoever can write the database can grant itself the container, and whoever can write
the object store can substitute bytes until `get` checks them (§4). The chain is hashed, not signed:
`audit verify` catches an edit, an insertion or a removal only while every later entry is left as
it was. An entry re-hashed with every entry after it verifies, as does a chain whose last entries
are gone, a restore to an earlier point included, or whose `seq` is renumbered (`events.md` §3). An
outside anchor, each place recording the cloud's head when it pulls, is what would catch those;
the Chief has asked that it come with sync (v0.7 §V, §AF). **a1p** (v0.7 §AF), the reach as stated here.

## 2 · `ItemStore` — pluggable, delegable

```
put(item)                            -> None
get(item_id)                         -> ContextItem | None
query(scopes, *, kinds=None, key=None, statuses=None, text=None,
      include_tombstoned=False)      -> list[ContextItem]
tombstone(item_id)                   -> bool
items_naming(sha256)                 -> list[ContextItem]   # every item naming it, tombstoned ones included
items_naming_any(sha256s)            -> list[ContextItem]   # the same for several addresses, in one read
put_items(items)                     -> None                # put for each item, in their order, at once
```

**running** (as `Backend.put / get / query / tombstone`). `items_naming` enters with the place for
deleted bytes (§4): every item whose `content.sha256` is that address, tombstoned ones included, by
id, from an index and never a scan; `NotIndexed` (§3.8) where the index is not there. Each document
found is read again, so one the index could not read is still found, and one that is not JSON at all
fails the lookup rather than be passed over. **a1p**; running on sqlite, and on Postgres once the
owner's schema step has run. `items_naming_any` is the same lookup for several addresses in one read of that index, each
item found once, so that `rest.md` §4.4's bound on an agent's kept bytes reads a fixed number of
times however many uploads it counts. **a1p**; running as `items_naming` is.

`put_items` writes what `put` writes for each item, in their order, so that every record, and the
order a later read finds them in, is what the same `put`s one by one leave: an id given twice is
written once, as its last, at the place of its last. A value `put` refuses is refused for the whole
call, before anything is written, and an empty list writes nothing. On Postgres it is one statement;
sqlite, with no network to cross, runs `put`'s statement for each in one call. It writes under the
lock (§3.6), joining a block it runs in. **a1p** (#482); running on both stores, used today by a
place's removal (`rest.md` §4.8), which writes its items' tombstones with it.

### The division of labour

**The backend returns candidates; the resolver applies precedence, trust and key-override above it**
(v0.4 §11). `query` is a filter, not a decision. It does not walk the chain, does not rank by ring,
does not apply the serving policy, and does not resolve `(kind, key)` collisions — the resolver does
all four, above the storage boundary (`container.md`). A backend that ranked results would be making
trust decisions inside a substrate a third party may have written. **running.**

| filter | meaning |
|---|---|
| `scopes` | node ids; an empty iterable returns an empty list, never all items |
| `kinds` | restrict to these `kind` values (`context-item.md` §2) |
| `key` | exact match on the override key |
| `statuses` | restrict to these trust statuses (`context-item.md` §5) |
| `text` | free-text match over the item body |
| `include_tombstoned` | default `False`; tombstoned items are excluded |

`text` is a **substring** match in the skeleton (`doc LIKE`), deliberately degraded — embeddings are
Phase 1 and Store's, not the backend's. **running.**

**`text` is lexical on every backend. [0.3 · 6]** A delegated mem0/zep store does semantic
retrieval natively, and pgvector does it in the same query, but `ItemStore.text` stays a lexical
match everywhere, so identical calls return identical result *sets* on every conforming backend and
the resolver above never has to correct for a backend's retrieval. **Semantic search is a separate
surface on the Store side**, above this boundary (Phase 1's embeddings), never a reinterpretation of
`text`. **running** (substring match).

**Result ordering is contractual. [0.3 · 1]** `query` returns candidates ordered by **most recent
activity, then ULID**, newest first, where an item's activity is its own latest write, so `%n`
positional refs are identical between two conforming containers. A backend that orders otherwise is
non-conforming. This key orders **results** only. Since the Chief's revision of item 1 it
disambiguates nothing: an ambiguous path is refused (`container.md` §2), so no ordering here can
steer which node a reference names. **decided, not running**: the skeleton orders
`created_at DESC`. **Items written in the same second fall by id, newest first, on every backend**
(`created_at DESC, id DESC`), so sqlite and postgres list alike, ties included. **decided**
(v0.7 §AF), **running** on both backends (#326; `tests/store/test_item_store.py`); ordering by an
item's latest write rather than its creation stays not running.

### `tombstone` and `get`

Deletion is a tombstone, not a removal — the audit chain must keep referring to something
(`context-item.md` §6). `tombstone` returns `True` when an item was found and marked, `False` when
it was not found. `get` on a tombstoned item returns `None`: to every read path a tombstoned item is
**a miss**, not a distinguishable state. **running.**

That boolean is **internal to the storage boundary and MUST NOT be reflected to a caller** — see §5.

**`put` stays an unconditional replace; a read-then-write is serialised by its caller, inside one
`atomic()` block.** `put` has no return and no expected-version argument, while `lifecycle.version`
increments on every mutation (`context-item.md` §6). A read-then-write that must not lose an update
runs inside one block, which holds the container's one write lock from before its first read
(§3.6), so two such writers run one after the other and the version counter records both. A
delegated `ItemStore` (§1) is outside that lock, and none conforms until its specification
serialises a read-then-write on one item as `atomic()` does and lets an act's item writes roll back
with the act's chain entry. **a1p** (v0.7 §AF), closing the question the freeze left open here.

## 3 · `ContainerState` — never delegated

```
put_node(node)                       -> None
get_node(node_id)                    -> Node | None
list_nodes(parent=None, type=None)   -> list[Node]
find_root(type)                      -> Node | None
put_nodes(nodes)                     -> None

put_token(token)                     -> None
get_token(token_id)                  -> Token | None
list_tokens()                        -> list[Token]

put_proposal(proposal)               -> None
get_proposal(proposal_id)            -> Proposal | None
list_proposals(status=None)          -> list[Proposal]

audit_append(entry)                  -> AuditEntry
audit_append_all(entries)            -> list[AuditEntry]
audit_last()                         -> AuditEntry | None
audit_at(seq)                        -> AuditEntry | None
audit_iter()                         -> Iterator[AuditEntry]
audit_tail(n)                        -> list[AuditEntry]
audit_newest_each(wanted)            -> list[AuditEntry | None]
```

**running** (all eighteen, as methods of the skeleton's `Backend`; `put_nodes`,
`audit_append_all`, `audit_at` and `audit_newest_each` are described below). sqlite by default,
postgres at Phase 5. **Never delegated to a third-party store.**

`audit_append` receives an entry **without** `seq`: the ledger computes `hash` over the entry minus
`hash` and minus `seq`, and the store assigns `seq` and returns the stored entry
(`events.md` §3). The store appends; it never computes the chain. **running.** A second entry
after the same `prev_hash` is refused with `ChainConflict` (§3.6), never the driver's own error, so
the ledger re-chains. **running.**

**Several at once** (#482). `put_nodes` writes what `put_node` writes for each node, as `put_items`
does for `put` (§2): the same records in the same order, an id given twice written once, as its
last, at the place of its last. `audit_append_all` appends a run of entries, each without `seq`,
as the ledger chains them (the first onto the head, each later one onto the one before it), in
their order, and answers each as `audit_append` would, with the `seq` the store gave it, one after another. It is
all or none: where any entry would be refused as `audit_append` refuses one (an entry already
follows its `prev_hash`), nothing of the run is appended, `ChainConflict` is raised, and a block it
runs in goes on. Each writes under the lock (§3.6), joining a block it runs in, and is never sent
twice. On Postgres each is one statement; sqlite, with no network to cross, runs the single
statement for each in one call. Inside a run (`Ledger.run`, opened only inside a block), the ledger
chains each entry in memory onto the one before it, the head read once, returns it at once with the
`seq` after the one before it, which no other writer can take while the block holds the lock, and
appends the whole run with `audit_append_all` as the run ends without an error; a `seq` other than
the one returned, or `ChainConflict`, raises, and the block rolls back. A run ended by an error
appends nothing. **a1p** (#482); running on both stores. Each is used today by a place's removal
(`rest.md` §4.8): `put_nodes` marks its places removed, and its entries are one run.

**One entry by its `seq`** (#337). `audit_at` answers the entry the store gave that `seq`, read
by its key and never by a walk, or None where the chain holds none there. Its `hash` is the one
the store keeps beside the entry, which every append writes from the entry's own. A home's
binding reads the chain's first entry and the one it last saw this way (§3.7), the value a later
connection is checked against, so no caller sends the store a statement of its own. **a1p**
(#337); running on both stores.

**The newest entry that has given values** (#522). `audit_newest_each` takes several descriptions
and answers each, in their order, with the entry of the highest `seq` that it describes, or None
where the chain holds none. A description names any of `event`, `actor` and `subject`, and keys of
`details` with their values; it describes an entry whose `event`, `actor` and `subject` equal
those it names and whose `details` hold each key it names with that value. For each description
that is the entry a walk of the whole chain (`audit_iter`) ends on, read from the chain's newest
end where the store can, so that what a list reads from the ledger for each of its rows
(`rest.md` §4.3's `last_seen` and `ended_at`) is not a walk of every entry into the process for
every list. The store tests rows on the text of the values as the chain's writer stores them
(`json.dumps`, on both stores, which writes a string of letters, digits, the space and `-._:@`
as itself between two quotes), and the test above is then made on each entry found, so a row
that only holds the same text is passed over. Every description of such values is first tried
on the chain's newest rows: a thousand rows for each, fewer as the descriptions are more,
sixteen thousand in all, and none where they are more than that. Those
that read does not answer are read on to the chain's end, each by itself, where they are four at
most, and by one walk for all of them where they are more; the walk also answers a description
with a value of any other kind, and one whose four reads of sixty-four entries each found only
other entries. So a call costs, at the most, the first read, four passes over the chain on the
store's side and one walk, however many descriptions it is given. The method keeps nothing between calls, adds no
index and needs no step of the owner's. An empty list reads nothing. On Postgres a read of
several descriptions is one statement; sqlite, with no network to cross, runs one for each. **a1p** (#522); running on both stores, used today by
`Identity.last_seen`, `terminal_last_seen` and `terminal_ended`.

Node and chain semantics — container types, ring ranks, the chain walk, the serving policy, the
gate and the container config object — are `container.md`'s, not this document's. This document
fixes only how those shapes are **persisted**.

**A rename of a place** (`rest.md` §4.5; v0.7 §AK) is a `put_node` of the same id with its new
name, as moving a node is a metadata update (`container.md` §2), and adds no method or field.
**a1p**; it runs: `PATCH /v1/scopes/{id}` serves it through `egzos.places.rename`.

**A removal of a place** (`rest.md` §4.8; v0.7 §AO) is a `put_node` of the same id with
`removed_at` set, and adds no method: `get_node`, `list_nodes` and `find_root` never return a
removed node. **a1p**, **running.**

## 3.1 · The door's throttle state — `ThrottleState`

**Status of this section: contract v1.1** (`identity.md` §9). It replaced the draft binding #173 added
for the authorization server, `ASState` and `ASGateState`, when that server was retired: its clients,
codes, device authorizations, refresh chains, decided requests and interactive sessions went with
its code. The rest of this document is frozen at 0.3 and this section changes none of it.

What stays is the throttle the REST door runs on (`rest.md` §2 item 7), declared as one Protocol
beside `ContainerState`, in `src/egzos/_types.py` like the other three:

```
# ThrottleState — counters (rest.md §2 item 7); keys are the door's, opaque to the store
throttle_incr(surface, bucket_key, window_key) -> int    # increments and returns the new count, atomically
throttle_count(surface, bucket_key, window_key) -> int   # reads without incrementing; 0 for an unseen key
throttle_buckets(surface, window_key) -> list           # every (bucket_key, count) of one window
throttle_windows(surface) -> list                       # every window with a counter
throttle_forget(surface, window_key) -> None            # drops a closed window's counters
```

No rate and no window length live here: `_types.py`'s `AS_THROTTLE_RATES` and
`AS_THROTTLE_WINDOW_SECONDS` carry them, and the door reads them. A network identifier may key a
bucket and never enters the chain. A closed window's counters are forgotten once its release and
tally are appended and an hour has passed, so the table holds at most a recent hour of windows.
The per-source and `window_key` digests are keyed by a per-container secret, `throttle.key` in the
container's home (0600); it is the throttle's alone and does not travel with an export or a sync:
a place makes its own. **a1p** (a1r on #288).

**The partition: `ContainerState`-class. decided** (the Chief on #173, option (A), 2026-10-09). The
counters are durable and never delegated: the backend that implements `ContainerState` implements
`ThrottleState`, on the same substrate, never in process memory. A throttle that holds still holds
after a restart, its window's release entry still appends, and a container served by more than one
process keeps one counter, not one per process. The sqlite implementation is in
`backends/sqlite.py` and is a3-store's (§6). The cost, accepted with the decision: a store write on
every throttled request, and the transport-address digests that key the per-source buckets
persisted on disk.

## 3.2 · Who may call, and the settings — `IdentityState` and `ConfigState`

**Status of this section: contract v1.1** (`identity.md` §4, `container.md` §8). Two Protocols beside
`ContainerState`, in `src/egzos/_types.py`, implemented by the backend that implements it, on the
same substrate and never delegated (F3), as §3.1's counters are. **a1p.**

```
# IdentityState — identity.md §4's records; the getters return revoked records too
put_user_grant(grant)                            -> None             # insert or replace, keyed on sub
get_user_grant(sub)                              -> UserGrant | None
list_user_grants()                               -> list[UserGrant]
put_agent_registration(registration)             -> None             # keyed on (client_id, sub)
get_agent_registration(client_id, sub)           -> AgentRegistration | None
list_agent_registrations(client_id=None)         -> list[AgentRegistration]

# ConfigState — container.md §8's object as set, wire key -> value
get_config()                                     -> dict             # a key never set is absent
put_config(key, value)                           -> None
```

- **A revoked record is kept, marked `revoked`.** The caller judges liveness on every request
  (`identity.md` §3 check 7), and the record's history reads back. No method deletes one.
- **No column holds a credential.** A grant names a provider user id (`sub`) and a registration an
  OAuth `client_id`; neither is a secret, and no token value or hash is stored here.
- **A terminal registration is kept as an agent registration is**: by the same three methods, under
  the same key, its record carrying `kind: terminal`, no capabilities or scopes, and the `machine`
  line of a terminal that gave one (`rest.md` §4.3). A record with
  no `kind` is an agent's. The three methods take and return either registration, and a caller that
  wants one kind filters on `kind`: none treats a terminal as an agent. **a1p** (v0.7 §AJ).
- **A config key never set is absent**, and the reader serves `CONTAINER_CONFIG_DEFAULTS` for it.
  Absence is tested by absence, never by truthiness (`container.md` §8): an empty string set is a
  value.
- **The writes are the caller's to audit.** `identity.grant`, `identity.revoke` and `config.set` are
  appended by the code that decides the act, in the same transaction as the write.

## 3.3 · The confirm's challenges — `ConfirmState`

**Status of this section: contract v1.1** (`rest.md` §4.2). One Protocol beside `ContainerState`, on
its substrate and never delegated (F3). **a1p.**

```
# ConfirmState — rest.md §4.2's challenges and §4.3's credentials
put_challenge(challenge)                         -> None
spend_challenge(challenge_id)                    -> ConfirmChallenge | None   # marks it spent; returns it as it stood
forget_challenges(expired_before)                -> None                      # drops challenges expired before then
put_credential(credential)                       -> None                      # insert or replace, keyed on id
get_credential(credential_id)                    -> ConfirmCredential | None
list_credentials(person=None)                    -> list[ConfirmCredential]   # removed ones included
```

- **A challenge is spent once, atomically.** Of two concurrent spends of one challenge, exactly one
  sees it unspent; the other sees `spent` and is refused (`rest.md` §4.2 item 3). A spend that
  concludes in a refusal spends it too (item 5). A challenge is kept a day past its expiry, so a
  late second leg still reads as `spent` or `stale`, and is then forgotten; one never issued and one
  forgotten are both `stale`.
- **No column holds a secret.** A challenge is a random value bound to the request that asked for
  it: the principal, the act, its subject and destination, and the audience delta; and, **a1p**
  (v0.7 §AK; running, but for an item's rename, not running until its code lands), on an act on an
  item, and on an approve for each item its proposal names, the item's `lifecycle.version`, `scope`
  and `trust.status` as the first leg read them, hashed into the destination; on a rename, its new
  name; and on a place's rename, the node's id and name as the first leg read them,
  hashed with the new name as given (`rest.md` §4.5). A confirm credential is a WebAuthn public key,
  which verifies an assertion and proves nothing alone; it is never served (`rest.md` §4.3's shape
  omits it). A removed credential is kept, marked `removed`.

## 3.4 · Uploads — `UploadState`

**Status of this section: contract v1.1** (`rest.md` §4.4). One Protocol beside `ContainerState`, on
its substrate and never delegated (F3). **a1p.**

```
# UploadState — rest.md §4.4's uploads
put_upload(upload)                               -> None                  # insert or replace, keyed on id
get_upload(upload_id)                            -> UploadRecord | None
list_uploads(principal=None, *, receiving=False) -> list[UploadRecord]    # discarded ones included; receiving: marked ones alone
spend_upload(upload_id, step)                    -> bool                  # step: bytes · item; True for the one call that marks it
upload_of(item_id)                               -> UploadRecord | None   # the upload whose item it is, from an index
```

- **`upload_of` reads an index, never a scan**, as `items_naming` does (§2): the upload whose `item`
  is that item, discarded or not, for the place for deleted bytes (§4). **a1p**; running on sqlite,
  and on Postgres once the owner's schema step has run.

- **Each step is spent once, atomically.** Of two concurrent spends of one step of one upload,
  exactly one is `True` (`rest.md` §4.4 item 3); the caller writes the outcome with `put_upload` in
  the same transaction, so a spend whose act fails rolls back with it.
- **The records that hold a transfer's mark are found by the substrate** (`rest.md` §4.4 item 2;
  **a1p**, running): `receiving=True` lists them alone, lapsed marks included, chosen by the
  database from the stored text, and an admission counts reads from those alone. An index holds
  only those records: sqlite makes it at every open; on Postgres a new schema holds it and the
  owner's schema step gives it to one made before, from outside (§3.7), refused where another
  relation holds its name; it is not the place for deleted bytes' (`deleted_ready` does not need
  it). Until the step has run, Postgres lists the same records by reading every record's text.
- **A discarded upload is kept, marked `discarded`**, and its history reads back. No method deletes
  one. No column holds a secret: an upload names its principal, scope, display name, type, size
  and digest.

## 3.5 · Spent grants — `GrantState`

**Status of this section: contract v1.1** (`rest.md` §6). One Protocol beside `ContainerState`, on
its substrate and never delegated (F3). **a1p.**

```
# GrantState — rest.md §6's spent grants, keyed on the sha256 of a descriptor's sig
spend_grant(sig_hash, expires_at)                -> bool    # True for the one call that records it
forget_grants(expired_before)                    -> None    # drops the records of grants expired before then
```

- **An upload's address is spent here too** (`rest.md` §4.4 item 2a; v0.7 §AL; **a1p**; running
  in Trust's spend, made outside any block, and at the door, whose check 4 on
  `PUT /v1/uploads/{id}` spends it): its record is the sha256 of its `sig` and its
  `expires_at`, under the same rules, and no address's `sig` is ever a grant's, so one record
  names one or the other.
- **Every record is kept at least 900 seconds past its `expires_at`**, a grant's as well as an
  address's: the records share one table and one `forget_grants`, so the longer of the two
  lifetimes (`rest.md` §6, §4.4 item 2a) is the floor for both, and no forget drops a record
  whose descriptor could still pass `rest.md` §6's check 3. **a1p**; running in Trust's forget.
- **A grant is spent once, atomically.** Of two concurrent spends of one grant, exactly one is
  `True` (`rest.md` §6 check 4). A spend commits on its own and is never rolled back: a redemption
  refused at a later check has still spent its grant.
- **No column holds a secret.** A record is the sha256 of a `sig`, never the `sig`, and the
  grant's `expires_at`; it is kept at least a lifetime past that (`rest.md` §6), and 900 seconds
  at least (above). The key that signs
  grants is not here: it is a file in the container's home that no export carries (`rest.md` §6).

## 3.6 · One writer per container — `Transactional`

**Status of this section: contract v1.1, a1p** (enacted with v0.7 §AF). One Protocol beside
`ContainerState`, in `src/egzos/_types.py`, implemented by the backend that implements it, on its
substrate and never delegated (F3). It is not one of §1's three contracts, so `STORAGE_CONTRACTS`
and §3's count stand. Its methods and `ChainConflict` are **running** (the skeleton's `Backend`);
what follows is **a1p**.

```
# Transactional — the container's one write lock
atomic()                                         -> context manager   # every write to this substrate inside lands together or not at all
close()                                          -> None              # the substrate's connection is let go, on purpose
```

- **One writer per container.** `atomic()` holds a write lock over the whole container from entry
  to exit, taken before the block's first read, so a read inside sees every earlier commit and a
  check that reads, then writes, still holds at its write. sqlite takes it with `BEGIN IMMEDIATE`;
  postgres with `pg_advisory_xact_lock` at READ COMMITTED, on a key derived from the database and
  schema it is taken on, never from anything a home holds, so every connection to one substrate
  takes one lock. A writer
  waits a bounded time for it, then raises; none waits forever. It raises `StorageBusy`, declared in
  `_types.py` beside `ChainConflict`, on every backend, never its driver's own error, so the door
  answers it alike (`rest.md` §3). **a1p** (#331). A backend whose connection to its database
  has ended opens another, within a bounded time and checked first (§3.7), so the next use works;
  after a failed attempt, none for a short pause. A block in which a statement before its COMMIT
  finds the connection ended, or whose new connection could not be opened, wrote nothing: its
  server rolled it back. It raises `StorageBusy`, or, where the block's own code raised a failure
  that is not the driver's, that failure as it is. One whose COMMIT finds the connection ended
  raises the backend's own failure, its outcome not known, and the door answers `internal`. A
  COMMIT the store refuses with the block certain to be rolled back and the same act safe to send
  again wrote nothing, and raises `StorageBusy` as a lock not taken does: on sqlite, the file
  still locked past the writer's bound; on postgres, a serialization failure or a deadlock
  reported with the connection still up. Any other refusal of a COMMIT is the backend's own
  failure. Whichever it is, a block that sqlite leaves open behind a COMMIT that failed, and the
  file's lock with it, is rolled back before the failure is raised. Should that rollback fail
  too, its failure never replaces the COMMIT's own: `StorageBusy` is raised only where the block
  is no longer open, else the COMMIT's failure as it is, and the next block lets the open one go
  at its start (**a1p**; running). A read
  outside any block whose connection ended is run once more on the new one; nothing that writes is
  ever sent twice. **a1p** (#420), running on postgres; sqlite has no connection to lose.
  A read outside any block left with no connection to run on (no new one could be opened, or
  the new one ended too) raises `StorageAway`, declared beside `StorageBusy`, and never
  `StorageBusy`: the backend cannot know whether its caller's act had written before the read, so
  the door alone answers it `busy`, and only before a route runs (`rest.md` §3); §3.8's check of
  the place answers False there, as for any error reading it. **a1p** (#508), running on
  postgres.
- **Nested calls join.** A block opened inside another is part of it, not a savepoint: the act
  commits once, when the outermost block exits, and an exception leaving the outermost block rolls
  back every write to this substrate in it.
- **A block is one caller's.** Nothing inside it awaits or yields to another request, and every
  statement in it runs on the connection that holds the lock.
- **A write outside any block commits alone**, under the same lock, held for that write only.
- **Each spend says whether its act can undo it.** `spend_grant` commits alone and is refused inside
  a block (§3.5); `spend_upload` rolls back with the act that spent it (§3.4). `spend_challenge`
  commits alone, with the proof's `step_up`, before the act's block opens, so a concluded proof
  stays spent and audited whatever its act then does (`rest.md` §4.2 items 4–5), and the act's block
  re-checks what the challenge bound. Not running for `spend_challenge`: the door concludes the
  proof inside the act's block (#321).
- **`ChainConflict`**, declared in `_types.py` beside this Protocol, is what `audit_append` raises
  when another writer appended after the same head: the ledger re-reads the head and re-chains, so
  the chain never forks. The store keeps one successor per entry whatever the lock, because an
  append outside a block reads the head before it holds the lock.
- **A close is the caller's own.** `close()` lets the substrate's connection go: a block still
  open is rolled back, never committed, and a second call does nothing. A connection closed this
  way is not one that ended, so the backend opens no other for a later use. A container closes
  its backend through it, after its binding has recorded the newest entry it saw (§3.7), and no
  caller reaches the connection itself. **a1p** (#337); running on both stores.

**A block's `BlobStore` calls run inside it, and its deletes after its COMMIT.** `put`, `stage`,
`settle` and `promote`'s copy run inside the block; a transfer's own copy is written before it, a piece at a time (or whole, by `stage_as`; `rest.md` §4.4 item 2a). The staged copy a `promote` leaves behind, and the bytes a
`discard` removes, are deleted only once the outermost block has committed, each in a short block
of its own that first re-checks that no live upload or staged item still holds the address, so a
stage of the same bytes committed in between keeps them. A blob write is not a
write to this substrate and no rollback undoes it, so a COMMIT that fails leaves every staged copy
in place: a retried `promote` copies again, returns `True` and its act appends `blob.put`, as §4
says of a crash between copy and delete, so every byte that reaches the promoted store behind a
verified item has a committed `blob.put`; and a `discard` whose block did not commit discarded
nothing. An approval whose `promote` returns `False` goes on only where the promoted address
already holds the bytes, which had their `blob.put` when they arrived; otherwise it is refused as
nothing staged and changes nothing, so no item is ever verified without its bytes. Bytes a failed
COMMIT leaves at a promoted address with nothing referring to them are never served (§4, `rest.md`
§6). Staged bytes no live record holds, which a crash between a COMMIT and its delete leaves, are
deleted by the next open, under the lock, after the same re-check. **a1p** (v0.7 §AF); running:
every `put`, `stage`, `settle` and `promote` the code makes runs inside its act's block, the owner's
local add of a file included, which reads the file before its block and writes it inside, so the
lock is held for a write of the file's size; in a container both stores hand a staged delete to
the backend's work after the COMMIT, which re-checks in a block of its own, and the sweep runs at
every open. The same sweep deletes a transfer's
own copy that no transfer can record any more (`rest.md` §4.4 item 2a), and on an S3-style store
ends, by the same rule, the unfinished upload a writer that never closed left of one: running on
both routes. A transfer holds the lock only to record its bytes and move them to their address: they
are read, hashed and written before it, a piece at a time, under the transfer's own name, so the
door holds a few pieces of a body at once, whatever its size, and an object store's writer a few
of its larger parts. **a1p**; running on both routes.

## 3.7 · What every substrate keeps, and how it is named

**Status of this section: contract v1.1, a1p** (enacted with v0.7 §AF). What the container's own
substrate keeps for §3–§3.6, and for §2 when it is not delegated, postgres (§1) as much as sqlite,
and how a container names its own.

- **One container per database.** A database holds no other container's state, and no column names
  a container: one chain grows from one GENESIS with one successor per entry (`events.md` §3), which
  a table two containers shared could not hold. **a1p.** A container egzos hosts has its own
  Supabase project, holding its database and its Storage (§4); sign-in stays in the identity project
  (`identity.md` §1). **decided, not running** (v0.7 §AF).
- **No process holds a credential that reaches another container's state.** A container's host
  holds only its own project's connection string and Storage keys. A vendor credential that reaches
  more than one project, such as a management access token, is used only in the operator's
  provisioning act; no container's host and no process that answers requests holds it, egzos.io's
  included (v0.7 §T). **a1p.**
- **On postgres, the role the container runs as owns no table**, and holds only what its methods
  need: on the audit chain, reading and appending. Append-only is enforced twice, by triggers that
  refuse an update, a delete or a truncate, and by those privileges, since a table's owner can set
  its triggers aside. The owning role applies the schema from outside the container, which never
  holds that role's credentials. No role but those two holds a privilege on the container's schema,
  the vendor's own API roles (`anon`, `authenticated`, `service_role`) included, and the vendor's
  data API never serves it; where row-level security is on, its only policies name the container's
  role. **a1p.**
- **A document reads back exactly as written.** Each one a method stores is kept as the JSON text
  the backend wrote, never in a type that rewrites it (postgres `jsonb` reorders keys, respells
  numbers and refuses `\u0000`), so a reader gets back the text that was written: an entry re-hashes
  to its stored `hash` (`events.md` §3), and an item keeps every field it was put with
  (`context-item.md` §1). **a1p.**
- **Lists come back in last-write order.** Each `list_*` method returns its records in the order
  they were last written, a replaced record last, except `list_uploads`, which keeps the order the
  uploads were opened, since `put_upload` rewrites a record in place. **a1p**, as sqlite runs it.
- **The substrate is named outside the container**, by environment variables of the process that
  opens it, never by a config key (`container.md` §8) or a row: a database's connection string and
  an object store's keys are secrets, the host's. egzos never prints, logs or writes them, to a
  file, an agent's launch configuration or the chain, and an error names the variable, never its
  value. **a1p.** The database is named by **`EGZOS_DATABASE_URL`**, a postgres connection string;
  unset, the container's state stays in its home's `egzos.db`, as before. The object store is named
  by six: `EGZOS_BLOBS_S3_ENDPOINT`, `EGZOS_BLOBS_S3_REGION`, `EGZOS_BLOBS_S3_BUCKET` and
  `EGZOS_BLOBS_S3_PREFIX` name it, and `EGZOS_BLOBS_S3_ACCESS_KEY_ID` and
  `EGZOS_BLOBS_S3_SECRET_ACCESS_KEY` are its keys, the host's secrets. All six are set or none: some
  but not all stops the container, naming the ones missing. An endpoint holding userinfo stops it
  too: the keys travel in their two variables only. An object store is named only beside a
  named database; named without one, the container stops. None set, blobs stay in the home's
  `blobs/`, as before; set, the blob root is the prefix (§4). **a1p** (v0.7 §AF).
- **A home stays bound to the database it was made on**, so that none opens another's database or
  falls back to a fresh local store, and a missing volume never makes fresh keys that lift a
  throttle (§3.1). A home whose state is its own `egzos.db` is bound by being one directory. A home
  makes its container on a named database in one `atomic()` block (§3.6) that finds the chain empty
  and appends its first entry, then records that entry's hash, which is no secret, in a file beside
  its keys, with its blob root: the home's `blobs/`, or the object store's endpoint, bucket and
  prefix, none of them secret. Two homes making a container on one database take that one lock,
  since its key is the database's, and a chain keeps one successor per entry (§3), so only one first
  entry is ever appended. A crash between the block's commit and the file leaves a chain with no
  binding, which stops as below: unavailable, never unsafe. Every open compares the two before the
  door serves, and stops the container, naming the variable and never its value, when:
  - they differ, the database's chain being empty included: the home belongs to another database;
  - the home holds a binding and the variable is unset: it never falls back to its own `egzos.db`;
  - the named database cannot be reached: it never falls back to a local store;
  - the database holds a chain and the home holds no binding, a new or lost volume: its keys would
    be fresh. So does a home making its container whose block finds a chain already there, as when
    two homes are pointed at one empty database: one makes it, the other stops;
  - the home's own `egzos.db` holds a chain and the variable is set: that chain, its tokens and its
    counters would be left behind;
  - the blob root named differs from the one recorded: blobs never move to another store, or back
    to the home, without the operator's rebind. A binding that records no blob root, written
    before this clause, records the home's `blobs/`, the only root there was;
  - the database no longer holds the newest entry the home has seen. The file also records that
    entry's `seq` and hash, rewritten at every open once these checks pass and at every clean close,
    so a database restored to an earlier point without its home stops: its counters and revocations
    would be older than the home's (§3.1; `identity.md` §4). A connection the backend opens later is
    checked as the open checks before anything is read through it, against the first entry's hash
    and the newest entry this process knows was committed (a standby is a failed attempt); one
    that fails, or finds a chain the process was never given to check, stops its use of the
    database for good, and a clean close records nothing. **a1p** (#420), running on postgres.

  A reader that is not the container (§4, the count before v0.7 §AW's first run) opens the named
  database through these same checks, the object store's among them, each stop in the same words,
  and is bound for its later connections as an open is; on a database that holds no chain, with
  no binding in its home, it reads an empty one, as an open would make one there. It adds its own
  startup option after the ones the variable names or, where it names none, the environment's
  (`PGOPTIONS`; a service file's are not read); the home's binding is read and never rewritten
  by it; and it is handed the backend alone, never the connection string. **a1p** (v0.7 §AW);
  running on postgres: the count (§4) is its caller.

  The operator restores the home, or rebinds it on the host, an act whose shape enters with its
  code (`TODO(a1p)`, #283, with the hosted home's provisioning). What the binding cannot catch is
  stated as plainly: a rollback to a point after the newest entry the home recorded, and a rollback
  of the database and the home together, or by whoever can write both. Those are the outside
  anchor's (§1), which the Chief has asked to come with sync (v0.7 §V, §AF). **a1p** (v0.7 §AF).
- **U+0000 is kept only inside a document.** A document is JSON text, where U+0000 is always
  written escaped. Every other value a backend stores or matches by, an id, a key, a scope, a kind
  or a name, is refused with `ValueError` before any write when it holds U+0000, on every backend:
  postgres `text` cannot hold it, and sqlite refuses it too, so both answer alike. The door refuses
  it first, as a malformed request (`rest.md` §3). A sqlite store written before this clause may
  already hold such a value: every read that does not name it still returns it, and a read or write
  naming it is refused. **a1p** (#331).

## 3.8 · The place for deleted bytes — `DeletedState`

**Status of this section: contract v1.1, a1p** (v0.7 §AN). One Protocol beside `ContainerState`, on
its substrate and never delegated (F3), out of §1's three contracts and the door's, as §3.6 is.

```
# DeletedState — the place for deleted bytes' records (§4)
deleted_ready(role=None)                         -> bool                  # every object the place needs is there, as defined, and usable
get_deleted(sha256)                              -> DeletedRecord | None
put_deleted(record)                              -> None                  # insert or replace on sha256; none is ever deleted
put_deleted_all(records)                         -> None                  # put_deleted for each record, in their order, at once
deleted_due(now)                                 -> list[str]             # settled, not purged, purge_after <= now, by time then address, from an index: each record's document as stored
deleted_unsettled()                              -> list[str]             # not settled, from an index: each record's document as stored
copy_entry(item_id, made=False)                  -> AuditEntry | None     # the item's earliest entry, where it is its item.copy (made: item.add, item.copy or node.create)
copy_entries(item_ids, made=False)               -> dict[str, AuditEntry] # copy_entry for each item, in one read
removed_files(after, limit)                      -> list[tuple[str, str]] # tombstoned artifacts, id > after, by id, at most limit: each row's id and document as stored
tombstone_entries(item_ids)                      -> dict[str, AuditEntry] # each item's newest item.tombstone, by the chain's index on subject and seq
```

- **A container tells whether its substrate holds the place, exactly.** sqlite adds it at every
  open, and makes again there, in one transaction, an index of one of the place's names held with
  another definition (no other object is dropped and no record lost); on Postgres the owner's
  schema step adds it from outside (§3.7). `deleted_ready` is True only
  where each object is as the step defines it, compared by definition, never by name: the function
  the indexes read documents through, its body, attributes and settings; the records' table, its
  columns, key and no row security; each index, valid; one owner for them and the tables they index;
  and `role`, the connection's own unless named, holding at least what the methods need (whether
  another role holds more is the step's to refuse). Postgres reads them under a pinned
  `search_path`. Any difference, or an error reading them, is False, and one log line names the
  missing piece by kind, never a value, once for an open while the piece is the same. **a1p**;
  running.
- **Where it is False, the container runs as before the place**: `items_naming` and
  `items_naming_any` (§2), `upload_of`
  (§3.4), the record's four methods and `copy_entry` raise `NotIndexed` and read or write nothing.
  A backend keeps its latest check's answer, so objects added or removed later are read at its next
  check. **a1p**; running.
- **One record per address, and none is ever deleted.** A record holds the address, its
  `purge_after` (UTC, as the chain's `ts` is written), whether it is settled and purged, the item
  and the `seq` of the latest `blob.delete`, and that removal's actor and principal; no field holds
  a secret. `put_deleted` replaces an address's record in place; no method deletes one. A record
  reads back exactly as written (§3.7). One missing a field, or whose address is not a lowercase
  hex digest, whose time (or `deleted_due`'s `now`) is not written as the chain's `ts` is, or
  whose two marks are not true or false is refused, as is U+0000 in its address or time. The
  records due, settled and not purged with `purge_after` reached, and the records not settled are
  each read from an index of their own, never by reading every record, so a record not settled is
  never due (§4). The records due come by `purge_after`, then by address, the order of their index
  on those two columns, so records due in the same second come in one fixed order; the index
  serves that order, so a read need not sort them. Both lists hand each record's document as it
  is stored, not parsed: the pass (§4) parses each in the block that takes it, so one row whose
  document cannot be read fails alone and the rest of its list is taken (**a1p**; running on
  sqlite, and on Postgres once the owner's schema step has run). Once v0.7 §AW runs there is one
  more record, at the address `0` sixty-four times, which no bytes have: the first run's own record
  (§4), settled and purged, whose `item` is empty, whose `delete` is the chain's head when it was
  written (no `blob.delete` names it), and which carries `first_run` and `after` (**a1p**; **not
  running**). A Postgres schema stepped with an older
  definition of that index is not ready until the step's undo and the step run again (§3.7). The
  schema step gives the container's role `SELECT`,
  `INSERT` and `UPDATE` on the records' table before any method uses them, since the owner runs it
  once: §3.7's "only what its methods need" is read as what the code the owner then deploys needs.
  **a1p**; running on sqlite, and on Postgres once the owner's schema step has run.
- **A copy's first entry says who made it.** `copy_entry` reads the earliest chain entry whose
  `subject` is the item, from the chain's index on `subject` and `seq`, and answers it only where
  it is that item's `item.copy`, which Trust appends before anything else about a new copy. It asks
  for the exact subject alone, so an entry its index reads as `?` is not found. Any other entry, or
  none, is None, read as no agent's copy (§4). With `made` it answers the earliest entry where it
  is the one that made its subject, `item.add`, `item.copy` or a place's `node.create`: who made a
  place and whose an item is (`rest.md` §4.8). **a1p**; running on sqlite, and on
  Postgres once the owner's schema step has run. `copy_entries` answers what `copy_entry`
  answers for each of several items, in one read of the same index, each item's first entry found
  as `copy_entry` finds it; an item it would answer None for is not in the map. **a1p** (#482);
  running as `copy_entry` is, used today by a place's removal to read who made each place and
  whose each item is.
- **`removed_files` and `tombstone_entries` serve v0.7 §AW (§4).** `removed_files` reads the items'
  table by its key and its `kind` and `tombstoned` columns: the tombstoned artifacts whose id comes
  after `after`, byte-wise, in that order, at most `limit`, each row's id and document as stored,
  not parsed, as `deleted_due` hands its records, so one row whose document cannot be read fails
  alone and the page goes on past it by its id. `tombstone_entries` reads the chain by its index on
  `subject` and `seq`, as `copy_entries` reads it, each item's newest entry whose `subject` is that
  exact item and whose event is `item.tombstone`; an item with none is not in the map. Both raise
  `NotIndexed` where `deleted_ready` is False, and no schema step adds anything for them (v0.7 §AW).
  **a1p**; **not running**: only the count (§4) reads them yet, on Postgres; the first run does
  not.
- **`put_deleted_all` writes what `put_deleted` writes for each record**, in their order, as
  `put_items` does for `put` (§2): an address given twice is written once, as its last, and a
  record `put_deleted` refuses is refused for the whole call, before anything is written. On
  Postgres it is one statement; sqlite runs `put_deleted`'s statement for each in one call. It
  writes under the lock (§3.6), joining a block it runs in. **a1p** (#482); running on sqlite, and
  on Postgres once the owner's schema step has run, used by a place's removal to record its
  agents' kept files.
- **Every index of the place orders its text byte-wise**, as every column the container orders,
  ranges or matches does: sqlite's own order, and on Postgres `COLLATE "C"` on each text key the
  step defines (the records' columns and the items' documents are byte-wise already), so that no
  index depends on a collation library. `upload_of` and `copy_entry` compare the same way; a
  comparison for equality answers the same in either order. A Postgres schema stepped with an
  older definition of one of them is not ready until the step's undo and the step run again
  (§3.7). **a1p**; running.

## 4 · `BlobStore` — content-addressed, staged

```
put(data)      -> sha256        # promoted store, dedup by construction
stage(data)    -> sha256        # staging prefix, invisible to resolution
stage_as(name, data) -> None    # staging/<name>, a transfer's own name no address takes
settle(name, sha)    -> None    # staging/<name> -> staging/<sha> whole, or dropped if staged there
promote(sha)   -> bool          # staging -> promoted: a person's or a kept agent's write, or approval
get(sha)       -> bytes | None
pieces(sha)    -> reader | None # what get reads, 1 MiB or less a call, b"" at the end; unjudged
exists(sha)    -> bool
discard(sha)   -> bool          # deletes staged bytes only; True if there were any
set_aside(sha) -> bool          # sha256/<h> copied whole to deleted/<h>; False where none there
purge(sha)     -> bool          # deletes deleted/<h> only; True if there was a copy
```

Two prefixes under the blob root: `sha256/<hash>` for promoted bytes and `staging/<hash>` for staged
bytes. `put` is idempotent — an identical write of existing content is a no-op returning the same
address. **running.** A third, `deleted/<hash>`, holds deleted bytes (below; running for the
location, which both stores keep, and for the move on sqlite, and on Postgres once the owner's
schema step has run). Under `staging/` a transfer's copy sits under a name of its own, a ULID,
which no address takes, written there a piece at a time (or whole, by `stage_as`) and at no
address until `settle` moves it to its address whole, by a rename
where the store has one, or drops it where bytes are staged there already; bytes of another size
there are no copy of these, and the move replaces them. **a1p** (v0.7 §AL); running on `rest.md`
§4.4 item 2.

**The blob root is a directory or an object-store prefix**: the home's `blobs/` locally, and for a
container egzos hosts a prefix in its own project's Storage, named by §3.7's variables, its own
substrate under §1's reading of [0.3 · 5]. **decided, not running** (v0.7 §AF) for the hosted
store; **a1p** for the root.

**`promote` decides by the staged bytes alone**, never by whether promoted ones exist. Where the
store has no rename, as an S3-style store has none, it copies, then deletes the staged copy (the
skeleton's directory store copies too): a crash between the two leaves only a staged copy beside the
promoted bytes, which a retried `promote` (it copies again, deletes, and returns `True`) or a
`discard` removes. The copy lands whole or not at all: one object write, or in a directory a write
to a temporary name renamed into place. **a1p** (v0.7 §AF); running: the directory store writes
`put`, `stage` and `promote`'s copy to a name of the write's own in `staging/`, of a transfer's
own name's form, flushes it to disk, renames it into place and flushes the directory, so a crash
of the process, or a power loss on a disk that keeps a flush, leaves the address as it was or
whole, and at most that copy, which the sweep at the first open an upload's hour or more after it
deletes; an object store on a directory copies to such a name and renames it, whole against a
crash of the process; an S3-style store's copy is one object write.

**The content address is checked where the bytes are read.** `get` returns `None` for bytes that
do not hash to their address, so a store can lose bytes but never pass other bytes off as a
whole file: both stores re-hash there, and `blob_pull` and an item's inline text read through
it. `GET /v1/blobs` reads a piece at a time and hashes as it reads (`rest.md` §6, v0.7 §AU): a
file of one piece or less before a byte of it is sent, a longer one as it is sent, its last piece
held back until the whole has hashed, so that such a file ends short and never arrives whole. `promote` moves what is staged to its address without re-hashing it, so promoted
bytes are checked where they are read and not before: on an S3-style store a re-hash there would
read every staged object, which its server-side copy does not. **a1p** (v0.7 §AF; #340; the
pieces, v0.7 §AU, #564); running.

**Dedup is unobservable. [0.3 · 41]** `put` and `stage` are internal to the storage boundary: no
external surface calls either or sees its result beyond the content address of the bytes the caller
itself supplied. **`blob.put` is emitted on every `put`**, a deduplicated one included, so neither
the response nor the ledger tells a caller whether the bytes were already stored. **`stage` does not
dedup against the promoted store**: staging bytes that are already promoted writes them to
`staging/` like any other, so staging never answers whether content exists. **running**: the skeleton's one
`put` path (`Store.add` with a file, `store/items.py`) appends `blob.put` after every `put`, whether or not
the bytes were already stored.

### Store/Vault never mints a URL on its own authority

**The blob store issues nothing.** It **renders** a `BlobGrant` minted by Trust
(`Trust.authorize_pull(token, item) -> BlobGrant | silence`, **F5**) into a URL, and it decides
nothing about whether the grant should exist. **Signed-URL issuance passes Trust's capability check
— artifact download IS fetch** (decisions log, DECIDED). A `BlobStore` method that consulted a token
would be Store deciding a Trust question inside a module that is about to move to Vault.

**Downloads stay at the container**, on an object store too: redemption reads the bytes from the
store and streams them (`rest.md` §6), and no storage vendor's signed URL reaches a client. **a1p**
(v0.7 §AF).

The mint and the redemption are **two separate audit events**: `blob.grant` when Trust mints the
descriptor, `blob.pull` when the bytes are actually served (`events.md`). One without the other is a
finding, not a shortcut. **running**: the REST door's reads mint, and `GET /v1/blobs` redeems
(`rest.md` §6).

The descriptor is `{sha256, item, token, expires_at, sig}`; `sig` is an **HMAC over the descriptor
with a container key** (`context-item.md` §3, [0.3 · 45]).

### The staging prefix is invisible to resolution

**A staged blob is not reachable by any read path until `promote`.** `get` and `exists` address
`sha256/<hash>` only; there is no argument, flag or alternate method that reads `staging/`. An
agent-proposed artifact awaiting approval is therefore not merely unserved but unaddressable —
staging is not a trust status applied to a reachable blob, it is a different location. `promote`
moves the bytes into the promoted store; only then does the content address resolve. **running.**
**Since v0.7 §AL an agent's artifact is kept at once** (`rest.md` §4.4 item 3): it is promoted with
its item, as a person's is, and the upload it was written from records that it was. That record,
and for a copy the one its chain of sources first reaches, is what Trust reads to tell a kept
artifact from a staged one (`rest.md` §6 item 2); an agent's artifact with no such record stays
staged until a person promotes it. Staging holds an upload's bytes until its item is written.
**decided**, that it is kept, by the Chief, who confirmed it on 2026-11-27 with its consequence
put to him: an agent's bytes resolve and are served from the moment they land, not held apart
until promoted (v0.7 §AL (4)); **a1p**, the rest; running on sqlite, and on Postgres once the
owner's schema step has run.

**`promote` returns its result to its internal caller only. [0.3 · 43]** It returns `True` when
staged bytes moved to the promoted store and `False` when nothing was staged at that address,
missing and already-promoted alike, so an approval that promoted nothing does not look like one
that promoted something. The approval path is the only caller, and the result never crosses an
external boundary (§5). **a1p**, the `bool`: the record fixes who sees the result, not its shape.
**running**: the approval path and `rest.md` §4.4's item step append `blob.put` only when it is
`True`.

**Deletion. [0.3 · 44]** v1.0 **never deletes promoted bytes** behind a tombstoned item: the audit
chain keeps referring to the address. **Staged bytes are never purged on a timer** (v0.7 §Z, amending
R11): past `blobs.staging_retention_days` (30 by default, `container.md` §8) they are surfaced to
their owner, who promotes the item or tombstones it, and only a tombstone — or the discard of an
orphaned upload — deletes staged bytes (`rest.md` §4.4), through `discard`, which never touches
`sha256/`. Staging is content-addressed, so two uploads of the same bytes share one staged copy:
the caller deletes it only when no other live upload or staged item holds that address. **The
open-time sweep (§3.6) is no purge**: it finishes the deletes committed acts already decided, a
`promote`'s staged copy or a `discard`'s bytes that a crash left between COMMIT and delete. It
lists `staging/` through the store's own internal listing, which is no `BlobStore` method and no
reader's (§5), and deletes, under the lock, only addresses that no live upload or staged item
holds. **a1p** (#341); running: both stores hand a staged delete to `defer`, which a container
runs after the COMMIT with its re-check, and every open runs the sweep, on every blob store
(`test_the_open_time_sweep_deletes_only_staged_bytes_nothing_holds`). An owner
purge act for promoted bytes is `[v1.1]`: the record defers it to the v1.1 boundary. The one
exception to [0.3 · 44] is an agent's kept file that no person promoted, whose bytes go to the
place for deleted bytes (below; v0.7 §AN). Since v0.7 §AW **a file a person saved and that person
removes is erased for good 30 days later**, by way of the place for deleted bytes (below):
**decided** (the Chief, 2026-12-02, asked about "your own deleted files": "Purge after 30 days."),
amending [0.3 · 44] for bytes in the promoted store; **not running** until its code lands, and
until then only an agent's kept file that no person promoted goes there. A file someone else saved
keeps [0.3 · 44] as before (**a1p**, v0.7 §AW; his words "erase others' files too" would erase it
30 days after anyone with the right removes it). Staged bytes keep §Z: nothing staged is purged on
a timer.

### The place for deleted bytes

**When a person removes an agent's kept file that no person promoted, its bytes are deleted by way
of a place for deleted bytes, and kept there 30 days.** **decided** (the Chief, 2026-11-27: "delete
and take to a deleted bucket for 30 days", v0.7 §AL (6), §AN), amending [0.3 · 44] for these bytes
alone. That they are then deleted for good, which bends v0.7 §Z's "nothing is deleted automatically
when a retention period ends" for these bytes alone, is the operator's reading of "for 30 days", his
to veto: §Z keeps everything still waiting on a decision, and these bytes a person has already
decided to remove. That the rule covers only these agent files, for now, is his ruling too (v0.7
§AN (2)); since v0.7 §AW it also covers **a file that person saved** (**decided**, the Chief,
2026-12-02: "Purge after 30 days."; **not running** until v0.7 §AW's code lands). Three readings of
that ruling are the operator's, his to veto (v0.7 §AW; **a1p**; not running): that a file the person
saved includes a file the person's own agent saved and the person approved (his words "keep approved
ones" would keep a file anyone approved); that a file someone else saved keeps its bytes ("erase
others' files too" would erase it as well); and that a file removed before the rule starts its 30
days when the rule first runs ("erase the old ones now" would count them from each old removal, so
those removed more than 30 days before go at the first run). Every other clause below is **a1p** but
where it says otherwise; none of it runs until its code lands (v0.7 §AN). Here *promoted* names only
a person's act (`provenance.approved_by`); bytes that sit at `sha256/<hash>` are *in the promoted
store*, whoever's act put them there (the store's `promote` keeps its name).

- **It is a location, not a status**, as staging is: `deleted/<hash>` under the blob root. `get` and
  `exists` never address it, and no route, tool, grant, address or command line verb reads, lists or
  serves it; the act that brings a removed file back (below) is the one exception to come, and a
  later change specifies it. **running** for the location, which both stores keep, and for `get`
  and `exists`, which address only `sha256/` on both (`test_deleted_blobs.py`).
- **Which bytes.** The bytes of an artifact item go there in the act that tombstones it (`rest.md`
  §4), or by the pass after it where a place's removal tombstones it (the move, below; **a1p**
  (#482)), where (a) it was kept from an upload an agent's `Token` opened, the upload's record
  saying so
  (§4 above), or it is a copy an agent made whose chain of sources first reaches such a record, as
  Trust reads it (`rest.md` §6 item 2), an agent's copy being one whose own `item.copy` entry has
  principal `client`, an actor `agent:<client_id>` and the person it acted for (`details.for`),
  which the door stamps for an agent's grant alone (§3.8; a copy's `provenance` is its source's and
  names no copier; **a1p**); (b) no person promoted it or any item on that chain
  (`provenance.approved_by` absent: a person's own write has none either, so (b) alone never
  qualifies a file); and (c) nothing else holds its address. A client container `Token`'s file,
  kept the same way (`rest.md` §4.4 item 3), and a copy a person made, approved or confirmed are not
  an agent's file here. **Holds**, for an address in `sha256/`: an item not tombstoned
  whose `content.sha256` names it, of whatever kind, writer or status, a quarantined item and a copy
  included; and a tombstoned item naming it that does not meet (a) and (b), so a person's removed
  file and a removed file a person promoted keep their bytes as [0.3 · 44] says. An upload holds
  nothing here: its bytes are in `staging/`, and `promote` decides by them alone. Nor do the audit
  chain's entries, spent grants or addresses. Bytes held when their file is removed stay in the
  promoted store, as other bytes there do, and a holder that lapses later sends them nowhere. A
  person's own files, files a person promoted, and staged bytes keep the rules above word for word.
  **a1p**; running on sqlite, and on Postgres once the owner's schema step has run: a removal asks
  it of the artifact it removes, at the door and with `egzoscore rm`, and sends nothing where any of
  it cannot be read.
- **Which bytes, once v0.7 §AW runs.** The bytes of an artifact item go there by the act that
  tombstones it (`rest.md` §4), a replace included (`rest.md` §4.4, v0.7 §AT (e)), and a place's
  removal: where its bytes are not staged, the file is covered, and nothing else holds its address.
  **Covered**: an agent's kept file that no person promoted, by (a) and (b) above; or a file whose
  making entry (`item.add` or `item.copy`, its earliest entry, `copy_entry` with `made`) names the
  remover: its actor where its principal is `interactive`, the container's own `self` included (a
  home container's terminal acts as `self`; unlike `rest.md` §4.8, where `self` makes no one a
  maker), or the person in its `details.for` where an agent made it. For an item removed earlier,
  the remover is the actor of its own newest `item.tombstone`. "keep approved ones" would leave out
  a file a person approved, and a copy whose chain of sources reaches one; "erase others' files too"
  would cover every removed file. A making entry that cannot be read covers nothing. **Holds**, for
  an address in `sha256/`: an item not tombstoned whose `content.sha256` names it, of whatever kind,
  writer or status, a quarantined item and a copy included; and a tombstoned item naming it that is
  not covered, so a file someone else saved keeps its bytes as [0.3 · 44] says (until "erase others'
  files too"). Until the first run (below) has finished on a container, a tombstoned item that is
  not such an agent's file holds too where the pass settles or purges a record, or where a failed
  save's copy would leave `sha256/`; a removal does not ask it (it is recorded, and the pass waits).
  Where bytes would leave `sha256/` with no copy in the place and no record of their own, as the
  copy a failed save of bytes that arrived whole wrote there does, a record of the address not
  purged and not yet copied or settled holds too. An upload holds nothing here, nor do the audit
  chain's entries, spent grants, addresses or open proposals (a proposal naming a removed item goes
  stale). Bytes held when their file is removed stay in the promoted store; when the last holder is
  removed, that removal sends them to the place where it is covered. When a record is purged, a
  removed item's own copy of the bytes (`content.inline`) goes too, from every removed item covered
  for the address, with no entry of its own: `blob.purge` records it. Names and the chain stay.
  Staged bytes keep the rules above word for word. **a1p** (v0.7 §AW); **not running**: until it
  runs, the bullet above runs as it says.
- **The move, crash-safe.** It runs no earlier than §3.6's rule that every write path's `put` and
  `promote` run inside its block. Inside the tombstone's atomic step (§3.6) the bytes are copied to
  `deleted/<hash>` by the store's own copy or link where it has one, its integrity the store's, or
  else by a read that re-hashes them, landing whole or not at all as `promote`'s copy does; the
  container's own state records the address and its `purge_after`; and `blob.delete` is appended
  (`events.md` §1). A copy that fails fails the removal, which rolls back and is answered as §3.6's
  `StorageBusy`. Where the copy in the promoted store is missing, nothing moves and no
  `blob.delete` is appended, and the tombstone proceeds. A place's removal (`rest.md` §4.8) makes
  no storage request for such a file: its step records the address and its `purge_after` as not
  yet copied and appends `blob.delete`, which then records that the address's bytes go by way of
  the place; once the step has committed the door's pass (below) is woken, and takes each record
  not copied in short blocks of its own: it checks the bytes in the promoted store whole as the
  move does, copies them to `deleted/<hash>` and marks the record copied, a copy already there
  being marked copied as it is, then deletes the promoted copy as the delete after COMMIT does. A
  copy that fails leaves the record not copied, the bytes where they were, for the next pass; a
  door that runs no pass leaves it to the pass at the next open. Bytes missing at that copy, or
  not hashing to their address, are copied nowhere and the record is closed, settled, saying they
  were missing, and appends nothing; the `blob.delete` stays. A record not copied is settled only
  by that copy or that closing, and one whose `purge_after` comes before its copy is copied
  nowhere and settled for the purge. **a1p** (#482); running on sqlite, and on Postgres once the
  owner's schema step has run. The copy in the promoted store is deleted
  after COMMIT, as §3.6 deletes a
  `promote`'s staged copy, in a short block that holds the lock from its re-check that nothing holds
  the address through the delete, so a write of the same bytes lands either before the re-check,
  which finds its item, or after the delete, when `put` writes them afresh. That block appends
  nothing, and marks the record settled, whether it deleted the copy or the re-check kept it. A
  crash before COMMIT leaves an unrecorded copy in `deleted/`, which is never read; a crash after it
  leaves a record not settled, which the pass below settles the same way, finding it only from the
  records, never by listing `sha256/`. No copy in the promoted store is deleted before its deleted
  copy is whole, but by the purge of a record whose bytes never reached the place (below)
  (**a1p** (#482)). **a1p**; running on sqlite, and on Postgres once the owner's schema step has
  run,
  for the copy, the record and `blob.delete` inside the step, a failed copy's `StorageBusy`, and a
  missing copy, read in the step a piece at a time, so bytes in the promoted store that do not
  hash to their address are missing however the store would copy them, and for the delete after
  COMMIT, which
  keeps the promoted copy where `deleted/<hash>` is not there, and for the pass at open, which
  settles a record not settled the same way. A delete
  after COMMIT that fails, its lock not taken in time, a lookup of what holds the address or the
  store's delete failing, is logged and leaves the record not settled, as a crash does, and never
  answers the removal, which has committed, nor stops the work queued after it (**a1p**; running
  on sqlite, and on Postgres once the owner's schema step has run); until the next pass settles
  such a record its bytes sit in both places. Once v0.7 §AW runs, every removal records as a
  place's removal does: inside the tombstone's atomic step (§3.6) no storage request is made, the
  container's own state records the address and its `purge_after` as not yet copied, and
  `blob.delete` is appended (`events.md` §1), whatever else names the address; once the step has
  committed the door's pass is woken and copies it as it copies a place's removal's records, and a
  removal at a terminal leaves it to the pass at the next open. A removal then never fails for a
  copy, and bytes missing in the promoted store get their record, which the pass closes saying
  they were missing (**a1p**, v0.7 §AW; **not running**: until it runs, an agent's kept file is
  copied in the step as this bullet says).
- **One record per address.** The same address removed again while its record is not purged copies
  nothing: only `purge_after` moves to 30 days from the latest removal, and the new `blob.delete`
  says so, and the record is no longer settled. Where the record is purged, the bytes are copied
  afresh and the purged mark cleared. The record decides, whatever the promoted store holds: the
  copy kept is the deleted one. **a1p**; running on sqlite, and on Postgres once the owner's
  schema step has run.
- **The time.** `purge_after` is 30 days after the removal, on the container host's UTC clock that
  stamps the chain's entries, read the same way when the record is written and when the pass
  compares it. The record is found by an index on that time, never by reading every record.
  **a1p**; running on sqlite, and on Postgres once the owner's schema step has run, for the
  record's time, 30 days after its removal's `item.tombstone` `ts`, and for the pass at open that
  compares it, from the records due, by the index on that time.
- **Files removed before the rule.** The pass on a container after v0.7 §AW's code lands records,
  once, every artifact removed earlier whose bytes the rule now covers and the old rule kept, as a
  place's removal records its files: no storage request, a record not copied, and `blob.delete`
  carrying the remover's `actor` and `principal` and the `seq` of the latest such removal's
  `item.tombstone`, with `details.first_run`. Its `purge_after` is 30 days after the first run
  began, or after that removal where it came later, so nothing is erased on the day the code lands
  (**a1p**, v0.7 §AW; his words "erase the old ones now" would count from each old removal
  instead). An address whose removed files are all agents' kept files keeps its record and its
  time as they are. A record already waiting for the address keeps its time where that is later,
  and is no longer settled. A removal whose `item.tombstone` cannot be read, or one whose file
  cannot be decided, keeps its bytes, and the run goes on. The run notes where it began and how far
  it got in a record of its own at an address no bytes have (`0` sixty-four times), settled and
  purged, so no list reads it; it is written once, a run cut off goes on from there with the same
  time, and a finished one never runs again. It reads the removed files by id, a page of 500 at a
  time, at most four pages a pass, each page decided in one block under the lock. It is never a
  read of every item at every open. **a1p**; **not running**.
- **After 30 days it is deleted for good.** A pass of its own, unlike the staging sweep above, run
  at open and at least once a day while the container runs, under the lock, settles any record not
  settled, then marks each record past its `purge_after` purged, appends `blob.purge`, and after
  COMMIT deletes `deleted/<hash>` in a short block that holds the lock from its re-check that the
  record is still purged through the delete, so a removal in between keeps its copy. Where the
  record says its bytes never reached the place, the purge's own block deletes them from the
  promoted store instead, last, where nothing holds the address, so a failure there leaves the
  record due (**a1p** (#482)). The bytes go no
  earlier than `purge_after`, and may go later by the time the container did not run. The pass
  takes each record in a short block of its own, read again there, never the lock across the whole
  list; a record that cannot be settled is never due, so it is never purged, and one that fails is
  left for the next pass, which goes on to the next record, each kind of failure logged once a
  run, never by address; a record whose document cannot be read is such a failure of its own
  kind: it is left exactly as it is, neither settled nor purged whatever its row's marks say, and
  every pass that lists it by those marks meets and counts it again until it is repaired
  (**a1p**); the lock not taken in time, in a record's block or in the delete after a
  purge's COMMIT, ends the run, logged once, since every record after it would wait as long; a
  list whose read fails ends the run too, logged once by its kind; each leaves its
  records to the next pass. **a1p**; running on sqlite, and on Postgres once
  the owner's schema step has run, for the pass at open: the settle, the purge with `blob.purge`,
  and the delete after its COMMIT; and for the pass at least once a day while the REST door
  (`/mcp` with it) or the lifeboat runs: each time 12 hours have gone by on the wall clock, a
  machine's sleep counted, and at once when a place's removal has committed records for it to
  copy, again after a pass that such a removal committed during (**a1p** (#482)), on the door's
  own event loop, a task apart from the door's other work, which it holds up for one record's
  blocks at most, resting after each as long as it took, up to a second (a record's blocks read and
  copy its whole file, so the longest hold is one read and copy of the largest upload,
  `blobs.upload_max_bytes`; **a1p** (#482)), never two passes at once in one container,
  one that fails logged by its kind and run again at the next turn, and cancelled between records
  when the door ends; where the place is not there it does nothing,
  and `deleted_ready`'s one line says so once for an open (§3.8); not running while only the
  stdio door runs. The pass also
  deletes, through the store's own internal listing (§5) and under the lock, a `deleted/<hash>` that
  no unpurged record names, after one more check: where something holds the address and `sha256/`
  lacks it, as a restore of the state without the store may leave, the copy is first copied back to
  `sha256/`, checked against its address. That is repair, never the return of a removed file,
  and it appends nothing: it is no one's act, and an entry for it would carry `principal: none`,
  which `events.md` §2 closes to six events; it puts back, at the address a live holder's own
  entries already name, bytes checked against that address, whose `blob.put` the chain holds
  from when they first arrived, so it serves nothing that was not already the holder's.
  That deletion takes bytes only from `deleted/`, never from `sha256/` or `staging/` (**a1p**
  (#482)). **a1p**; not running for
  the copies no unpurged record names, nor for their repair.
- **What the chain keeps.** Every entry naming the address stays, and `audit verify` passes
  unchanged: the chain hashes entries, never bytes (`events.md` §3, §4 invariant 4). Unless the same
  bytes were written again, the address then resolves nowhere, and `blob.purge` records why.
  **a1p**; running on sqlite, and on Postgres once the owner's schema step has run, but where the
  copy in `deleted/` was lost before its record was settled: the promoted copy is then kept, as the
  delete after COMMIT keeps it, and the address still resolves after `blob.purge`, which no pass
  repairs yet.
- **Bounds.** Bytes there count toward no agent's bound and no person's 16 (`rest.md` §4.4). Only a
  removal puts bytes there: by a person at the door, or with `egzoscore rm` and the owner `Token`;
  no `client` principal removes (`rest.md` §4). It holds what was removed of such files within 30
  days (once v0.7 §AW runs, of the files it covers; **a1p**, not running). **a1p**; running on
  sqlite, and on Postgres once the owner's schema step has run, for who
  puts bytes there, and for the 30 days at each open, which the pass at open ends, and while the
  REST door or the lifeboat runs without reopening, which its pass every 12 hours ends; not running
  for the 30 days while only the stdio door runs.
- **The count before the code lands.** `egzoscore deleted count` answers, reading only, how many
  removed files and how many of their bytes the first run would record, and the parts "keep
  approved ones", "erase the old ones now" and "erase others' files too" would change, from the
  database alone: it opens no container, writes nothing and appends nothing, so it can be run
  before a deploy on the container's own home or a copy of it. It opens sqlite's file in its
  read-only mode (sqlite itself makes the `-wal` and `-shm` files beside it, as any reader of the
  file does; the database's own bytes stay as they were) and Postgres in a session whose
  transactions are read-only, and decides each address as the first run does. A named database
  is read only where the container at that home would open it: the count opens it as §3.7's
  reader does, so every stop of the open is made, the object store's too, in its words, and the
  home's binding is read and never written. Read-only is asked for at the start and read back
  on the first connection, and a session that did not open read-only is read no further; a
  later connection is opened by the same string and checked for the binding. The count sends
  reads alone: the session is a second guard, never the only one. It is the
  operator's tool on the substrate and no read through a door: whoever can run it holds the home
  and could read the database itself, it serves no caller the container knows, and it answers
  counts alone, with no id, no name and no content; so it appends nothing, as a read of the
  database itself appends nothing. **a1p** (v0.7 §AW); **running**.
- **Bringing a file back.** A removed file may be brought back during its 30 days, from the app
  (**decided**, the Chief, 2026-11-27, v0.7 §AN (2)); how, and what comes back with the bytes, is a
  later change to this contract. Until it lands no route, tool or command reads or restores them.
  A file brought back never lands in a removed place (`rest.md` §4.8, "Where a write lands";
  **decided**, v0.7 §AP).

The `BlobStore` methods for the move and the purge enter with this code (`set_aside`, `purge`,
§4's block; **running** on both stores, `set_aside` called by the move and `purge` by the
pass), and so do the record's, on the `ContainerState` substrate and never delegated (F3), as
§3.4's are (§3.8; running for the record on sqlite, and on Postgres once the owner's schema step
has run, which the move calls), with a lookup of every item that names an address, tombstoned
ones included, answered from an index on every backend, never a scan; a delegated `ItemStore`
that cannot answer it does not conform (§2). **running** for the lookup (`items_naming`) on
sqlite, and on Postgres once the owner's schema step has run.

## 5 · Silence-not-errors at the storage boundary

**A miss and a not-permitted are indistinguishable to the caller.** The contract defines **no error
shape that separates them**, because a distinguishable "exists but forbidden" is enumeration by
another name — the API would be answering a question about content the caller cannot see.

Concretely, and binding on every implementation:

1. `get`, `get_node`, `get_token`, `get_proposal` and `BlobStore.get` return **`None`** for absent,
   tombstoned, and out-of-coverage alike. No exception, no status, no distinct null.
2. `query` and the `list_*` methods return a **shorter list**. An uncovered scope contributes
   nothing; it is never an error and never a marked-absent entry.
3. `tombstone`'s `False` and `exists`'s `bool` are **internal to this boundary**. No surface — CLI,
   MCP, REST or web — may reflect either to an external caller as a distinguishable outcome, because
   both are existence oracles over content the caller may not hold.
4. `exists` in particular MUST NOT be reachable from any externally-driven path. Content addresses
   are guessable for known content; a caller who can probe `exists` for an arbitrary `sha256` learns
   whether this container holds a specific known document without holding any capability over it.
5. The single exception is `audit verify`, which reports a chain break specifically and exits
   non-zero — the audience there is the owner inspecting their own container, not a caller probing
   it (`events.md` §4.1).

**running** for (1) and (2) — the skeleton returns `None` and short lists throughout, and defines no
error type at this boundary.

TODO(a1p): (3) and (4) are a1p's reading of the trust posture applied to two signatures the skeleton
exposes without naming their permitted callers. No source restricts who may call `exists`. If the
review disagrees, the alternative is to remove `exists` from the contract entirely and let `get`'s
`None` carry the answer — which costs a read of the bytes.

## 6 · The Store/Vault seam (R5)

`BlobStore` and the backends **move to Vault whole at Phase 5**, so the split is a rename, not a
refactor (R5). Vault takes the blob store, the backends (sqlite, postgres+pgvector) and the `.xmb`
core; Store keeps nodes, resolver, find/`%n`, embeddings and auto-title.

| today | owner | after Phase 5 | owner |
|---|---|---|---|
| `src/egzos/backends/{base,sqlite}.py` | a3-store | `src/egzos/vault/backends/**` | a3-vault |
| `src/egzos/store/blobs.py` | a3-store | `src/egzos/vault/blobs.py` | a3-vault |
| `src/egzos/store/{objects,_multipart}.py` | a3-store | `src/egzos/vault/{objects,_multipart}.py` | a3-vault |
| `src/egzos/store/{nodes,items,autotitle}.py` | a3-store | unchanged | a3-store |
| `src/egzos/resolver.py` | a3-store | unchanged | a3-store |

**The Protocol definitions themselves do not move.** `ItemStore`, `ContainerState` and `BlobStore`
are declared in `src/egzos/_types.py` (shared, a1p-planner's), and only their *implementations* live
under `backends/`, `blobs.py` and `objects.py`. Store, Trust and Ledger consume `ContainerState` —
nodes, tokens, proposals and the chain are all read through it — and none of them may acquire an
import of Vault's package to get a type. This is what makes Phase 5 a rename: the seam is already
the type, and the type already sits above both modules.

The binding requirement, enforceable in review on every Phase 1–4 PR:

- **No back-references.** `blobs.py`, `objects.py`, `_multipart.py` and `backends/**` import
  nothing from `store/nodes.py`, `store/items.py` or `resolver.py`. Today `blobs.py` and
  `backends/base.py` import only the standard library and the shared model, types and ids
  (`model.py`, `_types.py`, `_ids.py`); `objects.py` imports the ids, `blobs.py`, its own
  `_multipart.py`, which imports the standard library alone, and OpenDAL, only when it is used
  — that is the property to hold, not to restore.
- Blob addressing is by `sha256` alone. The blob store never resolves an item id, a scope or a node.
- A PR that gives either module knowledge of the node tree breaks R5 whether or not it passes tests.

**running** for the current import graph; **decided, not running** for the Phase 5 destinations.

## 7 · What this document does not fix

Item shape and the blob's metadata item → `context-item.md`. Container types, the chain, the serving
policy, the gate and the container config object (`blobs.inline_max_bytes`) → `container.md`.
Capabilities, principals, tokens and `Trust.authorize_pull` → `capabilities.md`. The chain's hash
rule, `canonical` and the event list → `events.md`.

The postgres+pgvector and mem0/zep backends themselves are Phase 5. This document fixes only the
contract they must satisfy.

§3.1's `ThrottleState`, §3.2's `IdentityState` and `ConfigState`, §3.3's `ConfirmState`, §3.4's
`UploadState` and §3.5's `GrantState` are contract v1.1, not part of the 0.3 freeze; their partition
is decided on #173 (option (A), on the `ContainerState` substrate). §3.6's `Transactional` and §3.7
are contract v1.1 too, enacted with v0.7 §AF, as are the paragraphs added with them to §1–§4;
`Transactional` sits on that substrate as well, outside `STORAGE_CONTRACTS`.

`Node` and `Proposal`, referenced by `ContainerState`'s signatures above, are defined by the
container contract (**#28**, landed) and typed in `src/egzos/_types.py`. The provisional aliases
this note once pointed at are gone; nothing here is outstanding.
