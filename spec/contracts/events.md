# Contract · event taxonomy and the audit chain

**Status: frozen at 0.3 (Chief, 2026-10-08).** Law: a change is a `contract-change` escalation to
a1p-planner, batched at a phase boundary (`spec/contracts/README.md`). The freeze is the Chief's merge of
the commit that set this line, dated by that merge; a1p-planner prepared the text and did not declare it.

**Derivation.** RUNNING shapes of the walking skeleton (`docs/build/WALKING-SKELETON.md` §8); code
`src/egzos/ledger.py` (`EVENTS`, `Ledger.append`, `Ledger.verify`), `src/egzos/model.py`
(`canonical`). Pinned by `tests/test_skeleton.py::test_audit_is_hash_chained_append_only_and_detects_rewrites`
and `::test_reads_are_audited`.

## 1 · The vocabulary

An appended event whose name is not in this list MUST be rejected. **Forty-four names are listed
below**: thirty-five **run**, and nine (`client.register`, `authz.login`, `authz.redeem`,
`authz.refuse`, `authz.reject`, `authz.render`, `authz.tally`, `authz.revoke_refuse` and
`authz.grant`) are **decided, not running** — by the 0.3 freeze for the container's authorization
server (`authorization-server.md` §5, §9.3, §11.9 and §12; [0.3 · 29, 31, 33, 36], #140, #144),
which contract v1.1 retires (below). `blob.grant` runs with the REST door's grants (`rest.md` §6,
F5); `config.set` runs since
`egzos config set` and `egzos link` (`container.md` §8; [0.3 · 40]); `identity.grant` and
`identity.revoke` run with the grants they record (`identity.md` §4); `rest.tally` and
`authz.release` run with the REST door's throttle (`rest.md` §2 item 7, the Chief on #165);
`gate.pass.confirmed` and `item.copy` run with the REST door's confirm and copy (`rest.md` §4.2,
v0.7 §V); `identity.credential` runs with the confirm's credentials (`rest.md` §4.3); and
`upload.put` and `upload.discard` run with the artifact upload (`rest.md` §4.4); and `blob.delete`
runs with the move to the place for deleted bytes, and `blob.purge` with its pass (`storage.md` §4);
`node.remove` runs with the removal of an empty place (`rest.md` §4.8, v0.7 §AO);
`blob.rotate` runs with the owner's rotation of the grant key (`rest.md` §6); `node.move`
runs with the move of a thread (`rest.md` §4.8, v0.7 §AS; **a1p**); and `node.rename` runs with
the rename of a place that `PATCH /v1/scopes/{id}` serves (`rest.md` §4.5, v0.7 §AK; **a1p**). The
typed vocabulary in this repository — `_types.py`'s `Event`, and the `EVENTS` tuple derived from it
— carries **all forty-four**, the nine included: `AuditEntry.event` is typed `Event`, and each
emitter needs its member on the day it lands. So a validator written against `EVENTS` accepts an append
under any of the nine today, and **nothing in this tree rejects one** — what is not running is the
*emitter*: no code path serves an AS page or registers a client, so no such entry is ever
produced. `ledger.py` imports this tuple rather than restating it. Counted here
because a count that disagrees with its own table, or with the constant beside it, is the kind of
drift a reader resolves by guessing.

| event | emitted when | status |
|---|---|---|
| `container.init` | a container is initialised | running |
| `node.create` | a container node is created (`auto: true` for pure-capture threads; `made_by` where an agent's grant made it or a capture opened it for one, **decided, not running**, v0.7 §AO) | running |
| `item.add` | an item is written — always at `status: unverified`; where its save replaced a file of its name, `replaces`, the removed item's id (`rest.md` §4.4, v0.7 §AT; **a1p**, running) | running |
| `blob.put` | blob bytes are stored | running |
| `context.fetch` | context is read — **reads are audited, not just writes**; a refusal's probe names what the call gave in `details.ref` only where it is text of at most 1024 characters with nothing the door escapes, else as `(name not kept)` (`rest.md` §4; **a1p**) | running |
| `blob.pull` | blob bytes are handed to a caller — artifact download IS fetch; for a file longer than one piece it is appended before the first byte is sent, and where the bytes then do not hash to their address a `context.fetch` with `check: 8` follows it (`rest.md` §6, v0.7 §AU; **a1p**) | running |
| `item.move` | an item's scope changes; where it replaced a file of its name, `replaces`, the removed item's id (`rest.md` §4.4, v0.7 §AV; **a1p**; running for a move that lands at once, `egzoscore mv --replace`; not running at the door) | running |
| `gate.pass.silent` | a move with **zero** audience delta, carrying `audience_delta: none`; a move's entry carries `details.reset`, the ids of moved items it reset from `verified` to `unverified`, empty where none (`rest.md` §4.1 item 7; **a1p**, #121) | running |
| `gate.propose` | a move with a nonzero audience delta is parked as a proposal | running |
| `approval.promote` | an item is promoted to verified (human-only) | running |
| `approval.execute` | a parked proposal is approved and executed (human-only), carrying `details.reset`, the ids of moved items it reset from `verified` to `unverified`, empty where none (`rest.md` §4.1 item 7; **a1p**, #121) | running |
| `approval.deny` | a proposal is denied — a human "no" | running |
| `approval.stale` | a proposal is refused because its manifest changed since it was filed (TOCTOU; freeze item 39) | running |
| `trust.quarantine` | an item is quarantined; carries every `affected` id | running |
| `step_up` | a presence check concludes, whatever its `outcome` (the MVP tap, ahead of Phase 2.2) | running |
| `token.mint` | a token is minted | running |
| `token.revoke` | a token is revoked | running |
| `item.tombstone` | an item is tombstoned: `kind`, its `status` as it stood, and `staged_deleted`, the `sha256` of staged bytes nothing else held whose deletion it decided, run after the COMMIT with a re-check or by the next open's sweep (`rest.md` §4, `storage.md` §3.6; **a1p**, #351); where a save replaced it, or a move, a copy, an approve or a rename (v0.7 §AV; **a1p**; running for `egzoscore mv --replace`, not running for the others), `replaced_by`, the new item's id (after a move or a rename, the moved or renamed item's), and the entry's principal may then be `client`, the one tombstone an agent's save appends (`rest.md` §4.4, v0.7 §AT; **a1p**, not running while §4.4 holds an agent's replace) | running |
| `blob.grant` | Trust mints a `BlobGrant` (**F5**; `rest.md` §6) | running |
| `authz.login` | a login attempt at `/login` is evaluated (AS §12 row (a)) | decided, not running |
| `authz.redeem` | a device-code redemption at `/device` is evaluated (row (b)) | decided, not running |
| `authz.refuse` | `/authorize` answers with the pre-trust uniform failure (AS §5.3; row (d)) | decided, not running |
| `authz.release` | a throttle releases, `refused: 0` included (row (e); running for the REST door's `rest` surface) | running |
| `authz.reject` | `/authorize` rejects a matched client's request post-trust (row (f)) | decided, not running |
| `authz.render` | a consent screen is rendered at `/authorize` (row (g)) | decided, not running |
| `authz.tally` | a window closes in which the throttle admitted a session-less 303 (row (h)) | decided, not running |
| `authz.revoke_refuse` | the owner path refuses a revoke by `Token.id` (AS §11.9) | decided, not running |
| `authz.grant` | the owner decides a consent request, `decision: granted` or `denied` (AS §9.3) | decided, not running |
| `client.register` | the owner registers, amends or removes a client, `op: add · amend · remove` (AS §5) | decided, not running |
| `config.set` | a container-config key is changed — an `admin` act (`container.md` §8) | running |
| `rest.tally` | a window closes in which the REST door's throttle admitted a 401 or a refused redemption that names no caller (`rest.md` §2) | running |
| `identity.grant` | a user grant, an agent registration or a terminal registration is written, `kind: user · agent · terminal` (`terminal` from v0.7 §AJ, not running until its code lands), or a narrowing of the last admin grant is refused (`identity.md` §4) | running |
| `identity.revoke` | a grant or registration is revoked, or the last admin grant's revoke is refused (`identity.md` §4) | running |
| `gate.pass.confirmed` | a widening move or copy is confirmed inline by a person: `audience_delta`, and the `step_up`'s `seq` (`rest.md` §4.2) | running |
| `item.copy` | a copy is made: `subject` the new item, `details.from` the source (`rest.md` §4.1, v0.7 §V); where it replaced a file of its name, `replaces`, the removed item's id, and where the new copy's title got a number or a person gave it a `name`, `auto_title` or `filename`, the name as written (`rest.md` §4.4, v0.7 §AV; **a1p**; `auto_title` running for a copy that lands at once, the rest not running) | running |
| `identity.credential` | a confirm credential is added or removed, or the attempt is refused: `op: add · remove`, `outcome`, `reason` (`rest.md` §4.3); never key material | running |
| `upload.put` | an upload's bytes arrive: `outcome: staged`, or `refused` with `reason: length · hash · already`, `too_many_uploads` where an agent's bytes, or bytes an address delivers after its upload's hour, meet its person's 16, and `stalled · too_many_transfers`, on `rest.md` §4.4 item 2's route and on item 2a's, and `receiving` on item 2's alone | running |
| `upload.discard` | an upload no item was written from is discarded, with its staged bytes unless another upload holds them: `bytes_deleted`, whether it decided their deletion, run after the COMMIT with a re-check or by the next open's sweep (`rest.md` §4.4, `storage.md` §3.6; **a1p**, #351) | running |
| `blob.delete` | an agent's kept file no person promoted is removed (once v0.7 §AW runs, also a file the remover saved, `storage.md` §4; **not running**), in the tombstone's atomic step, and its bytes are in the place for deleted bytes with their record, or, where a place's removal removed it, its address recorded there for the pass to copy after the step; that copy appends nothing, and bytes found missing then are said in the record alone (**a1p** (#482)); the later deletion of its copy in the promoted store appends nothing, and the address may still resolve where a later write holds it. `subject` the `sha256`, `scope` the item's; `details`: `item`, `tombstone` (the `item.tombstone`'s `seq`), `purge_after` (UTC, 30 days after the removal; a later removal of the same address moves it), and `first_run` (true where the first run recorded a removal made before v0.7 §AW, `storage.md` §4; **a1p**, not running) (`storage.md` §4, v0.7 §AN; running on sqlite, and on Postgres once the owner's schema step has run) | running |
| `node.remove` | a person removes an empty place at once (`rest.md` §4.8, v0.7 §AO): `subject` the node, `scope` its parent; `details`: `type`, `name`, `made_by` (null where no agent's grant made it). Where it held things or another's access named it, after the confirm's `context.fetch` (first leg) and `step_up`, as for the other confirmed acts, one entry per place, the places under it first: **running** where it held things, and **decided, not running** where another's access named it until its code lands | running |
| `node.move` | a person moves a thread into another project (`rest.md` §4.8, v0.7 §AS; **a1p**): `subject` the node, `scope` its new parent; `details`: `type`, `name`, `from`, the parent it left, and `to`, the parent it now has; a `name` is untrusted display data, as `node.create`'s is | running |
| `node.rename` | a person renames a project or a thread (`rest.md` §4.5, v0.7 §AK; **a1p**), in the second leg's atomic step after its `step_up`: `subject` the node, `scope` its parent; `details`: `type`, `from`, the name as it stood, and `name`, the new one; both are untrusted display data, as `node.create`'s name is. The store appends it; `PATCH /v1/scopes/{id}` serves the rename | running |
| `blob.purge` | bytes are deleted for good from the place for deleted bytes by its pass, their `purge_after` passed; their copy there is deleted after the COMMIT, and bytes that never reached it are deleted from the promoted store in its block where nothing holds the address (**a1p** (#482)). `subject` the `sha256`, `scope` null; `details`: `delete` (the `seq` of the latest `blob.delete` of the address, which finishes the earlier ones); `actor` and `principal` that removal's (§2) (`storage.md` §4, v0.7 §AN; running on sqlite, and on Postgres once the owner's schema step has run, at open and while the REST door or the lifeboat runs) | running |
| `blob.rotate` | the owner replaces the grant key from the command line (`rest.md` §6): every grant and upload address minted under the old key fails its check from then on; `subject` and `scope` null, no `details`, and no key material | running |

`blob.delete` names the remover as `item.tombstone` does. `blob.purge` is no person's act, and
`principal: none` is closed to six events (§2), so it carries the `actor` and `principal` of the
`blob.delete` it finishes, which is no act of theirs at its `ts` (§2). Neither entry holds bytes,
and the chain verifies the same once the bytes are gone (§3, §4 invariant 4): what it then says of
the address is that it was stored, by whom it was removed, and when it was deleted.

**Entering with their code** (`rest.md` §4.5, v0.7 §AK; **a1p**, not
running). These join the table above, its count and `_types.py`'s `Event` together, on the day
code appends them (`node.rename` joined it with the store's rename of a place); until then no code
does, and an append under one is rejected as any unlisted name is:

| name | appended when | `subject` · `scope` · `details` |
|---|---|---|
| `item.rename` | a person renames an item | the item · its scope · `kind`, `field` (`filename` · `title`), `from`, `name`, and `replaces` where it replaced a file (v0.7 §AV) |

A `from` and a `name` are untrusted display data, as `node.create`'s name is; every reader escapes
them.

**Entering with their code** (`rest.md` §4.8, v0.7 §AO; **decided, not running**). Each joins the table above, its count and `_types.py`'s `Event` together, on the day code appends it (`node.remove`
joined it with the removal of an empty place):

| name | appended when | `subject` · `scope` · `details` |
|---|---|---|
| `node.keep` | a person keeps a place an agent made | the node · its parent · `made_by`, the agent that made the place |

A `name` is untrusted display data, as `node.create`'s is; every reader escapes it.

**`gate.pass.silent` is silent to the user, never to the log.** A zero-delta move is not an
unaudited move; it is an audited move that does not interrupt anyone.

**The `authz.*` rows are specified where their surfaces are.** Each row's outcome, its closed
`details.cause` word and its `principal` are `authorization-server.md` §12's table and §12.2, and
§11.9 item 3 for `authz.revoke_refuse`; the cause vocabularies are pinned in `_types.py`
(`AS_LOGIN_CAUSES`, `AS_DEVICE_REDEMPTION_CAUSES`, `AS_AUTHORIZE_PRETRUST_CAUSES`,
`AS_AUTHORIZE_POSTTRUST_CAUSES`, `AS_REVOKE_REFUSAL_CAUSES`). **`refuse` is pre-trust, `reject` is
post-trust, and `revoke_refuse` is the owner's revoke page** — three refusals, each under its own
event, so an `audit` query never has to tell them apart by `details`.

**Retired with the authorization server** (`identity.md` §9, contract v1.1): `authz.login`,
`authz.redeem`, `authz.refuse`, `authz.reject`, `authz.render`, `authz.tally`, `authz.revoke_refuse`,
`authz.grant` and `client.register` have no surface left, and no code appends them. Their rows and
`_types.py`'s `Event` members stay, as the record of what was frozen. **`authz.release` is not
retired**: the REST door's throttle releases under it (`rest.md` §2 item 7). So are four of the six
throttle surfaces `authz.release` may name (`_types.py`'s `ThrottleSurface`): `login`, `device`,
`authorize` and `revoke` were the retired server's pages, and no code throttles or releases under
them; they stay in the closed vocabulary as the record. `tap` and `rest` are the living ones.
**a1p.**

**A consent decision is none of the three: it is `authz.grant`** (`authorization-server.md` §9.3,
[0.3 · 29]). One row, `details` `{client_id, decision, scopes, capabilities}`, with `decision`
closed to `granted` · `denied` (`_types.py`'s `AS_GRANT_DECISIONS`) and `scopes`/`capabilities`
recording what was *requested*, a denial included. It fires on an owner's decision inside an
authenticated session and on nothing else, so it carries `principal: interactive` and no `cause`.

**`rest.tally` is the REST door's row (h).** The Chief on #165 items 2 and 3 (2026-10-09): a
redemption whose descriptor does not verify, and the 401 sweep, are throttled and tallied on the
pattern of `authorization-server.md` §12 row (h), not left traceless. `details` are three closed
keys, `unauthorized`, `forged` and `window_key`; `principal` is `none` and `actor` is the surface
word `rest`. The shape and the rule are `rest.md` §2's. **a1p**, the name and the keys: its own
event rather than a widened `authz.tally`, because the door is not the AS and row (h)'s keys are
closed.

**`client.register` and `config.set` are owner acts on container state, not `authz.*` rows.**
`client.register`'s `details` are `{client_id, op, redirect_uris}`, `op` closed to `add` · `amend` ·
`remove` (`AS_CLIENT_REGISTER_OPS`), and `redirect_uris` is the allowlist **after** the change, empty
on `remove` (`authorization-server.md` §5, [0.3 · 31]). `config.set`'s `details` are `{key, value}`:
`key` is the dotted wire key (`container.md` §8, F6) and `value` the value after the change, so the
log states the setting as it then stood, the same rule `client.register` follows. **a1p**, the field
names: the record names the event and the capability and leaves the shape open. `subject` is the
node the key applies at for a node-scoped key (`org.policy.sovereign_chain`,
`node.policy.structure_floor`) and null for a container-wide one. A change that leaves the value
as it was still appends: the act happened. A config key MUST NOT hold a secret value
(`container.md` §8), so `config.set` details never write one to the chain and invariant 4 permits
the value in `details`. [0.3 · 40]

## 2 · The entry

```
{ seq, ts, event, actor, principal, subject, scope, details, prev_hash, hash }
```

- `seq` — monotonic, assigned by the store on append, **under the container's write lock
  (`storage.md` §3.6), as the head's `seq` plus one** (on an empty chain, the store's own first
  number), and never from a database sequence or counter that can hand out values out of commit
  order. `seq` order is the chain's order: the ledger chains onto the highest `seq`
  (`audit_last`), `audit verify` walks in `seq` order (§3), and a reader of the tail past a `seq`
  takes it for every entry appended since. A gap, as a renumbering may leave, stays allowed, and
  `seq` stays outside the hash (§3). **a1p** (v0.7 §AF); **running** on sqlite, whose
  `AUTOINCREMENT` counts inside the write transaction, on a table no entry is ever deleted from
  (§4 item 1).
- `actor` / `principal` — who acted, and as what: `interactive`, `client` or `none`
  (`capabilities.md` §3). Both are mandatory on every entry; `principal` is never null. **`none`
  is for an entry with no caller to name** — `authorization-server.md` §12.2: rows (a), (b), (d),
  (e) and (h), and `rest.md` §2's `rest.tally` (#165) — and on such an entry `actor` carries the
  **surface** the append is about, one of `_types.py`'s `AS_THROTTLE_SURFACES`, **never the
  caller's network identifier**: an IP in an append-only chain is a surveillance record the owner
  cannot prune. An append with `principal: none` under any event other than `authz.login`,
  `authz.redeem`, `authz.refuse`, `authz.release`, `authz.tally` and `rest.tally` **MUST be
  rejected**: a read, a pull or an act is never unattributed. `_types.py` pins the six as
  `PRINCIPAL_NONE_EVENTS`. **running**: the ledger
  refuses such an append (#150), though no AS in this tree emits a `none` entry yet. [0.3 · 34, 35]
  One exception to "who acted": `blob.purge` names the `actor` and `principal` of the `blob.delete`
  it finishes, whose removal it carries out, not an act of theirs at its own `ts`, and never a
  `for` or a `terminal`, since the pass runs in no request (§1; v0.7 §AN; **a1p**; running on
  sqlite, and on Postgres once the owner's schema step has run). So does a `blob.delete` with
  `details.first_run`: it names the `actor` and `principal` of the `item.tombstone` it records, an
  act of theirs before its own `ts` (v0.7 §AW; **a1p**; not running).
- `subject` — the id the event is about (item, node, token, proposal, or a blob's `sha256`).
- `scope` — the container the event happened in; nullable.
- `details` — event-specific, open. A reader MUST tolerate unknown keys here.
- **The converse binds too: an append under one of the six `PRINCIPAL_NONE_EVENTS` MUST carry
  `principal: none`**, and an append under one of them with `interactive` or `client` MUST be
  rejected. `authorization-server.md` §12.2 puts `none` on **every** row (a), (b), (d), (e) and
  (h), (d) included although five of its seven causes are reached only inside a session, so that
  the principal never tells a reader which cause a uniform page had or whether a throttled caller
  held a session. A `principal` that varied within one of these events would be that signal.
  `rest.tally` has no caller either, so it carries `none` like (h). So `none` and the six are one
  set seen from both sides: `none` appears under these events and nowhere else, and these events
  carry `none` and nothing else. **a1p**, reading §12.2's row binding as the converse of the rule
  above (a1r on #147). [0.3 · 34] **running**: the ledger refuses such an append (#160).

**running.**

## 3 · The chain

```
hash = sha256( prev_hash || canonical(entry minus `hash` and minus `seq`) )
```

- The genesis `prev_hash` is **64 ASCII zeros**.
- `||` is string concatenation of the previous hash's hex digest with the canonical body, encoded
  UTF-8.
- The body hashed is the entry **without** `hash` and **without** `seq` — `seq` is the store's, not
  the chain's, and the formula names both exclusions rather than leaving one to this bullet.

`storage.md` §3 and `_types.py`'s `BackendProtocol` say the same thing from the store's side:
`audit_append` receives an entry carrying no `seq`, and the store assigns one. **running.**

**`canonical` is part of the contract, not an implementation detail.** Two implementations that
serialise differently produce different hashes and the chain stops verifying across them. It is
JSON with:

- object keys **sorted**;
- **no whitespace** — `,` and `:` as separators;
- **non-ASCII preserved**, not `\u`-escaped.

**running.**

### Why `seq` stays out of the hashed body

**The Chief's decision on #102 F7** (the Chief's correction comment of 2026-10-03, https://github.com/Egzos/egzos/issues/102#issuecomment-5965659039, implemented by PR 104):
`seq` is store-assigned, so hashing it would break verification on a re-import that renumbers, and
the formula reads `canonical(entry minus hash and seq)`. Four places agree on excluding `seq` —
§3's bullet, §3's formula, `storage.md` §3 and `_types.py`'s `AuditEntry` — so a later change to
the other reading is a `contract-change` that moves those four together. The reasoning below is the
case for that decision.

Stated as a decision rather than left as the absence of one, because the drift report found the
formula and the prose disagreeing, and *including* `seq` was the first reading offered (#10 F7,
#102). **Order is already bound** — every entry commits to `prev_hash`, so the entries form a linked
list, and a reordering, an insertion or a deletion in the middle breaks verification at the first
entry whose `prev_hash` no longer matches the one before it. `seq` adds no ordering fact the chain
does not already carry. What it would add is a dependency on the store's numbering.

That dependency has a cost this product cannot pay. `storage.md` plans three backends
(sqlite → postgres → mem0/zep) and the container is meant to move between them. With `seq` hashed, a
container exported from sqlite — where `seq` is `INTEGER PRIMARY KEY AUTOINCREMENT` and the first
entry is `1` — and imported into a store that numbers from `0`, or that renumbers after a
compaction, has an audit chain that can never verify again, for a change that altered no fact about
what happened. With `seq` out, **an exported container verifies unchanged wherever it lands, and its
entries may be renumbered.** That is the rest of the contract's promise applied to the ledger: the
container is the user's, and it travels.

*Rejected:* hashing `seq`, to bind the displayed order to the chained order. The mutations it would
newly catch are exactly the ones that preserve relative order — a uniform offset, or a gap — and
those state nothing false about what happened in which order. A *shuffle* is already caught:
verification walks in `seq` order, and the linkage check fails at the first entry out of place.
*Cost of this choice:* `seq` is a field `audit verify` reports (§4.1) and the hash does not cover, so
a store may renumber its own ledger without the chain objecting. Accepted — the audience is the
owner inspecting their own container, and the order they are shown is the order the chain enforces.

## 4 · Invariants

1. **Append-only.** Enforced by the store (triggers), not only by the code that writes. Verified
   independently by walking the chain: `audit verify` reports the first break with its `seq` and
   the reason, and exits non-zero. A rewritten entry and a re-pointed `prev_hash` are distinct
   failures and are reported distinctly — **this is the one place a specific error is correct**,
   because the audience is the owner inspecting their own container, not a caller probing it.
   The triggers refuse an update, a delete and, on postgres, a truncate. On postgres the
   privileges enforce it as well: the role the container runs as holds only reading and appending
   on the chain (`storage.md` §3.7). Whoever owns the table or holds the database's admin
   credentials (on sqlite, whoever can write its file) can still rewrite the chain, and
   `audit verify` catches such a rewrite only as far as `storage.md` §1 states. **a1p** (v0.7 §AF).
2. **Audit coverage.** Every read, blob pull, grant mint, silent gate pass, step-up and approval is
   an event. A surface that produces an effect without a corresponding event is non-conforming.
   **Two exceptions, each closed and each decided at the 0.3 freeze; nothing else is excepted.**
   - **The owner's read inside their own session** ([0.3 · 36, 38]). A read the owner makes of their
     own container's state, inside a session `authorization-server.md` §10.1 has authenticated, to
     decide an act they are performing, gets no read event of its own. It has exactly three
     instances: (1) §11.1's client-registry read and (2) §11.3's existing-tokens read, both recorded
     by the consent render, `authz.render`; (3) §11.0 substep 1's match against §11.4's
     decided-request record, recorded by `authz.refuse` with cause `replayed` where it matches and
     otherwise by the entry the request goes on to. Each is bounded (one keyed entry, a count and a
     timestamp, one record). §11.4's request-keyed read is **not** an instance: every path through
     it appends. A fourth instance is a contract change, not a reading of this one.
   - **Refresh-token rotation** ([0.3 · 30]). Retiring the presented refresh token in a successful
     rotation gets no event of its own: the rotation writes `token.mint` for the token it issues,
     and nothing else. `token.mint` and `token.revoke` carry the refresh-family id in `details`, so a
     family is followable from first mint to last revocation, and a reused chain is revoked under
     `token.revoke` (`authorization-server.md` §9.2 clause 2, §9.3 effect 5).
3. **The ledger's substrate is never delegated.** `audit_append` belongs to `ContainerState`, not to
   the pluggable item store (**F3**) — the chain's integrity must not depend on whoever wrote a
   third-party backend. See `storage.md` (issue #27).
4. **No secrets in `details`.** Token ids are subjects; token *values*, grant signatures and blob
   bytes never enter the log.

## 5 · What this document does not fix

The gate's delta rule and the manifest binding → `container.md`. Capabilities and principals →
`capabilities.md`. Anomaly primitives and `audit anomalies` are Ledger's to build on this taxonomy
(Phase 1); they add no events.

Decided at the 0.3 freeze (item 39): a TOCTOU refusal is `approval.stale`, its own event, and
`approval.deny` is only a human "no" — anomaly detection tells them apart by name.
