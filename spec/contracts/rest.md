# Contract · the REST door

**Status: contract v1.1 — law from the Chief's merge of the commit that set this line** (2026-10-23,
decisions v0.7; tracking #283). Opened as a draft at the Phase 2 boundary (#42); from that merge a
builder implements against it. Where it and
another contract disagree, the disagreement is a finding against whichever is newer, raised before
either is built.

**Amended for contract v1.1 (2026-10-23).** The container's own authorization server is retired
(decisions v0.7 §S). This door accepts the container's own `Token` and access tokens signed by the
container's identity provider, as `identity.md` defines; §1, §2, §7 and §8 below say so. Clauses that
still cite `authorization-server.md` for a rule this door keeps (the TLS rule, the throttle's
mechanics) now own that rule here; the retired document is only its record.

**Derivation — read this before any clause below.** Like `authorization-server.md`, this document
has **no running shape**. The walking skeleton has no REST surface: its doors are the CLI, MCP over
stdio and the lifeboat. Every clause is derived from what is already decided, and from nothing else:

- **F5** and `context-item.md` §3: a `BlobGrant` above `blobs.inline_max_bytes`, minted by Trust,
  redeemed at this door. `storage.md` §4–§5: Store renders the grant into a URL and decides nothing;
  silence at the storage boundary. `events.md` §1, §2 and §4: `blob.grant` and `blob.pull`, the
  entry, audit coverage. Issue #42 (the door's row), #138 (running `blob.grant`).
- `capabilities.md` §3–§6: principals, tokens, liveness, and §6's one refusal, byte-identical to
  not-found on every surface (#155).
- `authorization-server.md`: the tokens it issues (§7, §9.3), its TLS clause (§2, [0.3 · 9]), its
  metadata (§6), its browser client (§2) and the session that is not a token (§10.1).
- The flagship's needs per #137, **v1.0 only**: #137 files its twelve asks as v1.1 inputs. Item 8
  (artifact transport) is already v1.0 by F5 and is §6 here. The other eleven are `[v1.1]` below.

The running doors (CLI, `egzos_fetch` / `egzos_remember` / `egzos_inbox` / `egzos_places` /
`egzos_limits` / `egzos_get`, the lifeboat) are cited
where an endpoint here mirrors one. That makes the endpoint a transport for an operation that
already runs, not a new operation.

Clauses carry one of five markings:

- **decided** — carried from a frozen clause, or from the Chief's recorded decision on an issue,
  which is cited either way. The wording may improve; the decision is the cited source's and may
  not change here.
- **a1p** — a1p's binding of a decided rule onto HTTP. A proposal; the review should read it as one.
- **`[open · #N]`** — a question someone else owns, open on issue `N`. **A builder may not implement
  against one.** The clause says what the door does meanwhile.
- **`[v1.1 · #137 n]`** — deferred to the contract v1.1 boundary at Phase 5 by #137's item `n`.
  Not in this door at v1.0, and a builder may not add it.
- `TODO(chief)` / `TODO(a1p)` — the sources are silent; each line names its issue.

## 1 · What the door is

**An HTTP resource server, in-process with the container, served from the container's own origin**,
under one path prefix, `/v1/`. **decided** (v0.7 §S; `identity.md` §1): there is no authorization
server on the container; tokens come from the container's identity provider, or are the container's
own.

- **Clients:** any program holding a container `Token` or a provider access token bound to this
  container (`identity.md` §3a), and browser clients holding such a token for the person: egzos.io, or
  any fork's UI. A bare provider session is never accepted. The lifeboat is not a
  client of this door; it is in-process on its own host (`spec/design/lifeboat.md`).
- **TLS.** Plain HTTP only when the listening socket is bound to loopback, decided from the socket and
  never from a forwarded header ([0.3 · 9], frozen for the retired AS and owned here now). A door that
  relaxed it would expose bearer tokens on the hop the rule protects. `serve --tls` enforces it
  (a3-doorman).
- **TLS at a host's edge. decided** (the Chief, 2026-10-30, v0.7 §AF, amending [0.3 · 9] for a
  container egzos hosts): such a container may serve plain HTTP on its host's private network to the
  host's own TLS-terminating proxy, which alone faces the internet. It opts in by an explicit host
  setting, never by default; everywhere else the loopback rule stands. As the loopback rule is, the
  setting is checked from the socket: the door binds no globally routable address, and refuses to
  start if any address it binds, or the unspecified address on a host holding a globally routable
  one, is. It also refuses to start without an explicit `identity.origin` (`identity.md` §2) whose
  scheme is `https`, the proxy's, never the plain origin it binds. **The private network holds no
  one but the container and the proxy**, as loopback held no one but the machine: the host gives each
  hosted container a network of its own (on Fly, a custom private network for its app, never the
  organization's shared one), so no other container or app can open the socket. Where that does not
  hold, the setting is not used. Even so, every request still bears its own credential (§2), and
  nothing is trusted for arriving on that network.
  No forwarded header decides a caller's identity, scheme or origin, and the throttle's per-source
  bucket sees the proxy's address, as behind a proxy on loopback (§2 item 7). **a1p**, the wording.

## 2 · Authentication

1. **One credential position: `Authorization: Bearer <token value>`.** A token value in a query
   string, a form body, a cookie or any other header is never read. **a1p**: a value in a URL lands
   in logs and referrers.
2. **Two credentials are accepted** (`identity.md` §1): a live container `Token` (`capabilities.md`
   §3, §5), or a provider access token that passes `identity.md` §3, which maps it to a principal and
   a grant (§4 there). **decided** (v0.7 §S, §T).
3. **No cookie is ever a credential here.** A browser client presents, as the bearer, the token the
   provider issued for this container's client (`identity.md` §3a, §6), never the user's session. A
   request carrying only a cookie is unauthenticated. **decided.**
4. **Liveness is checked on every request, at request time**: for a `Token`, revocation before the
   capability set (`capabilities.md` §5), then `expires_at`; for a provider token, every check of
   `identity.md` §3, the grant included. A token or grant revoked between two requests fails the
   second. **decided**; the running MCP door does the same for a `Token` (`_live`).
5. **The unauthenticated answer is one answer.** No header, a malformed value, an unknown value, a
   revoked token, an expired token, and every failure of `identity.md` §3 get status `401`, the body
   `{"error":"unauthorized"}`, and `WWW-Authenticate: Bearer` with no parameters, byte-identical
   across all of them, on every route that reads a bearer: §6's redemption and §4.4 item 2a's
   upload address read none (v0.7 §AL; **a1p**; running).
   **a1p**, applying
   `capabilities.md` §6 clause 1: an answer that varied would test a token value without holding one.
   RFC 9728's `resource_metadata` parameter belongs to the MCP surface at `/mcp` (`identity.md` §7)
   and is not sent on `/v1/`.
6. **An unauthenticated request appends no entry of its own.** It read nothing, and it has no caller
   to name. **a1p.** Item 7's throttle counts it, and the window's `rest.tally` records it.
7. **The door is throttled on its own `surface` word, `rest`. decided** (the Chief on #165 item 3,
   2026-10-09, https://github.com/Egzos/egzos/issues/165#issuecomment-6073462009). One word covers
   both sweeps the door is open to: token values at its `401` (item 5) and descriptors at its
   redemption route (§6). **a1p** for the rest of this item, reading `authorization-server.md`
   §11.0 and §12.1 onto this door. **Wherever this item says redemption, it means §6's redemption
   or the use of §4.4 item 2a's upload address**, whose descriptor's opener is the token that keys
   the third bucket, with the address's own checks for §6's; an address refused at its check 7,
   at its admission (§4.4 item 2) or on item 1's 16 at its last step counts in no bucket and
   appends what item 2 or 2a says (v0.7 §AL; **a1p**; running):
   - **What counts:** what a sweep looks like, and nothing else: every `401` answer, and every
     redemption whose descriptor fails §6's check 1 or 2. **decided** (the Chief on #141,
     2026-10-09). A redemption refused at check 3 or later is a refusal of a *verified* descriptor,
     a replay or a retry after a lost response and not a sweep, so it counts toward neither of
     those two buckets; it counts toward the descriptor's own token's bucket, below, and still
     appends its `context.fetch` under the verified caller (§6). A request the door serves, or
     answers with §3's refusal on a live token, does not count anywhere.
   - **A third bucket for verified-descriptor refusals, keyed on the descriptor's token. decided**
     (the Chief on #184, 2026-10-09, settling #141's replay question). Every redemption refused at
     §6's check 3 or later counts toward a bucket keyed on the `token` the verified descriptor
     names. That key is a `Token.id` the container signed (check 2), not a value the caller chose,
     and not a network identifier. Only such refusals count toward it, so one held descriptor's
     chain growth is bounded, and neither a stranger's sweep nor another token's replays spend it.
     **a1p**, the order: the per-token bucket is read after check 2, the first point at which its
     key is known, and before check 3. While it holds, a redemption naming that token gets §3's
     refusal, counted and not evaluated, a valid descriptor included, which is therefore not spent,
     and appends no `context.fetch`: that is the bound. The two outer buckets are read first, as
     for every request at the door.
   - **Two buckets, both enforced** ([0.3 · 24]): one container-global, one keyed on the transport
     source address, never on a value the caller supplies. A network identifier keys a bucket and
     never enters the chain. The `rest` counters are the door's own, so exhausting them never
     locks the owner out of `/login`, and the reverse holds too.
   - **A throttle that holds does not evaluate, and fails closed** (§12.1 rule 4). While either
     bucket holds, every request at the door gets its route's uniform failure, counted and not
     evaluated: `401` on a bearer route, a live token included; §3's refusal at redemption, a
     valid descriptor included, which is therefore not spent. An attempt refused while a bucket
     holds is counted whatever it carries, since the door has not evaluated it. **Owner lockout
     is accepted. decided** (the Chief on #141, 2026-10-09): live tokens are not exempt from the
     container-global hold, since exempting them would validate a token before the throttle runs.
     The cost is one window per engagement, and it is renewable, not a single-window event: a
     sender who refills the container-global bucket in each new window holds it for as long as it
     keeps sending, about 300 requests per 300 s, and the owner's whole door, blob pulls included,
     stays refused while it does (as `authorization-server.md` §11.0 states for the AS surfaces;
     a6 on #184). The decision stands as written, and it is revisited only if it bites in
     practice. TODO(chief), #141: confirm the decision holds for a renewable, not a capped, cost.
   - **Two kinds of request stand outside the throttle. a1p** (#294): every `OPTIONS`
     (`identity.md` §6's preflight, or §3's refusal of one), and every request at the
     protected-resource metadata's path (`identity.md` §7: the metadata on `GET`, §3's refusal
     otherwise). None reads a credential, and each answer turns on the request alone, the same for
     every caller, so it is answered as usual while a bucket holds and is never counted.
   - **The chain.** No attempt at the door appends an engage entry: the door has no per-attempt
     event a caller-less attempt could carry. The release appends `authz.release` with `surface:
     rest`, `refused` and `window_key` whenever the throttle engaged, `refused: 0` included (§12.1
     rule 5). At the close of each container-global window in which the throttle admitted any
     `401`, or any redemption refused at §6's check 1 or 2, the timer appends **`rest.tally`**
     once, as `authorization-server.md` §12 row (h) does: `principal: none`, `actor: rest`, and
     three closed `details` keys, `unauthorized` (the count of those `401`s), `forged` (the count
     of those redemptions) and `window_key`, derived from that bucket as §12.2 states. No such
     admission, no entry. The response is unchanged by any of it.
   - **What pairs, and what stands alone.** Each release's `window_key` is derived from the
     bucket that engaged, as §12.2 states. A release of the container-global bucket pairs with
     that window's `rest.tally`, when one appended, by `window_key`. A release of a per-source
     bucket carries that bucket's key, which joins no other entry: the door appends no engage
     entry, and no tally carries a per-source key. That release is the engagement's whole trace.
     `rest.tally`'s two counts are what the container-global bucket admitted and counted; a
     redemption refused at check 3 or later is in neither, and is attributed in its own
     `context.fetch`. A window can engage with no `rest.tally` at all, so `authz.release`'s
     `refused` is the complete engagement signal. **a1p**, all of this bullet.
   - **What the chain bounds.** An unauthenticated sweep reaches the chain at one `rest.tally` per
     window plus one release per engagement, never once per attempt. A redemption refused at check
     3 or later names its token and appends its own `context.fetch` (§6), at most the per-token
     rate per window per token, plus one release when that bucket engaged. A per-token release
     carries `surface: rest`, `refused` and a `window_key` derived from that bucket (§12.2), and
     no token id: §12.1 rule 5's three keys are closed. It is attributed by the `context.fetch`
     entries of the same window that name the token. That join is exact only when one per-token
     bucket engages in the window. When two or more do, the chain shows which tokens drew
     refusals and each release's `refused`, but not which count belongs to which token: the
     window's per-token releases are attributable to that set of tokens as a whole. **a1p**: the
     limit is accepted rather than closed, since closing it puts a token-derived key in rule 5's
     closed set, a contract change for a phase boundary. TODO(a1p), #141: raise it there if an
     owner needs the per-token split.
   - **Rates. decided** (the Chief on #141, 2026-10-09): container-global, 300 counted attempts
     per 300-second window; per source address, 30 per 300-second window. A bucket that engages
     holds until its window closes. `AS_THROTTLE_WINDOW_SECONDS` and `AS_THROTTLE_RATES["rest"]` in
     `_types.py` carry them. A well-behaved client meets a `401` only on an expired or revoked
     token, a handful per window. A 300-second window shows a sweep on the chain within five
     minutes, the grant's own lifetime (§6), and caps `rest.tally` at 288 entries a day under a
     sustained sweep.
   - **The per-token rate. a1p proposes**, `TODO(chief)`, #141: 30 refusals per token per
     300-second window, the per-source number. A client that retries a lost response meets one or
     two such refusals per grant; 30 bounds one held descriptor at 8,640 attributed entries a day.
     Lockout is per token: while it holds, that token's own downloads at this door are refused
     until the window closes, and no other token's are. The number is not in `_types.py` until the
     Chief confirms it, and a build issue carries it as open.

## 3 · The one refusal

**Every refusal that turns on what exists or what the token may do is one response, defined once,
byte-identical. decided** (`capabilities.md` §6 clause 1, [0.3 · 42]; #155):

```
HTTP/1.1 404 Not Found
Content-Type: application/json
Cache-Control: no-store
X-Content-Type-Options: nosniff

{"error":"not_found"}
```

The status, the four lines and the body bytes are this door's not-found refusal. **a1p**: the
bytes; §6 clause 1 fixes only that they are one. The response carries no other header that varies
with the request (no `ETag`, no `Last-Modified`, no length that differs).

It is the answer to every one of these, with no distinction between them:

- an item, scope or node id that is **absent**, **tombstoned**, or **outside the token's coverage**;
- a covered scope where the token **lacks the capability** the endpoint needs (§4's table);
- an item the serving policy does not serve to this token: quarantined, or an unverified `rule`
  (`container.md` §4–§5, `context-item.md` §5);
- an `interactive`-only endpoint (§4) called with a `client` principal. **a1p**: the running CLI
  refuses this with its own text (`_owner`), and #155 brings it into line;
- a path no route declares, and a method a route does not declare. **a1p**, following the
  lifeboat's R12: a framework `405` would confirm the path exists. One exception: a verified
  caller's `GET` or `DELETE` at `/mcp` gets the transport's `405`, since `/mcp`'s `401` already
  tells everyone it exists (`identity.md` §7);
- a `BlobGrant` redemption that fails any check (§6), and an upload address that fails any of §4.4
  item 2a's checks 1 to 6 (v0.7 §AL; **a1p**; running).

**The move gate keeps its order.** `organize` is checked before the audience delta is computed
(`container.md` §6), so the refusal is the same whichever branch the move would have taken.
**decided.**

**The ledger may record which case occurred; the response may not** (`capabilities.md` §6 clause 3).
Timing is a SHOULD (clause 4). **decided.**

**Malformed requests get one other answer.** A request that fails on a fact identical for every
container (unparseable JSON, a missing required field, a `kind` outside `context-item.md` §2, a
`find` query outside the grammar) gets `400` with `{"error":"invalid_request"}` and the same four
headers; on one route the body also names the field at fault (§4.3, `POST /v1/grants`; running).
**a1p**, by `authorization-server.md` §7.1's split between `invalid_scope` and `access_denied`.
Validation of the request's shape runs **before any lookup**, so a `400` never depends on an id
the request names.
A string anywhere in the request that holds U+0000 is one such fact: no store keeps it outside a
document (`storage.md` §3.7). **a1p** (#331).
A string anywhere in the request that is not well-formed Unicode (a surrogate code point outside a
pair) is another such fact. **a1p**.

**An ambiguous path tail gets the third answer.** A scope parameter or body field accepts a node id
or a path tail, as `resolve_ref` does (`container.md` §2). A tail that matches more than one node the
token covers is refused and nothing is picked ([0.3 · 1]): status `409`, the same four headers, and
`{"error":"ambiguous","matches":[<path>, …]}`, the paths sorted. **decided**, that the refusal names
the matches; **a1p**, the bytes (#187). The candidates are only the nodes the token covers, so the
answer names nothing the token could not list at `GET /v1/scopes`; a tail whose only matches are
uncovered is §3's refusal. It appends one `context.fetch` with `items: []`, as the running MCP door's
`_probe` does. `GET /v1/find` never answers it: a search covers every match (`store.find`).

**Only a principal holding `fetch` is told the matches. a1p** (#294): they are what
`GET /v1/scopes` would list, and it needs `fetch`. Any other gets §3's refusal and §4's probe
instead, as for an absent tail, on every route that takes a reference, `POST /v1/items` included,
and in the MCP tools alike (`egzos_fetch`, `egzos_remember`, `egzos_places`).

**A store that cannot take the container's write lock in time answers `503`**, with
`{"error":"busy"}`, `Retry-After: 1` and the same four headers: the store raised `StorageBusy`
(`storage.md` §3.6), as it does when a statement before the act's COMMIT finds its connection to
the database ended, or a new one could not be opened (**a1p**, #420, running on postgres), or
when the store refuses the act's COMMIT with its block certain to be rolled back and the same
act safe to send again (**a1p**; running), and nothing was written. It depends on the
container's load or its database's reach and on no fact the request names, so it tells a caller
nothing §3's refusal hides. A request reaches the write lock
only after authentication and its route's checks, but for §2's token check itself, which every
well-formed container token value reaches alike, so a `503` there names no token either. **a1p**
(#331).

**A read that finds no connection to the database before a route runs answers `busy` as well**:
a read the door makes there (of its configuration, the allowed origins among them, the throttle's,
or one a provider token's checks make) raised `StorageAway` (`storage.md` §3.6). It can come
before any credential is read and is the same for every caller, with a credential or without, so
it names no token and no fact of the request; no route ran, so nothing of an act was written, and
no entry is appended, the chain being out of reach too. Inside a route such a read answers
`internal`: an act of the request may already have been written. **a1p** (#508), running on
postgres.

**Any other failure answers `500` with `{"error":"internal"}`** and the same four headers, never a
stack, a path, a driver's message or an exception's text. **running** (the door's catch-all);
**a1p**, binding it (#331).

**The MCP tools and the CLI answer these alike.** Each carries the same word (`invalid_request`,
`busy`, `internal`) in its own channel (an MCP tool's error result, the CLI's exit status and
message), and neither ever shows a driver's message. **a1p** (#331).

## 4 · The v1.0 endpoints

Every response body is JSON. An item is serialised per `context-item.md` §1, unknown fields
included. **The door never renders an item**: a body, a title or a tag is a JSON string value,
returned verbatim, and is data. **a1p.** A browser client that displays one escapes it (its design
spec's job).

| method · path | does | needs | mirrors | events |
|---|---|---|---|---|
| `GET /v1/fetch?scope=&query=&kind=` | resolve the layered context at a scope (default: the token's start, as `egzos_fetch`) | `fetch` | `egzos_fetch` | `context.fetch`; `blob.grant` per §6 |
| `GET /v1/find?q=` | search across what the token sees, in the query grammar of `egzos.store.find` | `fetch` | `egzos find` | `context.fetch` |
| `GET /v1/items/{id}` | one item | `fetch` on its scope | the lifeboat's item read; `egzos_get` (§4.7) | `context.fetch`; `blob.grant` per §6 |
| `GET /v1/inbox` | captured, not yet wrapped or promoted | `fetch` on the inbox | `egzos_inbox` | `context.fetch` |
| `GET /v1/scopes?under=` | the child nodes of a node the token covers | `fetch` | `egzos ls`, `egzos_places` | `context.fetch` |
| `GET /v1/scopes?tree=1&under=` | every place under a start the token covers, in one read (§4.1 item 5) | `fetch` | — (new: #518, **a1p**) | `context.fetch` (`read: tree`) |
| `POST /v1/items` | write an item — text, or an artifact from an upload (§4.4); it lands `unverified` | `remember` on the target scope | `egzos_remember`; an artifact: `egzos_upload_finish` (§4.7, running), and within `egzos_add_file` (§4.7, running) | `item.add`; `blob.put` where an artifact is promoted; where the save replaces a file of its name (§4.4; running), also that file's `item.tombstone`, and `blob.delete` where §4 says; `context.fetch` with a `409 name_taken` |
| `POST /v1/uploads` | open an artifact upload (§4.4) | `remember` on its scope | `egzos_upload_open` (§4.7, running), and within `egzos_add_file` (§4.7, running) | none; `context.fetch` with a `409 name_taken` (§4.4; running) |
| `POST /v1/uploads/{id}/address` | a fresh single-use address for the bytes of an upload of the caller's own (§4.4 item 2a; running) | the opener, holding `remember` on the upload's scope | `egzos_upload_address` (§4.7, running) | none; `context.fetch` on a refusal |
| `PUT /v1/uploads/{id}` | send the upload's bytes; they are staged (§4.4) | the opener; or, with no bearer, the upload's address (§4.4 item 2a; running) | within `egzos_add_file` (§4.7, running); the address: an agent's own program (§4.7, running) | `upload.put`; or `context.fetch` on a refused id |
| `DELETE /v1/uploads/{id}` | discard an upload no item was written from, open or orphaned, and its staged bytes (§4.4) | the opener; for an orphan, also the person an agent or a terminal opener serves (v0.7 §AC, §AJ); or an admin | `egzos_upload_discard`, the opener's (§4.7, running) | `upload.discard` |
| `POST /v1/items/{id}/move` | move an item; the gate decides, and asks for the confirm inline when the audience widens (§4.2) | `organize`; `publish` to widen; for an agent's grant, an item it saved and a destination as §4.8 says, never parking a proposal (**decided**, v0.7 §AO; not running until its code lands) | `egzos mv` | `item.move` with `gate.pass.silent`; or `context.fetch` (first leg), then `step_up`, `gate.pass.confirmed` and `item.move`; or `gate.propose`; for an agent's grant, `context.fetch` where it moves nothing (§4.8); where it replaces a file of its name (§4.4; running), also that file's `item.tombstone`, and `blob.delete` where §4 says; `context.fetch` with a `409 name_taken` |
| `POST /v1/items/{id}/copy` | copy an item; the same gate as move (§4.2) | `fetch` on the source; `remember` and `organize` on the destination; `publish` to widen; never an agent's grant, which §3's refusal answers (**decided**, v0.7 §AO; not running until its code lands) | — (new: v0.7 §V) | as move, with `item.copy`; where it replaces a file of its name (§4.4; running), also that file's `item.tombstone`, and `blob.delete` where §4 says; `context.fetch` with a `409 name_taken` |
| `POST /v1/pending/{proposal}/approve` | approve a parked proposal, with the confirm (§4.2) | an `interactive` principal that decides over it | `egzoscore trust approve` | `context.fetch` (first leg); `step_up`, then `approval.execute` or `approval.stale`; where its approve replaces a file of the name (§4.4; running), that file's `item.tombstone`, and `blob.delete` where §4 says; `context.fetch` with a `409 name_taken` |
| `POST /v1/pending/{proposal}/deny` | deny a parked proposal, with the confirm | as approve | `egzoscore trust deny` | `context.fetch` (first leg); `step_up`, `approval.deny` |
| `POST /v1/items/{id}/promote` | promote an unverified item to verified, with the confirm | an `interactive` principal covering its scope | `egzos trust promote` | `context.fetch` (first leg); `step_up`, `approval.promote`; `blob.put` where a staged artifact's bytes are promoted (§4.4) |
| `DELETE /v1/items/{id}` | tombstone an item: at once, or with the confirm where a person promoted it (below) | an `interactive` principal holding `organize` on its scope | `egzos rm` (new, beside it) | `item.tombstone`, with `details.staged_deleted` where it releases staged bytes, and `blob.delete` where an agent's kept file's bytes go to the place for deleted bytes (`storage.md` §4; running on sqlite, and on Postgres once the owner's schema step has run), and once v0.7 §AW runs where a removed file's bytes go there because the remover saved it (**not running**); a promoted item's: `context.fetch` (first leg), then `step_up` and `item.tombstone` |
| `POST /v1/scopes` | create a container node | coverage of the parent; `admin` above its `structure_floor`; for an agent's grant, also `organize` and `fetch` on the parent (**decided**, v0.7 §AO; not running until its code lands), and §4.8's rules (not running until their code lands) | `egzos mk` | `node.create` |
| `DELETE /v1/scopes/{id}` | remove a project or a thread: an empty one at once; one that holds things with the confirm, with every place and item in it (§4.8); with the confirm where another's access names it or a place under it (§4.8) | an `interactive` principal holding `organize` and `fetch` on it; for one that holds things, the one that made it (§4.8); where another's access names it or a place under it, also one who could end that access (§4.3, §4.8) | — (new: v0.7 §AO, §AP) | at once: `node.remove`; where it holds things or another's access names it or a place under it: `context.fetch` (first leg, and a `409` that carries `"removes"`), then `step_up`, `item.tombstone` for each item (and `blob.delete` where §4 says), `upload.discard` for each of the caller's uploads it discards, and `node.remove` for each place, the place itself last |
| `POST /v1/scopes/{id}/keep` | keep a place an agent made as the person's own: `made_by` becomes null, `named_by` stays (§4.8) | an `interactive` principal holding `organize` and `fetch` on it | — (new: v0.7 §AO) | `node.keep`; `context.fetch` where there is nothing to keep (§4.8) |
| `POST /v1/scopes/{id}/move` | move a thread into another project; its id, its name and what it holds stay, and only its parent changes; with the confirm where the move shows it to someone new (§4.2, §4.8) | an `interactive` principal holding `organize` and `fetch` on the thread and on the project, who made the thread; `publish` where the move widens (§4.8) | — (new: v0.7 §AS) | `gate.pass.silent` and `node.move`; or `context.fetch` (first leg), then `step_up`, `gate.pass.confirmed` and `node.move`; `context.fetch` where it moves nothing or answers `409 cannot_move` or `409 name_taken` (§4.8) |
| `PATCH /v1/items/{id}` | rename an item: an artifact's file name, a text item's title; at once, or with the confirm where it is verified or a person promoted it (§4.5) | an `interactive` principal holding `organize` and `fetch` on its scope | — (new: #404) | `item.rename`; a verified or promoted item's: `context.fetch` (first leg), then `step_up` and `item.rename`; where it replaces a file of its new name (§4.5), that file's `item.tombstone`; `context.fetch` with a `409 name_taken` |
| `PATCH /v1/scopes/{id}` | rename a project or a thread, with the confirm; its id stays (§4.5) | a person holding a provider token whose grant holds `admin` over `["*"]`, and `organize` and `fetch` on it; never a terminal's token | — (new: #404) | `context.fetch` (first leg), then `step_up` and `node.rename`; `context.fetch` where the name is the one it bears, or with `409 name_taken` (§4.5) |
| `GET /v1/limits` | what this door serves, and its upload limits (§4.6) | any valid token | `egzos_limits` | `context.fetch` (`read: limits`) |
| `GET /v1/pending` | unverified items and open proposals | an `interactive` principal | `egzoscore trust pending` | `context.fetch` |
| `GET /v1/blobs/{sha256}?…` | redeem a `BlobGrant` | the grant (§6) | — (new: F5) | `blob.pull` |

**a1p**: the paths, the parameters and the request bodies. **decided**: each row's capability and
event, from the running door it mirrors, the capability table in `capabilities.md` §1, and
`structure_floor` (F2); the address route's row and the `PUT` row's leg with no bearer are **a1p**
(v0.7 §AL). `GET /v1/scopes` and `POST /v1/scopes` read and create nodes; a node read
is a read, so it appends `context.fetch` (`events.md` §4 invariant 2). `POST /v1/scopes` needs no
capability at or below the floor from a person or a container token, only coverage of the parent;
an agent's grant (§4.8) makes a place only where it holds `organize` and `fetch`, and §3's refusal
answers it otherwise (**decided**, v0.7 §AO; #479; **not running** until its code lands, and until
then an agent's grant, too, needs only coverage of the parent);
a create above the floor without `admin` is §3's refusal, not the CLI's "needs admin" text (#155).
The row `DELETE /v1/scopes/{id}` is **decided** (v0.7 §AO, §AP; #479), and **running** for an
empty place, which goes at once (§4.8), and for a place that holds things that no other's
access names, nor a place under it (§4.8); a place another's access names, or under which it
names one, answers its `409` `{"error": "not_empty"}` to every caller who covers it until that
paragraph of §4.8 lands (**not running**). The row
`POST /v1/scopes/{id}/keep` is **decided** (v0.7 §AO; #479), and **not running** until its code
lands: until then it is §3's refusal, as a path no route declares. The row
`GET /v1/scopes?tree=1&under=` is **a1p** (#518), its capability and its event included, and
**running** (§4.1 item 5). The row
`POST /v1/scopes/{id}/move`, its capability and its events included, is **a1p** (v0.7 §AS), and
**running**. The row `PATCH /v1/scopes/{id}`, its capability and its events included, is **a1p**
(v0.7 §AK), and **running** (§4.5). The row `PATCH /v1/items/{id}` is **not running** (§4.5).

**Two projects or two threads beside each other never bear the same name.** That two threads may
not, nor two projects, is **decided** (the Chief, 2026-11-30; v0.7 §AQ, #532); the rest of this
paragraph is the operator's reading of it (**a1p**, #532). `POST /v1/scopes` for a `project` or a
`thread` whose name a live place of the same type with the same parent already has makes nothing. A
caller that holds `fetch`, the one that can list the parent's places (§4.1 item 5), is answered
`409`, the same four headers as §3's, and `{"error":"name_taken"}`, which carries no id and no path;
any other caller is answered §3's refusal, the same status, bytes and headers as this route's other
refusals. Either answer appends §4's probe, as this route's other refusals do. Two names are the
same where they are equal once the white space at both ends is dropped (what Python's `str.strip`
drops), then decomposed (NFD), case folded and composed again (NFC), which is Unicode's canonical
caseless match; a name is still kept as given (§4.5). The check is made in the write lock in which
the place is written, so two requests at once never both make it, and only after every refusal this
route gives today: a caller that does not cover the parent, or may not make that type there, gets
§3's refusal and §4's probe whatever is there. A removed place's name is free again. Places that
already share a name stay as they are, listed and removable; a place the door makes by itself, the
inbox or a thread a capture opens (`container.md` §2), is made without this check and, once made,
bears its name as any other place does. For an agent's grant, §4.8's "Names that stand" answers in
place of this once its code lands. **running**, for `POST /v1/scopes` and `egzoscore mk`.

**Lists are viewer-scoped and complete.** `fetch`, `find`, `inbox`, `scopes` and `pending` return
what the token may see and nothing else: no count of what was withheld, no marker where something
was, and no pagination in v1.0. A list with hidden members and a list without them are
indistinguishable (`capabilities.md` §6 clause 2). **decided**; `withheld` belongs in the ledger
entry, as the running doors write it. Cursor pages are `[v1.1 · #137 7, 10]`.

**A refusal appends a read.** A request naming a scope or item that §3 refuses appends one
`context.fetch` with `items: []`, identical for every case. **a1p**, following the running MCP door
(`_probe`: *"a probe is a read too"*). The case may be recorded in `details` (§3).
Its `details.ref` is the id or reference the request gave, as given, only where that is text of 1
to 1024 characters with no tab, no newline and no character the door writes as its escape
(`_term.py`); any other is written as `(name not kept)`, so the entry stays bounded. No answer
turns on which was written. **a1p**; running at this door's routes, the MCP door's tools, the
address route and a grant's redemption (§6).

**Attribution.** Every entry this door appends names its caller, never `none` (`events.md` §2). For a
container `Token`: `actor` = its `owner`, `principal` its principal. For a provider token: as
`identity.md` §3a's attribution clause — a person is `actor: user:<sub>`; an agent is `actor:
agent:<client_id>` with `details.for: user:<sub>`. **decided.** A person at a terminal is `actor:
user:<sub>` too, with `details.terminal` naming the terminal (`identity.md` §3a; **a1p**, v0.7 §AJ).

**Artifacts arrive through an upload** (§4.4): the staging rule for an agent-proposed artifact
(`storage.md` §4), with v0.7 §AL's keep (§4.4 item 3), and the dedup rule ([0.3 · 41]) apply to it.

**A person tombstones an item; an agent never does, but for the file its own save replaces
(§4.4; not running while held)** (#296). **a1p**, the `DELETE /v1/items/{id}`
row and these bullets:

- **Needs** an `interactive` principal holding `organize` where the item sits. `capabilities.md`
  §1 gives `organize` the moving of items between containers, and a tombstone takes the item out
  of every one, and so out of every audience: the furthest inward move, which `container.md` §6
  floors on `organize` at the source, as it does every move. Six capabilities are the whole
  vocabulary (§1), so none is added for it. A `client` principal gets §3's refusal: a person
  decides on what an agent wrote (§4.4), and MCP has no tool for this. The one tombstone a save
  appends for the file it replaces, an agent's own included, is §4.4's ("Two files in one place
  do not have the same name"; **a1p**, v0.7 §AT; **running** for a person's save at
  the routes and at `egzoscore add`; **not running** for an agent's save and in §4.7's tools),
  and is no act of this route. The inbox thread a pure
  capture
  opened keeps the name the item's title gave it (`container.md` [0.3 · 2]).
- **An item no person has promoted goes at once**, an unverified `rule` included (the route
  serves nothing of it), answering `{"result": "tombstoned"}`: §4.4's release. An artifact whose
  bytes are still staged releases them, deleted (`BlobStore.discard`) unless another upload or
  staged item holds the same `sha256` (`storage.md` §4), a copy of a staged artifact included, and
  its upload frees its slot. A `confirm` sent with it is ignored and concludes nothing.
- **A verified item, or one a person has promoted (`provenance.approved_by`) whatever its status
  now, takes the confirm** (§4.2): removing curated knowledge goes behind a re-authentication, by
  analogy to v0.7 §AD's sudo model (a1p). The first leg answers `newly: []` and names what it
  removes, `"tombstones": {"item", "kind", "auto_title"}`, the title untrusted display data; its
  `context.fetch` carries the same as `details.tombstones`.
- **One atomic step** holds a second leg's `step_up`, the tombstone and its `item.tombstone`
  (`kind`, `status` as it stood, and `staged_deleted: <sha256>` only where it decided to delete
  staged bytes nothing else holds). Their deletion is decided inside the same lock, before the
  entry, so the entry claims only bytes there were (another item's promotion may have moved them
  already); a failure rolls the tombstone back with it. The bytes are deleted after the COMMIT, in
  a block of their own that first re-checks that nothing holds them, and a crash before then leaves
  them to the next open's sweep (`storage.md` §3.6). **a1p** (#351, running;
  `tests/store/test_uploads.py`). Promoted bytes are never deleted ([0.3 · 44]), but for
  an agent's kept file that no person promoted, whose bytes go to the place for deleted bytes
  (`storage.md` §4; **decided**, the Chief, 2026-11-27, v0.7 §AL (6), §AN), in this same step, with
  `blob.delete` (**a1p**; running on sqlite, and on Postgres once the owner's schema step has
  run). Since v0.7 §AW a removed file's bytes also go there, to be erased for good 30 days later,
  where the remover saved it (`storage.md` §4, "Which bytes, once v0.7 §AW runs"; **decided**,
  the Chief, 2026-12-02: "Purge after 30 days."; **a1p**, who saved a file and that a file
  someone else saved keeps its bytes, which his words "keep approved ones" and "erase others'
  files too" would turn; **not running** until its code lands). The answer's body and
  `item.tombstone` are the same whether or not bytes went there.
- **Absent, uncovered, already tombstoned, quarantined, or without `organize`**: §3's refusal and
  §4's probe, the same for each.
- **`egzoscore rm <id>`** tombstones an item no person has promoted, with the owner `Token` (`admin`
  over the whole container), and appends the same `item.tombstone`. A promoted item it refuses,
  whatever its status now: any process that can run the terminal could run `rm`, so a promoted item
  is tombstoned only at the door, where the confirm asks the person. A quarantined item reads as
  absent, as at the door. An agent's kept file it removes sends its bytes to the place for deleted
  bytes as the door does (`storage.md` §4; running on sqlite, and on Postgres once the owner's
  schema step has run, as the door's), and once v0.7 §AW runs so does any file it removes that the
  door would send there, the owner `Token`'s `self` being the remover (**not running**). **a1p.**

### 4.1 · Success responses (#187)

**a1p**, every clause of this subsection unless it cites otherwise: the bodies below bind the running
shapes each row mirrors onto HTTP (`Resolver.resolve`, `store.find`, `Trust.move`, `Trust.pending`,
`NodeService.create`). A field not named here is not on the wire, and a builder adds none.

**One status, the same headers.** Every success is `200 OK` with the three header lines of §3's
refusal (`Content-Type: application/json`, `Cache-Control: no-store`, `X-Content-Type-Options: nosniff`) and
no `ETag`, `Last-Modified` or `Location`. A write answers `200` too: the body says what happened, and
a create, a silent move and a parked proposal never differ by status code. A cached success beside an
uncached refusal would make the two distinguishable in a shared cache, and a body is user data that
no intermediary keeps. §6's redemption is the one exception: it streams bytes under its own headers.

**Every body is a JSON object, never a bare array.** Each list sits under a key that names its
members, so a v1.1 key (`[v1.1 · #137 7, 10]`'s cursors) is an addition, not a break. A client
ignores a top-level key it does not know. No body carries `withheld`, a count, or any other trace of
what the token was not served (§4's lists rule): the count is the ledger's, as the running doors
write it. This also closes `container.md` §4's `TODO(a1p)` for this door, since no shape here
differs between a silent refusal and an empty result.

**No framing.** The MCP door's `banner` and per-response `fence` exist for a model reading the result
as prompt text. This door returns JSON values, and §4's "data" rule is its framing: a body carries
neither.

**Request bodies** are JSON objects. A missing required field, a field of the wrong type, or a field
the row does not name is `400` (§3).

| route | request | `200` body |
|---|---|---|
| `GET /v1/fetch` | — | `{"scope": <path>, "chain": [<layer>], "items": [<entry>]}` |
| `GET /v1/find` | — | `{"items": [<entry>]}` |
| `GET /v1/items/{id}` | — | `<entry>` |
| `GET /v1/inbox` | — | `{"items": [<entry>]}` |
| `GET /v1/scopes` | — | `{"nodes": [<node>]}` |
| `GET /v1/scopes?tree=1` | — | `{"nodes": [<node>]}` (§4.1 item 5; **a1p**, running) |
| `POST /v1/items` | `{"body", "kind"?, "scope"?, "key"?, "tags"?}`, or `{"kind": "artifact", "upload", "scope"?, "key"?, "tags"?}` (§4.4), with `"replace"?` and `"name"?` beside `upload` (§4.4, v0.7 §AT; running) | `{"item": <item>}`; a taken name: `409` `{"error": "name_taken", "replace"}` (§4.4; running) |
| `POST /v1/uploads` | `{"scope", "name", "mime", "size", "sha256"}`, and `"replace"?` (§4.4, v0.7 §AT; running) | `{"upload": <id>, "expires_at"}`, and `"put_url"`, `"put_expires_at"` (§4.4 item 2a; running); a taken name: `409` `{"error": "name_taken", "replace"}` (§4.4; running) |
| `POST /v1/uploads/{id}/address` | — | `{"upload": <id>, "put_url", "put_expires_at"}` (§4.4 item 2a; running) |
| `PUT /v1/uploads/{id}` | the raw bytes | `{"upload": <id>, "sha256"}` |
| `DELETE /v1/uploads/{id}` | — | `{"result": "discarded"}` |
| `POST /v1/items/{id}/move` | `{"to", "confirm"?}`, and `"replace"?` (§4.4, v0.7 §AV; running) | `{"result": "moved", "item": <item>}`, `{"result": "confirm", …}` (§4.2; with `"replaces_file"` where `replace` counts) or `{"result": "pending", "proposal": <id>}`; a taken name: `409` `{"error": "name_taken", "replace"}` (§4.4; running) |
| `POST /v1/items/{id}/copy` | `{"to", "confirm"?}`, and `"replace"?` and `"name"?` (§4.4, v0.7 §AV; running) | `{"result": "copied", "item": <item>}` (the new copy), `{"result": "confirm", …}` (with `"replaces_file"`, `"copies_as"` where they count) or `{"result": "pending", "proposal": <id>}`; a taken name: `409` `{"error": "name_taken", "replace"}` (§4.4; running) |
| `POST /v1/pending/{proposal}/approve` | `{"confirm"?}`, and `"replace"?` (§4.4, v0.7 §AV; running) | `{"result": "confirm", …}` (§4.2), with `"replaces_file"` where `replace` counts, then `{"result": "executed", "item": <item>}` or `{"result": "stale"}`; a taken name: `409` `{"error": "name_taken", "replace"}` (§4.4; running) |
| `POST /v1/pending/{proposal}/deny` | `{"confirm"?}` | `{"result": "confirm", …}`, then `{"result": "denied"}` |
| `POST /v1/items/{id}/promote` | `{"confirm"?}` | `{"result": "confirm", …}`, then `{"result": "promoted", "item": <item>}` |
| `DELETE /v1/items/{id}` | `{"confirm"?}` | `{"result": "tombstoned"}`; a promoted item's: `{"result": "confirm", …, "tombstones"}` (§4.2) first |
| `POST /v1/scopes` | `{"type", "name", "parent"?}` | `{"node": <node>}` |
| `DELETE /v1/scopes/{id}` | `{"confirm"?}` | `{"result": "removed"}`; where it holds things or another's access names it or a place under it: `{"result": "confirm", …}` (§4.2) first, carrying `"removes"` where it holds things and `"revokes"` where access ends; `409` `{"error": "not_empty"}` to a caller that covers it where §4.8 does not let it go, with `"removes"` where the bound alone stops it (§4.8) |
| `POST /v1/scopes/{id}/keep` | — | `{"node": <node>}`, the node as it now stands, kept or as it was (§4.8) |
| `POST /v1/scopes/{id}/move` | `{"to", "confirm"?}` | `{"result": "moved", "node": <node>, "from", "loses"}`; where the move widens: `{"result": "confirm", …, "moves"}` (§4.2) first; `{"node": <node>}` where `to` is the thread's own parent; `409` `{"error": "cannot_move"}` to a caller that covers the thread and the project where §4.8 does not let it move, and `409` `{"error": "name_taken"}` where the project has a live thread of its name (§4.8; **a1p**, v0.7 §AS, running) |
| `PATCH /v1/items/{id}` | `{"name", "confirm"?, "replace"?}` | `{"item": <item>}` (§4.5); a verified or promoted item's: `{"result": "confirm", …, "renames"}` (§4.2) first; a taken name: `409` `{"error": "name_taken", "replace"}` (§4.5) |
| `PATCH /v1/scopes/{id}` | `{"name", "confirm"?}` | `{"result": "confirm", …, "renames"}` (§4.2), then `{"node": <node>}` (§4.5) |
| `GET /v1/limits` | — | `{"contract", "features", "upload_max_bytes", "inline_max_bytes", "uploads_held_max", "agent_uploads_held_max"}`, `"file_call_max_bytes"` and `"agent_kept_max_bytes"` (§4.6), and `"agent_places_max"`, `"agent_place_name_max"` and `"agent_item_moves_max"` (§4.6; **decided**, v0.7 §AO; not running until its code lands) |
| `GET /v1/pending` | — | `{"items": [<item>], "proposals": [<proposal>]}` |

- **`<item>`** is a `ContextItem` per `context-item.md` §1, unknown fields included, returned as
  stored. Nothing in this subsection is ever added inside it.
- **`<entry>`** is `{"item": <item>, "layer": <path>, "layer_type": <type>, "shadowed_by": <id> |
  null}`, `container.md` §4's `ResolvedItem` with its `trust` key removed as that clause decides,
  plus, when §6 minted a grant for this read, `"grant": <BlobGrant>` and `"grant_url": <string>`.
  The two grant keys are absent otherwise, never `null`. **They sit beside `item`, never inside it
  or its `content`**: a grant is a fact of this read and this token, as `shadowed_by` is a fact of
  this resolution, and a client that wrote an item back would otherwise persist a credential into
  it. §6 item 4 is read this way.
- **`<layer>`** is `{"node": <id>, "path": <path>, "type": <type>, "policy": "serve-unverified" |
  "verified-only"}`, the running resolver's layer. `chain` lists only the layers the token covers,
  innermost first (`container.md` §3, §4 invariant 3).
- **`<node>`** is `{"id", "type", "name", "parent", "created_at", "path", "made_by", "named_by"}`:
  `container.md` §2's persisted node plus its computed path, unknown fields included, but
  `made_for`, which is never served (§4.8). `made_by` is the `agent:<client_id>` of the agent that
  made the place, until a person keeps it; `named_by` is the `agent:<client_id>` whose chosen name
  the place carries, until a person renames it (§4.5). Each is served to an `interactive` principal
  and to that agent, and is null to every other reader and where no agent made or named the place
  (§4.8). (`made_by` and `named_by`: **decided**, v0.7 §AO; **not running** until their code lands,
  and until then neither key is served.)
- **`<proposal>`** is `container.md` §6's parked proposal, `_types.Proposal` with the wire key
  `from` (`PROPOSAL_WIRE_KEY_FROM`), except that its `from_path` and `to_path` are rendered from
  its ids as they stand when it is served (§4.5; **a1p**, v0.7 §AK, **running**).
- **`<path>`** is a path as `NodeService.path` renders it (`container.md` §2).

**Per route:**

1. **`GET /v1/fetch`** carries the layering, not a flat list: `scope` is the resolved scope's path,
   `chain` the covered layers, and `items` every served item in layer order, innermost first,
   shadowed items included with `shadowed_by` set (`container.md` §4, most-specific-wins). Within a
   layer the order is newest first by `lifecycle.created_at`, with ties broken by `id` descending,
   on both backends (`storage.md` §2, #326).
2. **`GET /v1/find`** returns its hits newest first by `lifecycle.updated_at`, then by `id`
   descending, as `store.find` does. `layer` is the hit's own node's path and `shadowed_by` is
   always `null`: a search resolves no chain. A `q` that is empty or absent is the same request:
   it holds no text and no filter, and the answer is every item `store.find` shows the token, in
   this order; it is never a `400`. **a1p** (#356); **running**, the rule of this sentence
   (`tests/api/test_door.py`).
3. **`GET /v1/items/{id}`** returns one `<entry>`, `layer` its own node, `shadowed_by` `null`.
4. **`GET /v1/inbox`** returns the inbox's served items as entries whose `layer` is each item's
   thread (`egzos_inbox`'s `thread`). This row mints no grant (§4's table has no `blob.grant` on
   it): an artifact above the threshold carries neither `inline` nor `grant`, and a client reads it
   at `GET /v1/items/{id}`.
5. **`GET /v1/scopes`** returns the child nodes of `under`, sorted by path. `under` absent is the
   token's start, as `egzos_fetch`'s default: the personal root for a token over everything, the
   token's first scope for a narrower one. **a1p** (a1r on #288). `egzos_places`, the same read
   for an agent, answers with no `under` for a narrower token every place its grant or registration
   names that exists and it covers, each as a `<node>` whose `parent` is null where the token does
   not cover that parent, sorted by path, in one `context.fetch` whose `subject` and `scope` are
   null. **a1p** (#415, 2026-11-27).
   **`GET /v1/scopes?tree=1`** answers in one read what a client assembles from these listings one
   request at a time: the listing of the start, then the listing under every place it finds, breadth
   first, each place once. The start is `under` where it is given, a place the token covers as for
   the listing; with no `under`, the personal root for a token over everything, and for a narrower
   one every place `egzos_places` lists for it with no `under`, each served as there (its `parent`
   null where the token does not cover that parent), and none where no place it names is live:
   `{"nodes": []}`, where the listing with no `under` refuses it. A place is served only where the
   token covers it, and only places under one served are read further. Each is the `<node>` the
   listing serves, its `path` included, and the list is sorted by path, then by id, so two places of
   one name keep one order. Every such place is served: the list is complete, with no pagination, as
   every list here is. `tree` takes the one value `1`: any other value, the parameter twice, or a
   parameter the route does not name is §3's `400`, as today. Who may ask is who may list places: a
   token holding `fetch`, and with `under` one covering it; any other gets §3's refusal and §4's
   probe. The read appends one `context.fetch` with `items: []`, `details.read: tree`,
   `details.places` the number of places served, its `subject` and `scope` the start (null for a
   narrower token with no `under`): it does not name each place, since what it served follows from
   the start, the caller and the entries before it on the chain that made, renamed or removed
   places. `egzos_places` is unchanged. **a1p** (#518, 2026-11-30); **running**, the rule of this
   sentence (`tests/api/test_listing_reads.py`).
6. **`POST /v1/items`** returns the item as written: `trust.status` is `unverified` (`container.md`
   §5). `kind` defaults to `memory`; `scope` absent is pure capture, a fresh auto-titled thread in
   the inbox (R11), as `egzos_remember`.
7. **`POST /v1/items/{id}/move`** tells the gate's outcomes apart by `result` alone. `moved`
   is the silent pass (`gate.pass.silent`), or the confirmed one (`gate.pass.confirmed`, §4.2), or,
   for an agent's grant, a call that names the place the item is already in (§4.8), and
   carries the item at its new scope, unverified again where the mover is a client
   (`_reset_if_agent_run`). Until #121 is ruled, a move an `interactive` principal makes, or
   proposes and a person approves, keeps the item's `trust.status`; a `verified` item a client
   moves lands `unverified`, on the silent pass and, where a client proposed it, on the approved
   proposal; the ids so reset are `details.reset` on `gate.pass.silent` and `approval.execute`
   (`events.md` §1). **a1p** (#121, running; `tests/test_freeze_rules.py`). `confirm` asks the
   human (§4.2). `pending` is the parked proposal
   (`gate.propose`) and carries **its id and nothing else**. The proposal's `audience` names other
   tokens' owners and clients: credential metadata, which this door serves only to the interactive
   principal at `GET /v1/pending`, since a client-facing token read needs the event `[v1.1 · #137
   10]` defers. The flagship's *moved* and *pending* states read `result`.
8. **`POST /v1/scopes`** returns the created node. `parent` absent is the personal root, as
   `egzos mk`. To a principal without `fetch`, the node's `path` is `null`: a computed path
   names its ancestors, and only `fetch` reads names (§3). **a1p.**
9. **`GET /v1/pending`** is two lists as `Trust.pending` returns them (a proposal's paths rendered
   as §4.5 says), plus §4.4's `staged` and
   `uploads` where the reader has any: `items`, every `unverified`
   item in a scope the token covers, and `proposals`, every `open` proposal the token decides over
   (`Trust.decides_over`: it covers both ends). Both are viewer-scoped; the running CLI lists every
   pending item and proposal because its owner token covers `*`, and a narrower grant (`identity.md`
   §4) sees only its own. Quarantined items are never in `items`
   (`container.md` §4 invariant 2). `items` includes an unverified `rule`, as `egzos trust pending`
   and the lifeboat's queue show one today, because promotion is read from this queue: the queue is
   the one place an `interactive` principal reads one, and §3 refuses an unverified rule at every
   other route. **decided** by the Chief's merge of this PR, closing #187's `TODO(chief)` on the
   running behaviour: the one carve-out from "rules are served verified-only", and only to the person
   who decides whether a rule becomes verified.

10. **`POST /v1/items/{id}/copy`** answers as move does. `copied` carries the new item: a fresh id, the
   destination's scope, `trust.status` `unverified` (the copy is a new write), `provenance.derived_from`
   the source's id; the source is unchanged. Bytes are not duplicated: an artifact copy names the same
   `content.sha256` ([0.3 · 41]'s dedup).

### 4.2 · The confirm at this door

The confirm (`identity.md` §5) is how a person says yes to something that widens who can see an item,
and to every human-only act. **decided** (v0.7 §U); **a1p** the HTTP shape.

1. **Two legs, one route.** A confirm-gated request — a move or copy whose audience delta is
   non-empty, asked by an `interactive` principal holding `publish`; or approve, deny or promote;
   or, **a1p** (§4, #296), a tombstone of an item a person promoted; or, **a1p** (§4.5, v0.7 §AK),
   a rename of an item that is verified or that a person promoted, or of a place; or, **decided**
   (§4.8, v0.7 §AP; running where no other's access names it or a place under it), the removal
   of a place that holds things; or, **a1p** (§4.8, v0.7 §AS; running), the move of a thread
   whose audience delta is non-empty, asked by an `interactive` principal holding `publish` — sent
   **without** a `confirm` field moves and decides nothing. After the route's own checks pass
   (coverage and capability first, `container.md` §6's order, so a token that may not do the act gets
   §3's refusal whatever the delta), it answers `{"result": "confirm", "newly": [<name>],
   "challenge": <id>, "webauthn": <options> | null, "expires_at"}`. `newly` names who would newly see
   the item — each grant's or registration's display name — and is `[]` for approve, deny and promote
   of an item already in place. The same request sent again **with** `confirm` completes it (item 3).
   There is no separate challenge route: a challenge exists only as the first leg of the act it is for.
2. **The first leg is a read, and is audited.** It appends one `context.fetch` with `items: []`,
   `subject` the item, proposal or node, and `details: {"confirm_for": <act>, "newly": [<name>]}`:
   showing who would newly see an item is a read of credential metadata (`events.md` §4 invariant
   2). It is served only to the `interactive` principal about to act — the same reader
   `GET /v1/pending` serves a proposal's audience to. On §4.3's grant routes `<act>` is
   `grant.add` (`POST /v1/grants`) and `grant.revoke` (a gated `DELETE /v1/grants/{sub}`), the
   name the act's `step_up` carries in `details.act`. **a1p** (#299, running;
   `tests/api/test_grants.py`).
3. **The second leg** carries `"confirm": {"challenge": <id>, "proof": "biometric", "assertion":
   <WebAuthn assertion>}`, or `"proof": "button"` with no assertion where `confirm.allow_button` is
   `true` **and the person has no registered credential** — once they have one, the button is refused
   for them (`identity.md` §5) — and, on §4.3's acts on grants and registrations, a fresh sign-in
   (§4.3). A terminal's token concludes no second leg, whatever the proof (`identity.md` §5). The
   container then, as **one atomic step** — of two concurrent requests presenting one
   challenge, at most one proceeds past it, as §6's grant spend:
   - finds the challenge live, unspent and **bound to this request**: the same principal (the
     `Token.id`, or the provider token's `sub` and `client_id`), the same act, subject and destination,
     and the same audience delta, recomputed now; and, **a1p** (v0.7 §AK; **running** for a
     promote, a tombstone that takes the confirm, a move or copy's confirm and an approve, and not
     running for a rename until its code lands), on an act on an item (a promote, a tombstone or a
     rename that takes the confirm, a move or copy's confirm, and an approve, for each item its
     proposal names), the item's `lifecycle.version`, `scope` and `trust.status`, each as the
     first leg read it: a second leg that finds any of the three
     changed concludes `mismatch` and changes nothing, and the person asks again and sees the item
     as it now is. An approve that passes this still meets `container.md` §6's manifest check,
     which binds the items' ids, the target and the audience, and not an item's name. Each act
     that changes an item between the two legs moves at least one of the three: a rename, the
     version (§4.5); a promote, `trust.status` and the version; a move, `scope`; a quarantine,
     `trust.status`; a tombstone ends the item, and a second leg on a tombstoned item is §3's
     refusal; a copy leaves its source as it was; a title pass, where one runs, moves the version
     with the title it writes. The running code moves the version on a promote, a move, a
     quarantine and a tombstone (**a1p**, #305, running). A rename is served only where it moves
     the version too and every confirm on an item is bound to the three (§4.6). A place's rename
     is bound to the node's id, its name as the first leg read it and the body's new `name`, as
     given (§4.5) (**a1p**; **running**). A move or copy's confirm that names a file to replace is
     bound to that id too, and a copy's to the body's `name` as given, or to there being none
     (§4.4; **a1p**, v0.7 §AV (i); **running**); an approve that names a file to replace is bound
     to that id too (§4.4; **a1p**, v0.7 §AV (i); **running**), and an item's rename to the
     body's new `name` as given and to the `replace` (§4.5; **a1p**, v0.7 §AV (i); not running). The
     lifeboat's and the terminal's approve of a proposal (presence, `identity.md`) is bound the
     same way to each item's `lifecycle.version`, `scope` and `trust.status` as the page that
     armed it read them: changed, it is refused and the proposal stays open (**a1p**, v0.7 §AK,
     §AV (i); **running**). A place's removal is bound to the
     node's id, to the ids of every place and item the first leg found, each item's
     `lifecycle.version`, `scope` and `trust.status` as it read them, and the ids of every held or
     orphaned upload of the caller's that names them, and to the set of grants, registrations and
     tokens serving anyone but the caller that name it or a place under it, an empty set included;
     not to the counts alone (§4.8) (**a1p**, v0.7 §AP; **running**). A thread's move is bound to
     the node's id, its parent as the first leg read it, the destination's id, the ids of the items
     in it with each one's `lifecycle.version`, `scope` and `trust.status` as it read them, and the
     audience delta and who would no longer see it (§4.8) (**a1p**, v0.7 §AS; **running**);
   - verifies the proof (`identity.md` §5);
   - spends the challenge.

   Then it appends `step_up` (`outcome: confirmed`, `details.proof`), the act's gate or approval event
   (`gate.pass.confirmed` with `audience_delta` and the `step_up`'s `seq`; or `approval.execute` /
   `approval.stale`, `approval.deny`, `approval.promote`), and `item.move` or `item.copy` where one
   moved.
4. **Every proof that is presented and concludes is audited, success or failure.** A stale, spent,
   foreign or mismatched challenge, a failed assertion, a button where buttons are off, any proof
   from a terminal's token, a `client_id` that may not be registered (§4.3), and a delta
   that changed since the challenge append `step_up` with `outcome: refused`, `details.proof` as
   presented and `details.reason` (`stale`, `spent`, `foreign`, `mismatch`, `assertion`, `button_off`,
   `delta_changed`, `terminal`, and §4.3's `not_fresh` and `registered`), as `events.md` §1 requires
   of every concluded presence
   check. The answer to the caller is the same whatever the reason: `{"result": "confirm", …}` with a
   fresh challenge and the act's first-leg fields as they now stand: the new `newly`, where the
   delta changed, and the act's own field where its first leg carries one: `tombstones`,
   `registers`, `signs_in` or `revokes` (**running**), `renames` (**a1p**, v0.7 §AK, running
   for a place), `removes` (**decided**, v0.7 §AP, **running**), `replaces_file` and `copies_as`
   (**a1p**, v0.7 §AV; **running**: `replaces_file` for a move, a copy and an approve,
   `copies_as` for a copy), or `moves` (**a1p**, v0.7 §AS, **running**).
   The ledger says which case it was; the response does not (`capabilities.md` §6 clause 3).
5. **A challenge is single use and lives `step_up.window_seconds`, at least 60 seconds.** A proof
   that concludes spends its challenge whether it is confirmed or refused, as §6's grant is spent at
   check 4 whatever the later checks decide (a6 on #284); a refused attempt always gets a fresh one.
6. **A `client` principal never gets `confirm`.** Its widening move or copy parks as a proposal
   (`gate.propose`, `pending`) for a person to decide, as today; approve, deny and promote are §3's
   refusal to it; a `confirm` field from a `client` principal is ignored, never honoured, and appends
   nothing beyond the route's own refusal or proposal. **decided** (§U).
7. **`webauthn` is `null`** when the person has registered no credential with this container: only
   the button is then possible, and an owner who set `confirm.allow_button` to `false` must register
   one (§4.3) before any confirm-gated act. A first leg served to a terminal's token answers
   `webauthn: null` whatever the person has registered: no proof is possible from it, and the act is
   finished in a browser (`identity.md` §5, §8). Where it is not `null`, `webauthn` is the WebAuthn
   Level 3 JSON form of the request options (`PublicKeyCredentialRequestOptionsJSON`: binary members
   base64url without padding), and item 3's `assertion` is an `AuthenticationResponseJSON`. **a1p**
   (#374); **running**, the rule of this sentence (`tests/api/test_credentials.py`).
8. **A gated `DELETE` carries its `confirm` in its JSON body**, the one form the door reads (§4.1's
   and §4.3's `{"confirm"?}`). The door reads no query parameter for it: a `confirm` in the query is
   §3's `400`. **a1p** (#374); **running** (`tests/api/test_door.py`).

### 4.3 · Grants, agents, terminals and confirm credentials

The routes behind `identity.md` §4–§5. **a1p**, every clause that cites no decision, binding those
records onto HTTP. Every route here needs an **`interactive` principal**: a `client` principal gets
§3's refusal on all of them, reads included, because who else holds access is credential metadata an
agent is never served. Every list is viewer-scoped and complete (§4). Every read appends
`context.fetch` with `items: []` and `details.read` naming what was read. The `/v1/grants`,
`/v1/grant`, `/v1/agents` and `/v1/terminals` routes need a person holding a provider token: a
container `Token` names no `sub`, so it gets §3's refusal there, and its holder acts on grants from
the CLI or the lifeboat (`identity.md` §4).

| method · path | does | needs | `200` body | events |
|---|---|---|---|---|
| `GET /v1/grants` | the user grants | `admin` over `["*"]` | `{"grants": [<grant>]}` | `context.fetch` (`read: grants`) |
| `POST /v1/grants` | grant a provider user access, with the confirm (§4.2) | `admin` over `["*"]` | `confirm`, then `{"grant": <grant>}` | first leg; `step_up`, `identity.grant` |
| `DELETE /v1/grants/{sub}` | revoke a user grant and every registration serving that `sub`; another person's with the confirm (below) | `admin` over `["*"]` | `{"result": "revoked"}`; another person's: `confirm` first | `identity.revoke`, and one per registration it ends (`kind: agent` or `terminal`); another person's: first leg; `step_up`, then each `identity.revoke` |
| `GET /v1/grant` | the caller's own grant: what they hold, and over which places (below) | a person's token issued to this container's own client | `{"grant": {"capabilities", "scopes"}}` | `context.fetch` (`read: grant`) |
| `GET /v1/agents` | agent registrations serving this person; all of them for an admin | any grant | `{"agents": [<agent>]}` | `context.fetch` (`read: agents`) |
| `POST /v1/agents` | register an agent to serve the caller, on the terms they chose on the consent page (below), with the confirm | any grant; the registration within it | `confirm`, then `{"agent": <agent>}` | first leg; `step_up`, `identity.grant` |
| `DELETE /v1/agents/{client_id}?sub=` | revoke one registration; one serving someone else with the confirm (below) | the person it serves, or an admin | `{"result": "revoked"}`; someone else's: `confirm` first | `identity.revoke`; someone else's: first leg; `step_up`, `identity.revoke` |
| `GET /v1/agents/{client_id}/log?sub=&limit=` | what the agent did for that person, newest first (the pyramid's log facet) | the person it serves, or an admin | `{"entries": [<entry-line>]}` | `context.fetch` (`read: agent_log`) |
| `GET /v1/terminals?ended=` | the live terminals signed in as this person, or with `ended=1` the ended ones; all of them for an admin | any grant | `{"terminals": [<terminal>]}` | `context.fetch` (`read: terminals`) |
| `POST /v1/terminals` | register a terminal as the caller's own, from the hand-off's flow, with the confirm | any grant | `confirm`, then `{"terminal": <terminal>}` | first leg; `step_up`, `identity.grant` |
| `DELETE /v1/terminals/{client_id}?sub=` | end one terminal's sign-in; one serving someone else with the confirm (below) | the person it serves, or an admin | `{"result": "revoked"}`; someone else's: `confirm` first | `identity.revoke`; someone else's: first leg; `step_up`, `identity.revoke` |
| `GET /v1/terminals/{client_id}/log?sub=&limit=` | what was done through that terminal, newest first | the person it serves, or an admin | `{"entries": [<entry-line>]}` | `context.fetch` (`read: terminal_log`) |
| `GET /v1/credentials?sub=` | confirm credentials | the person; an admin with `sub` | `{"credentials": [<credential>]}` | `context.fetch` (`read: credentials`) |
| `POST /v1/credentials` | register a WebAuthn credential for this person | any grant, and the rules below | `register`, then `{"credential": <credential>}` | `context.fetch` where the first leg issues a confirm challenge; `step_up` where a proof was presented; `identity.credential` |
| `DELETE /v1/credentials/{id}?sub=` | remove one, with a biometric confirm only, from the caller's own credential: an admin's recovery uses the admin's (below) | the person; an admin with `sub` (recovery) | `confirm`, then `{"result": "removed"}` | first leg; `step_up`, `identity.credential` |

- **Shapes.** `<grant>` is `{"sub", "name", "capabilities", "scopes", "created_at"}`. `<agent>` is
  `{"client_id", "name", "sub", "capabilities", "scopes", "created_at", "last_seen"}`, `last_seen` read
  from the ledger. `<terminal>` is `{"client_id", "name", "sub", "created_at", "last_seen"}`, its
  `last_seen` read the same way, null for a terminal not used yet; one that said what kind of
  machine it is also carries `"machine"` (below), and an ended one `"ended_at"`, read from its
  `identity.revoke`. `<credential>` is
  `{"id", "name", "rp_id", "created_at", "last_used"}` — never the public key
  or the credential id's bytes. `rp_id` is the host of the origin the key was made at; a key is
  asserted only at an origin of that host (`identity.md` §5), so a client can tell the keys a
  first leg here will offer from those it will not (**a1p**, #376). `<entry-line>` is `{"ts", "event", "subject", "scope"}`, with no
  chain position, which would count the lines the reader cannot see (the log's omission rule
  below). The log's `limit` is 1 to 200, 50 when absent; any other value is §3's `400`. **a1p.**
- **`sub` in a query** names the person a registration or credential belongs to. Absent, it is the
  caller; present and not the caller, the caller must be an admin. A `client_id` names one registration
  per person, so the pair `(client_id, sub)` is what a revoke or a log read acts on.
- **Request bodies.** `POST /v1/grants`: `{"sub", "name", "role"? | "capabilities"?, "scopes",
  "confirm"?}`. `POST /v1/agents`: `{"authorization_id", "client_id", "name", "role"? |
  "capabilities"?, "scopes", "confirm"?}`; the registration serves the caller; `name` is at most 128
  characters, untrusted display data. Its `client_id` is a UUID written in lower-case hexadecimal,
  the form the provider issues (`identity.md` §4); any other is §3's `400`, before any lookup
  (**decided**, v0.7 §AO; #479; **not running** until its code lands). `POST /v1/terminals`:
  `{"authorization_id", "client_id",
  "name", "machine"?, "confirm"?}`; it serves the caller too, and its `name` is held to the same
  rule, as is its `machine`, the line a terminal may give for the kind of machine it is (below):
  the key is left out when the terminal gives none, and a `machine` that is null or not a string
  is §3's `400`. A role bundle expands at grant time (`capabilities.md` §2). No
  grant or registration exceeds the caller's own grant: wider capabilities or scopes are §3's refusal.
  The body of `POST /v1/grants` or `POST /v1/agents` names exactly one of `role` and `capabilities`
  (a role of `capabilities.md` §2, or at least one of §1's six) and 1 to 64 `scopes`; anything
  else is §3's `400`, before any lookup. (**running**, the rule of this sentence.) The `sub` of
  `POST /v1/grants` is the provider's user id: 1 to 255 characters, with no whitespace and no
  control or format character; any other is §3's `400`, before any lookup. **a1p** (#299,
  running; `tests/api/test_grants.py`). Where the body of `POST /v1/grants` is well formed but
  for the value of `sub`, `name`, `role`, `capabilities` or `scopes`, its `400` names that field
  beside the error, as in `{"error":"invalid_request","field":"scopes"}`: the first at fault in
  that order, and `role` where the body names both or neither of `role` and `capabilities` (a
  `null` names nothing). It is decided on the body alone, as every `400` is (§3). A `400` for any
  other cause carries no `field`: a missing key, a key the body may not carry, text §3 refuses
  anywhere in a request (U+0000, ill-formed Unicode) and a malformed `confirm` among them. No
  other route's `400` carries one. **a1p** (#372, running; `tests/api/test_grants.py`).
- **Who registers an agent: each person, their own.** Anyone holding a user grant registers agents
  that serve themselves, an admin the same way, with the confirm and never beyond their own grant
  (above), and needs no `publish`; `identity.md` §4's intersection still applies at check time. Nobody
  registers an agent to serve someone else. The person it serves, or an admin, revokes it. **decided**
  (v0.7 §AB). A person holds at most 16 live agent registrations: a 17th answers `429` with
  `{"error":"too_many_agents"}` and §3's headers before any leg, a fact about the caller's own, so the
  audience the gate computes over registrations (`identity.md` §4) stays bounded. A `client_id` equal
  to `identity.client_id` is §3's refusal: it names a person here, never an agent. **a1p.**
- **A person reads their own grant.** `GET /v1/grant` → `{"grant": {"capabilities", "scopes"}}`: the
  capabilities and the scopes of the caller's own live user grant, read from its record
  (`identity.md` §4), the capabilities by name and each scope a node id or `"*"`. **decided** (the
  Chief, 2026-11-26, v0.7 §AM; #377), in his words "The screen lists your things and you tick what
  this agent gets", that the person chooses an agent's terms on the consent page; and **decided**
  (the Chief, 2026-11-26, v0.7 §AM: "go with your suggestion") that a person who is not an admin
  reads their own grant for it. **a1p**, the route, whom it serves and its shape. **Running**,
  after every rule it needs below; a door from before it answers the path with §3's refusal, as a
  path no route declares. **It never lands before the rules it needs:** a door serves this read only where it already runs
  every rule below that is marked as landing with it (the first leg's `terms` and `replaces` and
  their binding, `"*"` alone, and ids alone) and keeps §4.5's rule on a place's name, so a page
  that is served the read is at a door that runs them all, and a page refused it offers no choice
  (below). §4.6 names the word `grants.own` where this read is served, and only there.
  - **It serves the caller's own grant and nothing else.** It takes no parameter and names no one:
    an admin reads another person's grant at `GET /v1/grants`, never here. The body holds no `sub`,
    `name` or `created_at`, and no count or trace of any other grant, registration or `Token`.
  - **It serves ids, never a name.** A grant written at this door keeps the node ids its refs
    resolved to, never the refs, and `"*"` as itself (**running**). The route serves a scope only
    where it is `"*"` or the id of a node that exists, and leaves out, with no marker, anything else
    the record holds. It serves the id alone: no name, type, path or parent of the node, and no node
    above or beneath it. Each id it serves is a scope of the caller's own grant, so the caller
    covers it (`capabilities.md` §5) and none lies outside what they hold. The route adds no name to
    what a caller can read: a place's name is served, as before, by other reads, among them `GET
    /v1/scopes`, for the places under a place, and `GET /v1/fetch`, whose first `chain` layer is the
    scope it was asked for (§4.1), both of which need `fetch`. A person whose grant holds no `fetch`
    gets ids here and no name.
  - **What it newly serves:** to a person who is not an admin over `["*"]`, their own capability
    set and the node ids their grant names, as they stand at the time of the read. A node id holds
    the time its place was made. `capabilities.md` §6 clause 1 is unchanged: every refusal stays
    the one refusal, and this read answers a person about their own grant only, never a `client`
    principal or a `Token` about itself. It is not `[v1.1 · #137 5, 10 or 11]`, which stay
    deferred: it returns the grant's record as written, says of no place whether the caller may
    write there, computes no coverage and lists no token. An admin over `["*"]` already reads both
    at `GET /v1/grants`.
  - **Needs** a person's provider token issued to this container's own client (`identity.md` §4),
    which a registered terminal's is not. Every other caller gets §3's refusal and §4's probe: a
    `client` principal, which no route serves anything of what its person holds, its own
    registration included; a container `Token`, which names no `sub` and has no grant record (a
    `Token`'s own read is `[v1.1 · #137 10]`); and a registered terminal's token, because the read is
    for the consent page, which runs in a browser, and a terminal's token registers
    nothing (below). A sign-in a terminal kept before terminals were registered names the container's
    own client (`identity.md` §8), and is served as any person's token is. No MCP tool reads it.
  - **Answers:** `200`, and otherwise only §2's and §3's; no `409` or `429` is this route's. A
    request that carries any parameter is §3's `400` to every caller alike, decided on the request
    alone, as a parameter on `GET /v1/grants` is (**running** there), before the caller's kind or
    anything else is looked up. A person whose grant was revoked is unauthenticated (`identity.md`
    §3, check 7), so a `200` always carries a live grant.
  - **Event:** one `context.fetch` with `items: []` and `details.read: grant`, its `subject` and
    `scope` null as `GET /v1/grants`' read runs; its `actor` is the person whose grant was read. A
    refusal appends §4's probe instead.
- **An agent's terms are its person's own choice.** A registration's capabilities and scopes are
  what the person it will serve chose on the consent page, for that agent, in that visit.
  **decided** (the Chief, 2026-11-26, v0.7 §AM; #377): "The screen lists your things and you tick
  what this agent gets." **a1p**, the rest of this clause and each clause below that cites no
  decision of its own: that the choice is of places and of what the agent may do in them; that the
  terms come from nowhere else; and that the provider's own scopes carry none of it. That the terms
  lie within the person's own grant is **decided** (v0.7 §AB). The clauses say what the door
  enforces and what the consent page owes, egzos.io's and a self-hosted provider's alike, since the
  door cannot see a screen.
  - **The door enforces the bound, twice.** A body whose capabilities, as expanded, hold one the
    caller's grant lacks, or whose `scopes` reach beyond the caller's coverage (a place it does not
    cover, an absent one, or `"*"` for a caller who does not hold it), is §3's refusal and §4's
    probe before any leg. The second leg checks the bound again inside the registration's atomic
    step, against the caller's grant as it stands then: where the grant has narrowed since the first
    leg, or was revoked after the door verified the caller, nothing is registered, no proof is
    concluded, and the answer is §3's refusal and §4's probe (a caller whose grant was revoked
    before that is §2's `401`). A choice of nothing cannot be sent: a body with no capability or no
    scope is §3's `400` (above). The door takes the bound from its own records, never from the page.
    **running.**
  - **The door binds the terms.** The challenge is bound to the capabilities as expanded and to the
    scopes as the node ids the door resolved them to, so the terms a first leg was asked for are the
    only terms its second leg can land: a second leg that names any other within the bound concludes
    §4.2's `mismatch` and registers nothing (one beyond the bound is §3's refusal first, above). Its
    answer is a fresh first leg, as for every refused proof (§4.2 item 4), and that leg's challenge
    is bound to the terms the second leg named: the page shows the person those terms before it
    asks for another proof, and presents no proof for terms it has not shown. A registration keeps
    those ids, never the refs it was sent. **running**, each thing this clause says the door does;
    what the page shows is the page's (**a1p**). **The first leg says the terms it bound.** It
    answers, beside `registers`, `"terms": {"capabilities", "scopes"}`: the capabilities as expanded
    and the scopes as those node ids, or `["*"]`. Its `context.fetch` carries the same as
    `details.terms`, so the chain holds the terms each first leg was asked for, a leg the person
    walks away from included. The page draws what the person confirms from that answer, never from
    its own record of what it sent. The answer serves the caller nothing new: each id is a place
    they cover, as `<agent>` answers it once registered. **a1p**, **running**, ahead of the read
    (above), which lands only after it.
  - **The page offers only what the person holds, and ticks nothing for them.** It offers the
    capabilities and the places that the person's `GET /v1/grant`, read at this door in that visit,
    bounds, and no others, and the whole container only as its own choice (below). Nothing is ticked
    until the person ticks it, so the least choice is none, and a page with no choice sends nothing. The
    contract fixes this, and does not leave it to a page's design, because a tick the person did not
    make is not their choice. Nothing the client supplies selects, suggests, orders or ticks a place or
    a capability: not the provider's `scope` string, not any other parameter of its authorization
    request, not what it registered about itself at the provider, not its name, which stays display data
    labelled as the agent's own claim (below), and not the name of any place, which is the text of whoever
    named it (below). A page that finds no `grants.own` among `GET /v1/limits`' words (§4.6), or gets
    §3's refusal from `GET /v1/grant`, as from a door before this read, offers no choice and
    registers no agent there.
  - **What the page sends is what it shows.** It sends `capabilities`, each by its name in
    `capabilities.md` §1, never a `role`; and each chosen place as its node id, never a path, or
    `"*"` for the whole-container choice alone (below). So the door expands and resolves nothing out
    of the person's sight, and the body is what the challenge binds. It shows each place by the path
    the person's own read served for that id in that visit, or by the id alone where no read served
    one (above), and two places whose paths are the same with their ids as well. It shows the terms
    as the rules give them: one set of capabilities over every chosen place, since a registration
    holds one set (`identity.md` §4); each place with everything beneath it, now and later, since
    coverage is computed down the path at check time (`capabilities.md` §5); that an agent makes a
    thread or a project under a chosen place only where it holds `organize` and `fetch` there, as
    §4.8 says, and that whoever is served a place is served the places made in it (§4's
    `POST /v1/scopes`; **decided**, v0.7 §AO; **not running** until its code lands, and until then
    covering a place lets its holder create a container under it at or below its
    `structure_floor`, a thread or a project by default, whatever its capabilities); and that an
    agent holding `fetch` is served each chosen place's path, which names every place above it
    (§4.1 item 8).
  - **A place's name on this page is untrusted display data**, as an agent's name is: a place is
    named by whoever made it (§4's `POST /v1/scopes`), or from the first words of what was written
    where a capture opened it (`container.md` §2), or by the admin who last renamed it (§4.5,
    **running**), and `<node>` names, in `made_by` and `named_by`, an agent
    that made or named the place (§4.8; **decided**, v0.7 §AO; **not running** until its code
    lands, and until then `<node>` names no maker), which a client draws in its own words and with
    its own mark beside the name, never as part of it (**decided**, v0.7 §AO; **not running** until
    its code lands). The page draws
    each name inert: escaped, with no control or formatting character of a name acting on the text
    around it, never where or in the style in which the page's own words stand, each segment of a
    path set apart by the page's own drawing and never by a character a name holds. It shows each
    place beside its kind and its path where a read of the person's own served them, and by its id
    alone where none did (above). It lists the places in an order it states on the page, which no
    client and no name can steer: an order by name, and one that puts the place made last first,
    are both steered by whoever makes or renames a place (§4's `POST /v1/scopes`, §4.5). A tick gives the node whose
    id the page sends and what lies beneath it, whatever any name says. The choose step is not
    offered at a door that does not keep §4.5's rule on a place's name ("A name's shape"), which
    is **running** where a place is made: a door from before it lets `POST /v1/scopes` take any 1
    to 255 characters but U+0000, and a capture name its thread from the first 40 characters of
    its item's title, the writer's own text. That rule holds every name a place is given
    or renamed to, on any surface, a captured thread's included, to 1 to 255 characters with no
    `/` or `:`, no control, line-separator or paragraph-separator character, no bidirectional
    control, and never `*`. It does not reach a name given before it ran, which stays as it is; it
    leaves every other formatting character, a zero-width one among them, and names that look
    alike; and it lets two places side by side share a name. A door serves `GET /v1/grant` only
    where it keeps that rule (above), so a page that is not served the read offers no choice and
    registers no agent. Every name, one the rule does not reach included, is drawn inert all the
    same, and two places whose paths are the same are shown with their ids (above). **a1p.**
    Since v0.7 §AQ a person's new project or thread may not take a name a place of its type beside
    it already has (§4); places that already share one, and the threads a capture opens, still may,
    so the ids stay (**a1p**, #532).
  - **The whole container is one choice of its own.** **decided** (the Chief, 2026-11-26, v0.7 §AM):
    an agent may be given the whole container, now and later. **a1p**, how it is offered. The page
    offers it only to a person whose `GET /v1/grant` holds `"*"`, as one choice set apart from the
    places, never ticked until the person ticks it, and worded plainly as everything in this cloud,
    what is made later and the inbox included. It sends `scopes: ["*"]` for that choice and for
    nothing else: never because the person ticked every place listed, and never beside a place,
    which `"*"` already covers. The door registers `"*"` for an agent only where the registrant's
    own grant holds `"*"`, and for anyone else it is §3's refusal by the bound (above); the
    challenge is bound to `"*"` as to any scope, and the registration's `identity.grant` carries
    `scopes: ["*"]`, the chain's record of the whole container (**running**). Before the rules below
    ran, the first leg answered `registers` and not the terms; an entry `"*"` was never resolved as
    a ref, and where every other entry resolved the door registered `["*"]`; and the other entries
    were §3's refs, an id or a path tail, so the page alone kept `"*"` to the whole-container
    choice. Three rules put that at the door, **a1p** and **running**, ahead of the read (above),
    which lands only after them: the first leg answers `terms`, `scopes: ["*"]` for the
    whole container, and the page words that confirm from the answer; `"*"` stands alone, so a body
    whose `scopes` hold it beside any other entry is §3's `400`; and on this route a scope is `"*"`
    or has the form of a node id, any other string being §3's `400`, and one of that form is read as
    an id alone, one that names no node the caller covers being §3's refusal, so no name is ever
    read as a place here. They replace for this route what `identity.md` §4 and
    §4.5 say of a scope given as a path tail and of a first leg naming no place. **Ticking places is not the whole container.** A place ticked gives that
    place and what is under it, a top place included. Today every place hangs under one of the
    container's two top places, since a place is made only under a parent and `init` makes the two
    that have none, so a registration on both top places covers what `"*"` covers (**running**). The
    page therefore shows a choice of both top places as covering everything now in the container and
    whatever is later made under them, and sends them as those two ids, never as `"*"`. The rule is
    that such a registration covers those two trees and no other: a place the container came to hold
    under neither would be covered by `"*"` and not by it. No such place can be made today, so the
    difference is **not running**.
  - **A place renamed, moved or removed between the choice and the confirm.** The terms are ids, so
    a place that was renamed is the place that was chosen, and its name was only how the page showed
    it. The door takes each place as an id alone (above; **running**), and finds it at each leg:
    one that names no node the caller covers is §3's refusal; and a place that has left the caller's coverage is §3's refusal by the bound. In each
    case nothing is registered. A person
    moves a thread into another project only as §4.8 has it, and no route or command moves
    any other place (**a1p**, v0.7 §AS; **running**); a person
    removes a place only as §4.8 has it (**decided**, v0.7 §AO, §AP; **running** for an empty
    place and for one that holds things that no other's access names, and **not running** for
    one another's access names until its code lands),
    and a place is renamed only as §4.5 has it (**running**); these
    answers do not turn on which act changed it. Two rules are owed before
    any door removes a place, and are **running**: that a scope is read as an id alone (above); and
    that the registration's atomic step finds each place again by its id as it then stands, and
    registers nothing where one is gone.
  - **The provider's scopes give nothing here, and are not shown as if they did.** The container
    reads no `scope` claim of any token: what a token may do is its grant's or its registration's
    (`identity.md` §4). **running.** The provider's own scopes are `openid`, `email`, `profile`,
    `phone` and `offline_access`, and it accepts no others: it refuses an authorization that names
    any other word itself, before a page is shown one. The first four select what the provider puts
    in an ID token and returns at UserInfo, and they limit nothing else: by its documentation, "All
    OAuth access tokens have full access to user data (same as regular session tokens)", and its
    scopes "do not control access to your database tables or API endpoints" (Supabase,
    https://supabase.com/docs/guides/auth/oauth-server/, the pages `oauth-flows` and
    `token-security`, read 2026-11-26). `offline_access` is the word a client asks a refresh token
    with, and many agents' clients send it. Here it decides nothing a client receives: not whether
    a refresh token is issued, which this provider hands a client with its first access token
    whether or not the word was asked; no claim beyond the `scope` string; no length of time. Like
    the other words, it is kept in the provider's record of the consent and in each token's `scope`
    claim, which this container does not read, so a later authorization that asks for no more than
    was last approved is approved without asking (below). So whatever its `scope` said, an agent
    approved here can keep signing in to this cloud until its registration is ended (`identity.md`
    §4). The documentation's list stops at four; the fifth, and what it decides, were read in the
    provider's public source on 2026-11-27, at release v2.199.0 of Supabase Auth
    (`internal/models/oauth_scope.go`, `internal/api/oauthserver/authorize.go` and `handlers.go`,
    `internal/tokens/service.go`). That is a reading of the source, as `identity.md` §3a's is. So
    the page reads no capability, no place and no length of time from an authorization's `scope`,
    shows the string nowhere, and treats two authorizations that differ only in it alike. It says
    instead, in fixed words of its own that are the same for every authorization: that approving
    lets this agent sign in to this cloud as the person, within what they tick; that it stays
    signed in to this cloud, with no end date of its own, until they or an admin end its access;
    and that the agent can read their account's record at the sign-in provider: their
    profile, their email, a phone number where the account holds one, and how they sign in. Those
    words are true only while `identity.md` §3a's two records stand: the operator's check that the
    identity project gives a client's token nothing more, and the live test at the provider. While
    either is missing or fallen the page approves no agent: it denies the authorization at the
    provider and calls no route here. The door checks neither record (`identity.md` §3a). An
    authorization whose `scope` names any word but those five is refused: the page denies it at the
    provider and calls no route here, having no true words for what such a scope would give. The
    provider refuses such a word first today; the page's own refusal is for a release that comes to
    accept one. **a1p** (the fifth word and the page's third sentence, 2026-11-27).
  - **Choosing again.** No route changes a registration's terms in place. Where the provider asks
    the person again about a client that already serves them, whatever made it ask, the client's
    own request included, the page offers the choice anew, from nothing, and says beside it that
    declining or leaving ends nothing: the agent keeps what it holds until the person ends it
    (below). The registration then confirmed replaces the earlier one in place and whole: the record
    is keyed on the pair `(client_id, sub)` (`storage.md` §3.2), so nothing of the earlier terms
    carries over and the two are never merged, and it takes no new slot (**running**). **The door
    says what a registration replaces.** Where a live agent registration of that `client_id` already
    serves the caller, the first leg answers, beside `registers` and `terms`, `"replaces":
    {"capabilities", "scopes", "created_at"}`: that registration as the door holds it, which
    `GET /v1/agents` already serves this caller. Its `context.fetch` carries the same as
    `details.replaces`. The challenge is bound to it, and to there being none where the first leg
    carried none: a second leg that finds, inside the registration's atomic step, another
    registration there, one where none was, or none where one was, concludes §4.2's `mismatch` and
    registers nothing. The `identity.grant` that records the new registration carries
    `details.replaces` too, so the chain says which terms ended with it. A first leg for a client
    that does not serve the caller carries no such key. The page shows `replaces` beside `terms`,
    both from that first leg's answer, before the confirm, and where either is `["*"]` it says so in
    the whole-container choice's own words: a narrower registration replaced by the whole container,
    or the reverse. **Running**, ahead of the read (above), which lands only after it, so no page
    offers the choice at a door that does not answer `replaces`. That an agent already approved is chosen for again and
    replaces what it had, with what is replaced shown before the confirm, is **decided** (the Chief,
    2026-11-26, v0.7 §AM: "go with your suggestion"); it answers the second question in #308's body,
    on re-registration: it is not refused. **a1p**, that the door's first leg is what shows it, and
    the shape above. The provider remembers a consent (`identity.md` §3a), and an authorization it
    approved without asking is not pending, so the page calls no route for it (below). A client with
    a live registration keeps it; for a client with none, the page withdraws the stale consent in
    place of following the approval (`identity.md` §4). A person who wants to choose again ends the
    agent, which is never gated (below), and egzos.io then withdraws their consent to that client at
    the provider, so that the client's next authorization is asked about. Narrowing a registration
    short of ending it is not in this door.
- **Who registers a terminal: each person, their own.** A terminal registration is the person's own
  sign-in at a terminal (`identity.md` §4): it holds no capabilities or scopes, and its token holds
  the person's grant as it stands at each request. **decided** (v0.7 §AJ). **a1p**, the rest:
  - Anyone holding a user grant registers their own, with the confirm, and nobody registers one for
    someone else. The person it serves, or an admin, ends it, and so does the terminal itself,
    whose token is its person's.
  - **A `client_id` is registered as a terminal once.** One that names any registration here, an
    agent's or a terminal's, live or revoked, for any person, is never registered as a terminal, and
    one that names a terminal's is never registered as an agent. **The door does not say so before a
    leg.** Such a request is served its first leg like any other; its second leg, inside the
    registration's atomic step, concludes `step_up` refused, `registered`, and is answered with a
    fresh first leg, as every refused proof is (§4.2 item 4). The answer is the same whether or not
    the `client_id` was ever registered here, and the ledger says which case it was. A terminal that
    was ended never returns. A `client_id` equal to `identity.client_id` is §3's refusal before any
    leg, as on `POST /v1/agents`: that id is no secret. **What stays open:** a caller whose proof
    they know to be good, and who is refused, may infer that the id was taken; each such try costs
    a confirm and is on the ledger.
  - A person holds at most 16 live terminal registrations, counted apart from their agents: a 17th
    answers `429` with `{"error":"too_many_terminals"}` and §3's headers before any leg.
  - **A terminal may say what kind of machine it is.** `machine` is one line beside the name
    (`identity.md` §8), there to help the person recognise their terminals: the terminal's own
    claim, kept on the registration and served in `<terminal>`. Nothing checks it and nothing is
    decided on it. A registration made without one never gains one. On the chain it is written
    where the name is, in `details.signs_in` of each first leg's `context.fetch` (below), the
    fresh first leg that answers a refused second leg included, and in no other entry: the
    `identity.grant` that records the registration does not carry it, and every entry made at a
    terminal already names the terminal (`identity.md` §3a). A door from before `machine` answers
    §3's `400` to a body that carries the key, as to any key it does not name, and a page that
    gets that answer registers the terminal without it. **a1p** (v0.7 §AJ, the Chief's ask of
    2026-11-15; #394).
- **Each family of routes reads and acts on its own kind.** `GET /v1/agents` never lists a terminal
  and `GET /v1/terminals` never an agent, and a `client_id` of the other kind is §3's refusal on
  every agent and terminal route, the revoke and the log included. `GET /v1/terminals` lists live
  registrations; with `ended=1` it lists the ended ones instead, so that a terminal's log can still
  be read after it is ended, and egzos.io can withdraw the person's consent to it at the provider
  (`identity.md` §4). **a1p** (v0.7 §AJ).
- **A terminal's token gives no one access.** `POST /v1/grants`, `POST /v1/agents`,
  `POST /v1/terminals`, `POST /v1/credentials` and `DELETE /v1/credentials/{id}` are §3's refusal to
  a terminal's token before any leg: access is given, and a confirm credential kept or removed,
  from a browser. On every other confirm-gated act it is served the first leg and concludes no
  second (§4.2 item 3). **a1p** (v0.7 §AJ). `GET /v1/grant` is §3's refusal to it too (above;
  **a1p**, v0.7 §AM; **running**).
- **The container never presents a caller's token to the provider**, here or anywhere (`identity.md`
  §3a), so it does not read the provider's authorization itself. **The consent page owes the checks
  instead**, egzos.io's and a self-hosted provider's alike: it reads the authorization with its own
  first-party session, and calls this route only for one that is pending, was requested by the
  person whose container token makes the call, is for the body's `client_id`, and names no scope
  but the provider's five; and it refuses a `client_id` registered on another container (`identity.md`
  §3a). **a1p** (a1r and a6 on #285; the scope check, v0.7 §AM). For a terminal it owes one more
  check: it calls `POST /v1/terminals` only for a client it registered at the provider itself,
  in this browser, for a sign-in the person continued, with egzos.io's callback that client's
  one redirect URI (`identity.md` §3a). **a1p** (v0.7 §AJ). Where the page denies, on the person's
  word or its own (records fallen, the cloud closed, a scope beyond the provider's five), it tells
  the provider to deny; whatever it refuses, it stays and never navigates to the client's redirect.
  **a1p** (#379); **running** at egzos.io (`Egzos/egzos-platform`'s `agent-authorization.ts`
  `denyAuthorization`, pinned by its `test/agent-consent.test.ts`).
- **What the container holds to is the registrant's confirm.** The first leg answers `newly: []` and, in
  its own field, `"registers": {"client_id", "name"}`: the agent is not a person, and its `name` is
  the agent's own claim, untrusted display data that every surface escapes and labels as the agent's
  (design-gap Egzos/egzos-platform#117). The first leg's `context.fetch` carries the same
  `details.registers` (the `name` as escaped display data), so a first leg the person walks away from
  still names the agent it showed. The challenge is bound to the body's `client_id`, its capabilities
  as expanded and its `scopes`, so a second leg naming any other is §4.2's `mismatch`. The first
  leg also answers `terms`, and `replaces` where it replaces one (above; **running**). **a1p** (a6
  and a1r on #285). A terminal's first leg answers `newly: []` too and, in its own field,
  `"signs_in": {"client_id", "name"}`, with `"machine"` beside them where the body gave one, and
  the same `details.signs_in` on its `context.fetch`: the name and the machine are the terminal's
  own claims, escaped and labelled as an agent's name is. Its challenge is bound to the body's
  `client_id`, its `name` and its `machine`, a body that gives none included, so a second leg that
  names another machine, adds one or drops one is §4.2's `mismatch`. **a1p** (v0.7 §AJ).
- **`authorization_id` keys the registration, atomically**: of two concurrent requests naming one
  authorization, at most one registers, as an agent or as a terminal, and every later request
  naming it, on either route, is §3's refusal.
  `identity.grant` records it as `details.authorization_id`, so the consent page's record and the
  container's join; it is **what the caller claimed**, which the container cannot check, never a
  verified fact. Only after the registration is written does egzos.io tell the provider to issue.
- **The agent log serves only what the reader may see now.** It lists the agent's entries for that
  person (`details.for`), and omits every entry that was a refusal — a probe's `context.fetch` with
  `items: []`, a refused act — and every entry whose `subject` the reader's grant does not cover
  **today**. An omitted line leaves no marker and no count, so the log cannot tell a reader what exists
  outside their sight, or whether a probed target existed. The terminal log is the same reader over
  the entries whose `actor` is that person and whose `details.terminal` is that `client_id`
  (`identity.md` §3a), with the same omissions but one: it also serves an entry whose subject is
  the person's own `sub`, a registration serving them or an upload of theirs, so what a terminal did
  to its person's other access shows in its log. An ended terminal's log stays readable to the
  person it served and to an admin. A `node.create`, `node.remove` or `node.keep` line about a
  place that a person removed is served in the agent's log where the reader covers its `scope`
  (**a1p** (v0.7 §AO; #479), and **not running** until its code lands).
- **Ending someone else's access takes the confirm; narrowing your own does not.** Granting and
  registering are gated (§4.2), so ending a grant or a registration that serves another person is
  gated the same way: `DELETE /v1/grants/{sub}` for a `sub` other than the caller's own, and an
  admin's `DELETE /v1/agents/{client_id}?sub=` or `DELETE /v1/terminals/{client_id}?sub=` for a
  registration serving someone else, answer §4.2's first leg and revoke nothing until its second
  leg confirms. The first leg answers `newly: []` and,
  in `"revokes"` (and its `context.fetch`'s `details.revokes`), the grant or registration it ends and
  every registration a grant takes with it; its challenge is bound to the `sub`, or to the pair
  `(client_id, sub)`, so a second leg naming another is `mismatch`. `last_admin` (below) is the
  route's own check: it answers before any leg (§4.2 item 1) and is checked again inside the second
  leg's atomic step. An admin revoking their own grant, or a person revoking a registration that
  serves them, narrows only their own access: it is never gated, answers `{"result": "revoked"}` at
  once, and appends only its `identity.revoke`s. **a1p** (GHSA-c3gg-hwx9-473g). On
  `DELETE /v1/grants/{sub}`, `"revokes"` is `{"grant": {"sub", "name"}, "agents": [{"client_id",
  "name"}], "terminals"?: [{"client_id", "name"}]}`: `agents` always, `[]` where none, and
  `terminals` only where the revoke ends one. **a1p** (#299, running; `tests/api/test_grants.py`,
  `tests/api/test_terminal_routes.py`; an empty `agents` has no test).
- **On `POST /v1/grants`, `POST /v1/agents`, `POST /v1/terminals` and a gated revoke, the button
  also needs a fresh sign-in**, as a first credential does (below): the provider token's `amr`
  within the last 300
  seconds; a stale one concludes `step_up` refused `not_fresh` (§4.2 item 4). **What stays open, on
  the record:** for a person with no credential, where buttons are on, these acts rest on a fresh
  sign-in and the button; a credential of their own, or `confirm.allow_button` at `false`, closes it.
  **a1p** (GHSA-c3gg-hwx9-473g).
- **Revoking the last admin grant, or re-granting it narrower,** answers `409` with
  `{"error":"last_admin"}` and §3's headers, to the admin who asked — a fact about their own
  container — and appends `identity.revoke` (a revoke) or `identity.grant` (a narrowing re-grant)
  with `outcome: refused`, `details.reason: last_admin`, and no `capabilities` or `scopes`: nothing
  changed hands. **a1p** (a1r on #287).
- **Credential registration has two legs.** The first answers `{"result": "register", "challenge",
  "webauthn": <PublicKeyCredentialCreationOptions>, "expires_at"}`, a challenge bound to the caller as
  §4.2's are. It also answers `"confirm": {"challenge", "webauthn"}`: a second challenge, for the
  proof the second leg's `confirm` carries, issued and bound as §4.2's first leg issues one (the act
  `credential.add`). For a person who already has a credential, `webauthn` is the
  `<PublicKeyCredentialRequestOptions>` for the assertion; for a person with none it is `null`, and
  the challenge is the button's. A first leg whose options list the person's credentials to their
  authenticator appends §4.2's first-leg `context.fetch` (`details.read: credentials`), the fresh
  first leg answered after a refusal included; a first leg for a person with no credential appends
  nothing. The second leg carries `{"challenge", "attestation", "confirm"?}`; user verification is
  required. Every proof presented is concluded as §4.2's are, so the button's first enrolment leaves
  its `step_up` too. **decided** (v0.7 §AD: the button is the first enrolment's act, and every add is
  audited; a1r on #290); **a1p**, the legs' shapes. The `<PublicKeyCredentialCreationOptions>`
  above is sent as the WebAuthn Level 3 `PublicKeyCredentialCreationOptionsJSON` (binary members
  base64url without padding) and its `attestation` read as a `RegistrationResponseJSON`; the
  `confirm`'s `webauthn` is §4.2 item 7's form. **a1p** (#374); **running**
  (`tests/api/test_credentials.py`).
  - **A person with a credential adds another only with a biometric proof from an existing one** in
    `confirm`. The button is refused on this route whatever `confirm.allow_button` says, so a stolen
    session cannot add the thief's authenticator, and a fresh sign-in does not stand in for the proof:
    the provider sign-in may be only an email link, and the authenticator is the stronger factor.
    **decided** (v0.7 §AD).
  - **Removing a credential needs a biometric proof too, never the button** — the person's own, from
    any of their credentials, or, for an admin's recovery of another person, the admin's own (an admin
    with none registers one first). A stolen session can therefore neither remove a person's
    credentials to fall back to the button, nor clear them to enrol a first one of its own.
    **decided** (v0.7 §AD).
  - **The first credential** needs, in `confirm`, the button **and a fresh sign-in**: the provider
    token's most recent authentication (its `amr` timestamp) within the last 300 seconds. A token
    lifted from a session that signed in earlier cannot enrol one. **decided** (v0.7 §AD). Where
    `confirm.allow_button` is `false`, the first credential is enrolled only from the owner's own
    surfaces (the lifeboat or the CLI, holding the owner `Token`), which enrol the owner's own
    authenticator: **while buttons are off, a person other than the owner who has no credential
    cannot enrol one, and so cannot perform a confirm-gated act.** That is the cost of the stronger
    setting, taken on purpose: an owner turns buttons off after the people who need the confirm have
    enrolled. **a1p** (a1r on #285). **This door is never the owner's own surface**, and a container
    `Token` carries no sign-in to be fresh: over REST, only a provider sign-in enrols a first
    credential. **decided** (v0.7 §AD; a1r on #290).
  - **What stays open, on the record:** whoever holds a fresh session of a person who has no
    credential yet can enrol the first one. Where that person is an admin, the residual reaches every
    person, since an admin's credential confirms recovery over theirs; `confirm.allow_button` at
    `false` closes it, keeping a first enrolment to the owner's surfaces. **Recovery:** an admin
    removes another person's credentials (`DELETE /v1/credentials/{id}?sub=`) with the admin's own
    biometric proof, never the button, and the owner removes any from the CLI or the lifeboat with the
    owner `Token`, egzos's analogue of GitHub's recovery codes; the person then enrols again.
    **decided** (v0.7 §AD).
  - **Every second leg that concludes is audited**: `step_up` first where a `confirm` proof was
    presented (as §4.2 item 4, refused ones included), then `identity.credential`. An add carries
    `details.op: add` and `outcome: added`, or `refused` with `details.reason` (`attestation`, `stale`,
    `no_proof`, `not_fresh`, `button_refused`); the caller's answer to a refusal is a fresh `register`,
    whatever the reason. A removal carries `details.op: remove` and `outcome: removed`, or `refused`
    with `details.reason` (`stale`, `no_proof`, `button_refused`, `assertion`); the answer to a refusal
    is a fresh `confirm`. **Every removal appends it, on every surface**: the owner's removal from the
    CLI or the lifeboat with the owner `Token` appends `identity.credential` (`op: remove`, `actor` the
    owner) too, since a removal reopens the button for that person. A `sub` the admin does not cover is
    §3's refusal before any leg, and follows §4's rule for a refusal. **decided** (v0.7 §AD), the
    audit of every add and remove; **a1p**, its details.
- **New events**: `identity.grant` and `identity.revoke` (`details.kind`: `user`, `agent` or
  `terminal`), as
  `identity.md` §4 names them, and `identity.credential` (`details.op`: `add` or `remove`; never key
  material). They enter `events.md` §1 with their code (§5).

### 4.4 · Artifact upload

`POST /v1/items` takes text in its body, or an artifact through an upload. **a1p**, the shape;
**decided**, the staging rule as v0.7 §AL amends it, and dedup ([0.3 · 41]; `storage.md` §4).
`egzoscore add` keeps the same pairing (**a1p**, v0.7 §AT (c); #559; **running**): a file it
is given is saved as an `artifact`, and text under a text kind
(`context-item.md` §2); a `--kind` naming the other is refused in one plain line and writes
nothing, as `POST /v1/items` answers that mix with §3's `400`. The
bytes travel to the
container and nowhere else; the container keeps them in its `BlobStore`, which may sit on object
storage (v0.7 §S).

1. **Open.** `POST /v1/uploads` with `{"scope", "name", "mime", "size", "sha256"}` → `{"upload": <id>,
   "expires_at"}`. Needs `remember` on `scope`; shape-validated before any lookup (§3): `name` is 1 to
   255 characters, `mime` a `type/subtype` token of at most 127, both untrusted display data that every
   surface escapes; `size` above the container's upload limit is `400`. The limit is a new key,
   `blobs.upload_max_bytes` (default 104857600, 100 MiB; an `admin` may change it), which enters
   `container.md` §8 and `_types.py` with the code that reads it, as `identity.md` §2's keys do. A
   person holds at most 16 uploads that are open or orphaned (below), **or written as an artifact
   item whose bytes are still staged** (step 3: an agent's written before item 3's keep ran, until a
   person promotes or tombstones it),
   counting the uploads of every agent serving them (`identity.md` §4); a container `Token` counts as
   a person of its own, so each `Token` the owner mints holds its own 16, as before (only the owner
   mints one). A 17th answers `429` with `{"error":"too_many_uploads"}` and §3's headers — a
   fact about what the caller's own person holds. So what a person holds staged, and nobody has
   decided on, is capped at 16 times `blobs.upload_max_bytes`, and a person's decision is what frees a
   slot (v0.7 §Z: asked about, never purged). **decided**, the per-person cap on staged bytes (v0.7
   §AC); **a1p**, the 16 (a6 on #285). A successful open appends nothing: no bytes have moved. A
   refused open — a `scope` the token cannot write to — follows §4's rule and appends `context.fetch`
   with `items: []`.
   **The open reads its place again under its lock** (**a1p**, v0.7 §AT (c); #559; **running**):
   in the atomic step that counts the open and records it, before its counts,
   it finds its `scope` again by its id, and checks again that its caller, its grant read again
   there, covers the place where it then stands (§4.8, "Where a write lands"). Where the place is
   gone or not covered, nothing is recorded and the answer is the refused open above, with its
   `context.fetch`; in §4.7's `egzos_upload_open`, its absent answer. Item 3 still refuses an item
   whose place went after its open.
   `size` is the file's length in bytes, `sha256` the SHA-256 of exactly those bytes as 64
   lowercase hex characters, and `mime` carries no parameters (v0.7 §AL; **a1p**, the wording).
   **A file's name holds no control, line-separator or bidi-control character** (v0.7 §AL;
   **a1p**; running at an upload's open, in `egzos_add_file` and in `egzos_upload_open`): no character of category
   Cc, Zl or Zp and none with the Bidi_Control
   property, on every surface that sets an artifact's `content.filename`: an upload's open, the
   MCP tools, and an item's rename (§4.5, **a1p**, not running), each answering a name that breaks
   it with §3's `400` before any lookup, or `invalid_request` in a tool. A name is display data
   only: no store uses it as a path or a key. Two files in one place do not have the same one
   (below, "Two files in one place do not have the same name"; v0.7 §AT; **running**). A name
   stored before a rule ran stays as it is, and is served as stored, as untrusted display data
   that every surface escapes (above; §4.7's banner).
   **An agent's byteless opens are its own to count** (v0.7 §AL, amending §AC's count for these
   alone: **decided**, the Chief, 2026-11-27, that they hold no slot, at most 4 an agent; **a1p**,
   the rest; running). A `client` principal's upload whose bytes have not arrived holds no
   slot of its person's 16. A `client` principal holds at most 4 such uploads, and a 5th open
   answers `429` with `{"error":"too_many_uploads"}`; since a person holds at most 16 live agent
   registrations (§4.3), their agents hold at most 64, and a client container `Token` holds its
   own 4. Once its bytes are staged, it holds one of its person's 16, as v0.7 §AC counts a
   person's agents, and as an orphan it is its person's to see and discard (below).
   **Its bytes are refused while its person holds 16** (**a1p**, keeping the cap above; running
   on both routes, counted before a byte of the body is read and again under the lock): a
   transfer to it is admitted
   (item 2) only where its person holds fewer than 16, and
   the step that records its staged bytes counts the 16 again, under the lock; a running transfer
   holds no slot, its bytes not having arrived. Where either count finds 16 it answers `429` with
   `{"error":"too_many_uploads"}` and §3's headers, as a 17th open does, stages nothing, and the
   upload stays byteless and may be tried again once a slot frees.
   **An agent's kept bytes are bounded** (v0.7 §AL). The bound is `blobs.agent_kept_max_bytes`
   (default 1073741824, 1 GiB; an `admin` may change it; the key enters `container.md` §8 and
   `_types.py` with the code that reads it). It is counted over the uploads that agent's `Token.id`
   (§6) opened, across every registration that has named it, ended and replaced ones included; a
   client container `Token` counts its own, and a person's uploads count toward none. Each upload
   counts its declared size while it is open or orphaned, and while its item, or a live copy of it,
   is an artifact not tombstoned, not quarantined and not promoted by a person
   (`provenance.approved_by`); and, where that agent's own save replaced its item and sent its
   bytes to the place for deleted bytes, for the 30 days after (below, "Two files in one place
   do not have the same name"; running). A copy adds nothing of its own, and no bytes to the store (§4.1 item
   10); how far copies spread is bounded by the copy route's gate (`organize` on the destination,
   and a person's confirm where the audience widens, §4.2) and by nothing else (**a1p**). Where
   a stored item that may name an agent's addresses cannot be read, every upload it wrote counts
   as still held until it can be: never less than the true count, so an agent under the bound so
   counted keeps saving and one past it is refused as any other (**a1p**; running). An open
   that would pass the bound
   answers `429` with `{"error":"too_many_bytes"}`; an open whose `size` alone passes it is the
   same `400` as one past `upload_max_bytes`. Both caps and the open's record are one atomic step:
   of two concurrent opens that together pass either, at most one is recorded. A person makes room
   by removing or promoting the agent's files (§4). Where no person promoted a removed agent's
   file and nothing else holds its bytes, they go to the place for deleted bytes for 30 days and
   are then deleted for good (`storage.md` §4; **decided**, the Chief, 2026-11-27, v0.7 §AL (6),
   §AN; **a1p**, what holds them and the end; running on sqlite, and on Postgres once the owner's
   schema step has run, for what holds them, the move there and the end, at open and every 12 hours
   while the REST door or the lifeboat runs; not running for the copies no unpurged record names,
   nor for the pass while only the stdio door runs). Once v0.7 §AW runs, so do a removed file's
   bytes where the remover saved it (§4; **not running**). Item
   3's keep runs no earlier than that
   clause's code (the operator's order). **decided**, that an agent's kept bytes have a limit (the
   Chief, 2026-11-26); **a1p**, the numbers, the counting and the answers; running for the bound,
   its count and its two answers, at the route's open, `egzos_upload_open` and `egzos_add_file`:
   counted under the lock with the 4 and the 16, by a fixed number of reads however many uploads
   it counts (`storage.md` §2's `items_naming_any`; where the place's index is not there, one read
   of every artifact).
   The 16 still count the staged items agents wrote before item 3's keep ran. A container behind an
   edge that caps a request's body sets `blobs.upload_max_bytes` at or below that cap.
   **The answer also carries the bytes' address**: `{"upload", "expires_at", "put_url",
   "put_expires_at"}`, item 2a's (**a1p**; running).
2. **Bytes.** `PUT /v1/uploads/{id}` with the raw bytes. The id is bound to the principal that opened
   it and expires after one hour; the container reads at most `size` bytes, writing them under the
   transfer's own name as they arrive, checks length and sha256, and **stages** them
   (`BlobStore.settle`, as it records them) — never `put`, so staging never answers whether the content
   already exists. Each `PUT` on a live id of the caller's own appends **`upload.put`** (`subject` the
   upload, `scope`, `size`, `sha256`, `outcome: staged` or `refused` with `details.reason`: `length`,
   `hash`, `already`, and `too_many_uploads` as item 1 says). A `PUT` naming an unknown, expired
   or another principal's id is §3's refusal and
   appends `context.fetch` with `items: []`. `200` `{"upload": <id>, "sha256"}`; a refused `PUT`
   answers `400` (`invalid_request`), a fact about the caller's own bytes, and a later `PUT` of the
   right bytes may still stage them. A `PUT` that arrives while another transfer to the upload is
   running (by either route) is refused `400` with `details.reason: receiving`, stages nothing, and
   appends `upload.put` (`outcome: refused`, `details.reason: receiving`); while the transfer holds
   the lock (`storage.md` §3.6), the later `PUT` waits for it and, past the bounded wait, answers
   as `StorageBusy` does (v0.7 §AL, §AN; **a1p**; running on this route), appending
   nothing: like every `503` it wrote nothing, the upload stands as it was, and the same bytes
   may be sent again.
   **Each transfer is admitted before a byte of its body is read** (v0.7 §AL; **a1p**; running),
   on both routes, in one atomic step that counts and takes
   its read (on item 2's route
   with its receiving mark; on item 2a's after check 6, its mark already set). Counting this
   transfer, its opener reads 1 body at this door, its person (counted as item 1 counts the 16)
   reads at most 2, and the `client` principals serving that person read at most 1 between them,
   so a person's own transfer always has a read no agent of theirs can take; and item 1's 16 hold
   for a `client` principal's upload. A transfer past a read limit answers `429` with
   `{"error":"too_many_transfers"}` and §3's headers, a fact about the caller's own transfers and
   its person's, stages nothing, clears its mark, leaves the upload's bytes unarrived, and appends
   `upload.put` (`outcome: refused`, `details.reason: too_many_transfers`); one past the 16 does
   the same but answers as item 1 says, with `details.reason: too_many_uploads`. Neither counts
   in any bucket. A transfer's read is its receiving mark once admitted: a mark set at item 2a's
   check 5 is no read until its admission takes one, and an admission counts only admitted marks.
   The read is held while the mark is, and freed when the mark is cleared or lapses. A mark lapses
   at a time written with it: on item 2a's route its cut-off; on this route 1800 seconds after its
   admission, when the transfer is cut off as item 2a's is, staging nothing, with `upload.put`
   (`outcome: refused`, `details.reason: stalled`). A door that sets a mark also writes with it a
   lease at most 60 seconds ahead, which it moves forward every 15 seconds while the transfer is
   its own, never past the cut-off; a mark lapses at its cut-off or at its lease, whichever comes
   first, and a mark written with no lease lapses at its cut-off. A door that cannot move a lease
   forward stops reading that body before the lease lapses, and the transfer is cut off as above. A
   lapsed mark is no read, and no transfer runs under it, whether or not the process that set it
   still runs. A limit the door sets on every body at once is applied only after these, and admits
   more than one person's reads, so no one opener or person fills it.
2a. **The bytes' address** (v0.7 §AL; **a1p**; running: its issue at item 1's open and at
   `POST /v1/uploads/{id}/address`, its redemption with no bearer, its checks, the transfer and
   what follows them, and its issue by the tools, `egzos_upload_open` and `egzos_upload_address`,
   §4.7).
   `put_url` is the URL `<public
   origin>/v1/uploads/<id>?opener=<Token.id>&size=<n>&sha256=<hex>&expires_at=<UTC
   ISO-8601>&sig=<sig>`, to which the caller sends a `PUT`, each value percent-encoded, the origin
   `identity.md` §2's, `expires_at`
   written as §6 writes it, and `sig` an HMAC-SHA256 under §6's container key over `canonical` JSON
   (`events.md` §3) of `{"use": "upload", "upload", "opener", "size", "sha256", "expires_at"}`,
   every value a JSON string: `size` is signed as its decimal string, ASCII digits with no sign,
   space or leading zero (`0` alone excepted), and the parameter is well-formed at check 1 only
   in that one form, so one descriptor has one signed message and no signer reads `size` as a
   number. The
   `use` field is in no `BlobGrant`, so no grant's `sig` verifies as an address and no address's
   as a grant (running in Trust's signing and verification, at `PUT /v1/uploads/{id}`, and at
   the two routes that issue one).
   Where the container names no `identity.origin` and the request came over stdio, or
   §6's key signs nothing, no address is given: `egzos_upload_open` answers as §4.7 says for that
   case, opening nothing (running); `POST /v1/uploads` opens the upload and answers without `put_url` and `put_expires_at`,
   as §6 says (running); and `POST /v1/uploads/{id}/address` is §3's refusal (running).
   - **It is bound** to the upload, to its opener (the `Token.id` that opened it), to the declared
     `size` and `sha256`, and to one use. It lives 900 seconds from its issue, a fixed contract
     value. None is issued for an upload with less than that left.
   - **It is handed only to its opener**: in the answer to its own open, or by
     `POST /v1/uploads/{id}/address` (`egzos_upload_address`). That route takes no body and no
     query. It issues a fresh address, answering `{"upload", "put_url", "put_expires_at"}` and
     appending nothing, only where all of these hold: the upload is the caller's own, live, with 900
     seconds left, and its bytes have not arrived; and the caller still holds `remember` on its
     scope, checked now. Any other case is §3's refusal and §4's probe. An earlier address stays
     good until it is spent or expires.
   - **It is redeemed with no bearer.** A `PUT` to this path that carries no `Authorization` header
     and carries any parameter of the descriptor is read as an address, and check 1 judges it; one
     that carries neither is item 2's route, answered `401` (§2 item 5); one that carries the header
     is item 2's route, where a query parameter is §3's `400`. No other route and no other method
     reads the
     descriptor, `/mcp` included: **it is never a bearer for anything else**. It delivers exactly
     the declared bytes to that one upload. It reads nothing, lists nothing, writes no item and
     discards nothing. Like §6's redemption, §2 reads no bearer on it (§2 items 5 and 7).
   - **The checks, in this order, each taken on arrival:** (1) every parameter is present exactly
     once and well-formed; (2) `sig` verifies, compared in constant time; then §2 item 7's per-token
     bucket for the opener is read, and while it holds the address gets §3's refusal, is not spent
     and appends nothing; (3) `expires_at` has not passed; (4) the address has not been spent, and
     this arrival spends it, whatever the later checks decide, atomically, as §6's check 4 spends a
     grant, in §6's spent records (`storage.md` §3.5); (5) the upload exists and is not discarded,
     its opener is the descriptor's, it is live, its `size` and `sha256` are the descriptor's, its
     bytes have not arrived, and no transfer to it is running, by either route; it is then marked as
     receiving, atomically, until this transfer is staged, refused or cut off; (6) the opener is
     live and still holds `remember` on the upload's scope, checked now, and read once, before the
     bytes, as item 2 reads its caller once, the two routes matching on purpose; as §6's check 5
     reads its token, an agent's registration or a person's grant written since the address's issue
     (its `expires_at` less 900 seconds) is not the one it named, so an opener revoked and granted
     again since is refused here, and may ask for a fresh address for the same upload; one written
     in the issue's own second is the one it named, as that time is kept to the second (**a1p**;
     running);
     (7) the bytes, read only up to `size`, are exactly `size` long and hash to `sha256`. Checks
     1 to 6 refuse with §3's refusal, byte-identical whichever failed: a second use, a late use
     and a forged one answer alike. Check 4's spend, check 5, the admission, the cut-off, a last
     step, or a refusal's count or entry at checks 3 to 6, that waits past the bounded wait answers
     as `StorageBusy` does, appending nothing, since the entry would need the lock that did not
     come free (**a1p**); once check 4 has spent the address it stays spent, and its opener may ask
     for a fresh one; where only a refusal's entry waited, its bucket has already counted it.
     Between checks 6 and 7 the transfer is admitted as item 2 says, its
     answers there being item 2's; an address refused there is spent, and its opener may ask for a
     fresh one. Nothing after check 6 refuses for time but this: a transfer still running 900
     seconds after its address's `expires_at` is cut off, staging nothing, with `upload.put`
     (`outcome: refused`, `details.reason: stalled`, so the audit tells it from a short body; v0.7
     §AN), and its mark is cleared. The upload's own hour is not checked again: the step that
     records the staged bytes, under the lock, re-checks only that the upload is not discarded and
     that the mark is still this transfer's, so an upload whose hour passes during its transfer
     still gets its bytes, and is an orphan (below) if no item is written; on item 2's route that
     step also checks again that its id is live. That step refusing on these is check 5's refusal,
     answered and traced as a refusal at check 5 is (below); refusing on item 1's 16, on either
     route, it answers, appends and counts as an admission past the 16 does (item 2), in no bucket.
     Where the upload held no slot of item 1's 16 before its bytes arrived (a `client`
     principal's, or one whose hour passed with no bytes), that step counts its person's 16 again,
     whoever opened it (**a1p**; running).
     A discard of the upload (below) that reaches the door reading its bytes ends that transfer,
     by either route, at its next part or within a second; one that reaches another door ends it
     at its last step or its cut-off, its read counted until then. That transfer, or one that
     finds the upload discarded at its last step, is refused as check 5 refuses, or on item 2's
     route as a `PUT` naming a discarded id is, its own copy deleted and its mark, which holds its
     read until then, cleared; where its step waits past the bounded wait it answers as
     `StorageBusy` does, appending nothing, and its mark is cleared at a later step (**a1p**;
     running).
     Check 7 refuses with `400` (`invalid_request`), a fact about the bytes the holder sent, and
     leaves the upload's bytes unarrived, so its opener may ask for a fresh address. **Nothing
     staged goes untracked** (v0.7 §Z): where a transfer stages its bytes before the lock is taken,
     on either route, it stages them in `staging/` under a name of its own that no address takes,
     moved to their address in the step that records them; where that step refuses, or the transfer
     ends without reaching it, that copy alone is deleted, appending nothing of its own, since the
     upload is not discarded, and no bytes at the shared address are touched. A copy a crash leaves
     is deleted by the open-time sweep (`storage.md` §3.6, §4) once no live mark names its transfer
     and a minute has passed since its mark's time, so a door whose clock runs a little ahead takes
     no copy from a transfer still writing (**a1p**). Running on both routes, where the copy's
     name is its mark's: a copy no mark names (one
     whose mark was cleared before its delete ran, or a transfer's that set none) is taken once an
     upload's hour has passed since its name, a ULID, was made after its upload was found live,
     when no step can record it (**a1p**).
   - **On success** the bytes are staged as item 2 stages them, the bytes step is spent, and
     `upload.put` (`outcome: staged`) is appended, attributed to the opener. `200` `{"upload",
     "sha256"}` with §3's headers.
   - **Traces.** Where `sig` verifies, a refusal at checks 3 to 6 appends `context.fetch` with
     `items: []`, the failed check in `details`, attributed to the opener, and counts toward its
     per-token bucket, as §6's refused redemption does. Its `ref` is the upload's id. No entry the
     address route appends, `context.fetch` or `upload.put`, carries the address's `sig`, its
     `expires_at` or `put_url`; each names the upload by its id (**a1p**; running). An address
     replayed after its spend is refused at check 4 each time it arrives, appending its
     `context.fetch` and counting in its opener's bucket, as a replayed grant does; once that
     bucket holds, the replay, the opener's own downloads (§6) and the use of its other addresses
     are refused at the bucket's read, appending nothing, until its window closes (§2 item 7); a
     refusal at check 7 appends `upload.put`
     (`outcome: refused`, `details.reason`: `length` or `hash`), as item 2's does, and counts in no
     bucket, as a refusal at its admission does (item 2). A refusal at check 1, or where `sig` does
     not verify, is counted by the `rest` throttle and tallied under `forged` (§2 item 7). **No log
     and no entry keeps an address**: its spent
     record is its
     `sig`'s sha256 and its `expires_at`, and the door writes neither the address nor its query to
     any log. `put_url` is carried only by the answers that hand it out (item 1's open, the
     address route and the tools that mirror them): no error body, no probe's `ref` and no orphan
     row of `GET /v1/pending` carries it (**a1p**; running for the address route's refusals, the
     door's logs, and item 1's open and the address route, which hand it out, and for the tools
     that mirror them).
3. **Item.** `POST /v1/items` with `{"kind": "artifact", "upload": <id>, "scope"?, "key"?, "tags"?}`
   writes the item, `unverified` like every write. The id must be the caller's own, staged, and not yet
   itemised; `scope`, when given, must equal the upload's; otherwise §3's refusal. Bytes and item are two
   separate spends of one id, **each an atomic check-and-mark**: of two concurrent `PUT`s, or two
   concurrent item writes, naming one id, at most one proceeds, and the other is refused as spent. A
   person's artifact is promoted at once (`BlobStore.promote`, `blob.put`). **An agent's is kept at
   once too** (v0.7 §AL): its bytes are promoted with its item, in a place the agent's terms cover,
   which a write needs anyway (`remember` on the scope), the whole container where its person gave
   it that (§4.3), and its upload's record says it was kept (`storage.md` §4). Its item stays
   `unverified`, with any agent write's provenance (`actor`, `principal: client`, `client`, and
   `approved_by` null), and its `item.add` names the person it serves (`details.for`). It is served
   as any unverified item is: to whoever covers the place where the place serves unverified items
   (an inbox, a thread or a project); a place that serves verified items only keeps it and serves it
   to no one, its agent included, until a person promotes it, as for every other write there. A
   person promotes it to verified or removes it as any unverified item. An agent's artifact written
   before the code that keeps it runs stays staged until a person decides on it, and no upgrade
   promotes it. **decided** (the Chief, 2026-11-26: "go with keep"; confirmed 2026-11-27 with its
   consequence put to him, v0.7 §AL (4)), that an approved agent's file is kept and stays the
   agent's and unverified; **a1p**, the rest, and that a client container `Token` the owner minted
   is kept the same way; **running on sqlite, and on Postgres once the owner's schema step has
   run**: until then an agent's stays staged. Events:
   `item.add`, and `blob.put` where promoted.

**Two files in one place do not have the same name** (v0.7 §AT; #559). **decided**, the rule, and
that a taken name offers a replace (the Chief, 2026-12-02); **a1p**, every clause below, the
agent's included. **Running**: the rule, where it is asked and its answer, at item 1's open, at
item 3, in §4.7's `egzos_add_file`, `egzos_upload_open` and `egzos_upload_finish`, and at
`egzoscore add`, which refuses in one plain line; the open's and item 3's `replace` for a person's
save, item 3's `name` and `egzos_upload_finish`'s, `egzoscore add --replace`, which replaces the
file the store names, where it is its caller's to replace; a title's number, wherever a text item
is saved into a place: `POST /v1/items`, `egzos_remember` and `egzoscore add`; the rule on a move
or a copy that lands at once or parks, and at `egzoscore mv` with its `--replace`, and on one that
takes the confirm, with `replace` and a copy's `name` in the body at the door, and on an approve,
on its first leg, before its challenge is concluded and where it is carried out, with its `replace`
(v0.7 §AV); and the hold below, so that no agent's save and no tool replaces a file. **Not
running** until the Chief's word and their code: an agent's replace, so that nothing it replaced is
counted (item 1), and `replace` in a tool's arguments. **Not running** until their code lands: the
rule on an item's rename (§4.5).

- **The same name.** A file's name is its item's `content.filename`. Two names are the same as
  §4 compares the names of two places (v0.7 §AQ (a)); a name is still kept as given.
- **Among the files the caller is shown.** A save is held against the artifacts whose `scope` is
  the place it lands in, live and not quarantined, that `GET /v1/items/{id}` would serve that
  caller (§3); a caller without `fetch` there is shown none. A file the caller is not shown is not
  counted, so that no answer tells of a file its caller could not read, and two files may then
  share a name. Files that shared a name before this rule ran stay as they are. The check is one
  read of the place's files, made in the step it guards.
- **Where it is asked.** At item 1's open, after every refusal the open gives today, so that no
  bytes travel for a name that is taken; and at item 3, in the atomic step that writes the item,
  after every check that step makes today, read under its lock. `egzos_add_file` asks it once,
  in its one step (§4.7). An upload refused at item 3 is not spent: it stays staged, and its
  opener writes its item again with `replace` or under another `name` (below), or discards it.
- **The answer** is `409`, §3's four headers, and `{"error": "name_taken", "replace": <id>}`,
  `replace` being the id of the file that has the name where a save that names it would replace
  it, as the bullets below decide for this caller as things then stand, and `null` otherwise. It
  carries no path, and the id is one its caller can read. The answer appends §4's probe, as a
  refused open does.
- **A replace names the file it replaces; nothing is replaced unasked.** The open's body and
  item 3's take `"replace": <id>`, an item's id; anything else is §3's `400`. It counts only
  where the one file its caller is shown under that name is the item it names and that item is
  its caller's to replace: every other `replace`, an id the caller is not shown and an id that
  is not there included, is answered as a save without one, so the answer never turns on an item
  its caller cannot read. At the open it lets the open past the name's check. At item 3 it
  replaces: in that one atomic step the new item is written, `unverified` like every write, and
  then the named file is removed as `DELETE /v1/items/{id}` removes an item that goes at once (§4:
  its `item.tombstone`, its staged bytes released, an agent's kept file's bytes sent to the place
  for deleted bytes unless the new item has the same bytes); both, or neither. `item.add` carries
  `replaces`, the removed item's id, and that item's `item.tombstone` carries `replaced_by`, the
  new item's id. The new file is a new item with its own id: the removed item's `key`, `tags`,
  trust and version do not pass to it. Where no file the caller is shown has the name, a save
  that says `replace` is a save like any other.
- **Another name at item 3.** Item 3 takes `"name"`, a file's name as item 1 has it (`400`
  otherwise): the item is written under it, and the upload's record keeps it beside the name
  the upload was opened with (`opened_as`), so that what was opened and what was written can be
  told apart. So a save refused at item 3 goes on without its bytes being sent again.
- **A person replaces a file they could remove at once**: an `interactive` principal holding
  `organize` where the file sits, the file neither verified nor promoted by a person (§4). A file
  whose removal takes the confirm is not replaced: its `name_taken` says `"replace": null`, and
  the person removes it, with the confirm, and saves again.
- **Held until the Chief's word** (**a1p**; running). No agent's save replaces a file, and no
  save through §4.7's tools does, until the Chief says "agents may replace" (v0.7 §AT (g)): a
  `client` principal's `name_taken`, and every tool's, says `"replace": null`, and a `replace` a
  `client` principal sends at the routes is answered as a save without one (no tool takes
  `replace` until then, §4.7). The one replace that runs is a person's, at the routes and at
  `egzoscore add`. The two bullets below say what runs once he has said it; if he
  says "agents rename", an agent never replaces.
- **An agent replaces only what its own upload wrote** (**a1p**; **not running** (above); the
  Chief's words of 2026-12-02 on agents saving again under one name, as a newer state of the same
  thing, are why a replace is offered to an agent at all). A `client` principal holding `remember`
  where the file sits replaces a file whose upload's record names it as the opener (its `Token.id`
  and owner, item 1), that is `unverified` and that no person has promoted
  (`provenance.approved_by` null). A copy of it is another item and stays, with its bytes. For
  every other file its `name_taken` says `"replace": null`; so of a file of its own, `null` tells
  an agent that a person promoted it, which its own read of the file tells it too, and nothing
  more. An agent registered again by the same person is the same opener (its `Token.id` is the
  same), so it replaces what its earlier registration's uploads wrote; a container token is its own
  opener, and a new one replaces nothing an older one wrote (**a1p**). This is the one removal an
  agent makes (§4, §4.8), and it is made only inside a save. The bytes of a file an agent's save
  replaced go on counting toward that agent's `blobs.agent_kept_max_bytes` (item 1), each file at
  its declared size, for the 30 days they wait in the place for deleted bytes (`storage.md` §4), so
  that saving again and again takes no more room than the bound gives. The count runs its 30 days
  from the replace whatever becomes of those bytes meanwhile.
- **A tool replaces only what its caller's own upload wrote, whoever calls it.** In §4.7's file
  tools a person's token is held to the agent's rule above and to the person's both: no tool
  removes a file its caller did not save, nor one its caller could not remove at once (**a1p**;
  not running).
- **More than one.** Where two or more files the caller is shown have the name, none is
  replaced, and `replace` is `null`.
- **A move and a copy of a file are held to it** (v0.7 §AV (a) to (e); **a1p**). Each path is
  **not running** until its code lands, and until then lands as it did: a silent move or copy, one
  that parks, and `egzoscore mv` (**running**); a confirmed move or copy, with `replace` and a
  copy's `name` (**running**); the approve's refusal of a taken name where it is carried out,
  at the door, the terminal and the lifeboat (**running**); the approve's `replace`, and its
  check on the first leg and before its challenge is concluded (**running**). A move or a copy
  of an artifact into a place where a file its caller is shown has its name, as above, moves or
  copies nothing. The item moved is never counted against itself, and a move into the place the
  item is already in is not checked at all (files that shared a name before this rule stay, v0.7
  §AT (l)). An artifact without a `content.filename` that is a string is checked against nothing
  (v0.7 §AV (j)). The check is made after every refusal its route gives today (§3's, the gate's,
  `container.md` §6's order) and never before; on a silent pass in the atomic step that moves or
  copies, read under its lock; on a move or copy that parks, in the step that parks it, so no
  proposal is parked that its proposer is shown would meet a taken name; on a confirmed one, on
  the first leg and again in the second leg's step, before its challenge is concluded, so a taken
  name opens and spends no challenge and appends no `step_up`. Every check reads the target place
  and the item by their ids under that lock, the place's coverage read again there, so a place
  that its caller no longer covers answers §3's refusal, never the `409`. The answer is `409`,
  §3's four headers and `{"error": "name_taken", "replace"}` as at a save, and appends §4's probe.
  - `"replace": <id>` in the body counts as at a save, for a person: the one file the caller is
    shown under that name, one they could remove at once. The move or the copy and that file's
    removal are one atomic step: the item is moved, or the copy written, then the file removed as
    `DELETE /v1/items/{id}` removes one that goes at once (its `item.tombstone` carries
    `replaced_by`, the moved item's or the new copy's id; staged bytes released; an agent's kept
    file's bytes sent to the place for deleted bytes unless the moved or new item has the same
    bytes); both, or neither. `item.move` or `item.copy` then carries `replaces`, the removed
    item's id. A copy never replaces its own source: where the file that has the name is the
    source, `replace` is `null` and a `replace` naming it is answered as a copy without one. On a
    move or copy that takes the confirm, a `replace` that counts is named by the first leg,
    `"replaces_file": {"item", "name"}`, the name untrusted display data, and its `context.fetch`
    carries the same as `details.replaces_file`; the challenge is bound to it (§4.2 item 3), so a
    second leg that names another, or none, concludes `mismatch`. The name is checked before the
    challenge is concluded: where the name is still taken and the second leg's `replace` does not
    count, that leg answers the `409` first, and spends nothing (**a1p**, v0.7 §AV; **running**).
  - A copy takes `"name"`, an item's name as §4.5 holds an item's new name (`400` otherwise,
    before any lookup): the copy is written under it, as an artifact's `content.filename`, or a
    text item's `content.auto_title` with `content.title_engine` `person`; the source keeps its
    own. `name` counts only from an `interactive` principal, and only on a copy that lands at once
    or with the confirm: from a `client` principal it is §3's `400`, before any lookup, so a parked
    proposal never carries a name its manifest does not cover (`container.md` §6). On a copy that
    takes the confirm, the first leg names the name the copy will bear, `"copies_as"` (untrusted
    display data; for a text item the title with its number), and its `context.fetch` carries the
    same as `details.copies_as`; the challenge is bound to the body's `name` as given, so a second
    leg with another `name`, or none, concludes `mismatch`, except where the name that leg would
    write is taken by a file: that leg answers the `409` first, as the name is checked before the
    challenge is concluded, and spends nothing (**a1p**, v0.7 §AV; **running**).
    A move takes no `name` (§3's `400`): a move under another name is a rename (§4.5), with its
    own confirm.
  - The rule is held against a mover that holds `organize` and not `remember` too: the files it
    is shown there are counted as for any caller (a caller without `fetch` there is shown none).
  - A `client` principal's move or copy, silent or parked, is held to the rule, and its `replace`
    never counts: its answer says `"replace": null`, and a `replace` it sends is answered as a move
    or copy without one. An agent's one removal is made only inside a save (above). A proposal
    parks no replace for anyone: a person's move that parks (a terminal's) is held to the rule
    with no replace offered.
  - **The approve of a parked move or copy** is held to the rule against the files its approver
    is shown in the proposal's target, as a move by that approver would be, for each item the
    proposal names, after the route's own refusals and after the proposal's own staleness (a
    proposal whose manifest, source or delta changed is answered `stale` as today, its names not
    checked): on the first leg, and in the second leg's step before its challenge is concluded,
    and again where `container.md` §6 carries it out, under the same lock, each item checked just
    before it lands so a second item meets the first. A taken name answers the `409`, opens and
    spends no challenge, and leaves the proposal `open`: its approver removes or renames the file
    that has the name and approves again, or denies it. The approve's body takes `"replace":
    <id>`, counting as a person's does above, and only where the proposal names one item; the
    first leg then names it, `"replaces_file": {"item", "name"}`, the name untrusted display data,
    and its `context.fetch` carries the same as `details.replaces_file`; the challenge is bound to
    it (§4.2 item 3), so a second leg that names another, or none, concludes `mismatch`. The names
    are checked before the challenge is concluded: where a name is still taken and the second
    leg's `replace` does not count, that leg answers the `409` first, and spends nothing (**a1p**,
    v0.7 §AV; **running**).
  - `egzoscore mv` refuses a taken name in one plain line and moves nothing; `--replace` replaces
    the file the store names, where it is its caller's to replace, as `egzoscore add --replace`
    does, on a move that lands at once. On a move that would park, `--replace` is refused before
    anything moves: "this move needs a yes, and a yes here takes no replace: remove the other file
    first, or move it in the app". `egzoscore trust approve` and the lifeboat's approve page,
    which take no `replace`, refuse a taken name as they refuse an act the engine will not carry
    out: nothing moves, the proposal stays open, and the presence layer records the refusal
    (`step_up` `closed`, reason `refused`), with the plain line "a file of that name is already
    there; nothing was moved or copied".
- **A rename of an item is held to it** as §4.5 says (v0.7 §AV (g)).
- **A text item is never refused for its title.** Where the `content.auto_title` a save would
  write is the title of a text item its caller is shown in that place, compared as names are,
  the save writes that title with ` (2)` after it, or with the first number from 2 that leaves
  it free, the title shortened first where the whole would otherwise be longer than a title is
  written. An item a capture puts in a thread of its own (§4.5) is held against nothing, and so
  is a title an engine writes later, and a text item with no title. A text item COPIED into the
  place, by a copy or an approved copy, gets the number in the same way: the copy is a new item,
  as a save's is (v0.7 §AV (f); **a1p**; running for a copy that lands at once,
  takes the confirm or is approved), and `item.copy` then carries
  `auto_title`, the title as written. A text item MOVED into the place keeps its title and is not
  held to it: nothing is renamed by the container (v0.7 §AT (l)). A person's rename of a text
  item gets the number too (§4.5).

**Nothing staged is deleted on a timer, and nothing staged goes untracked** (v0.7 §Z, amending R11's
"30 days cold, then purge"). The place for deleted bytes is not staging, and holds only the bytes
of removed files (`storage.md` §4, v0.7 §AN):

- **An orphan** is an upload whose bytes were staged but which expired before an item was written. It
  is listed in `GET /v1/pending` under `"uploads": [{"upload", "name", "size", "sha256", "scope",
  "opened_at"}]` to its opener, an agent's or a terminal's to the person it serves (an agent reads no
  `GET /v1/pending`, §4), and to an admin; it counts toward the 16, and is removed only by
  `DELETE /v1/uploads/{id}` (its opener, the person an agent or a terminal opener serves, or a person
  with `admin`
  over the whole container), which deletes the staged bytes and appends **`upload.discard`**
  (`opener`, and `bytes_deleted`: false when another live upload or staged item holds the same bytes,
  which then stay). Its opener may discard an open upload the same way, to free its slot before the
  hour is up. **decided** (v0.7 §AC, applying §Z); **a1p**, the cap of 16 and `upload.discard`'s
  details.
- **A staged artifact item past `blobs.staging_retention_days`** appears in `GET /v1/pending` under
  `"staged": [<item>]` — to an interactive principal covering its scope, and **instead of** in `items`,
  never both — until a person promotes it or tombstones it (§4); a tombstone deletes the **staged**
  bytes (never promoted ones: [0.3 · 44] holds) unless another upload or staged item still holds
  them, and its `item.tombstone` entry then carries `details.staged_deleted: <sha256>` where bytes
  were deleted, so the deletion is on the record. A promotion of such an item
  appends `blob.put` (§4's promote row). **decided** (§Z); **a1p** the two event details. When
  the bytes these two clauses delete go, after the act's COMMIT and a re-check that nothing holds
  them, is §4's tombstone bullet and `storage.md` §3.6. **a1p** (#351, running;
  `tests/store/test_uploads.py`).

**Not in this door at v1.0:**
- **Quarantine and config.** No flagship screen #137 cites needs either at v1.0. They stay on the CLI.
- **`[v1.1 · #137 1–7, 9–12]`**: a revision on reads (1); window state and its events (2, 3);
  `return_to` (4); writability per scope (5); a nonzero-delta move inside a window (6); pending
  facets and filters (7); anomaly sentences (9); token reads and their events (10); where coverage is
  computed (11); a quarantine flag per ring (12). A builder adds none of them.

### 4.5 · Renaming an item or a place

**a1p**, every clause of this subsection (v0.7 §AK; #404). "A name's shape", "Renaming a place"
and "A proposal is shown as its ids now stand" are **running**: `PATCH /v1/scopes/{id}` serves
a place's rename and §4.6 names `scopes.rename`. "Renaming an item" is **not running** until its
code lands: until then `PATCH /v1/items/{id}` is §3's refusal, as a path no route declares, and
§4.6 does not name `items.rename`. The `{id}` in each path is an id, never a path tail, so §3's
`ambiguous` never arises on these routes.

**A name's shape.** A place's name, made or renamed on any surface (`NodeService.create` and the
rename, which the door and `egzoscore mk` call), is 1 to 255 Unicode scalar values, kept as
given, with no normalisation, and compared as given except by the rule on two places beside each
other, which compares names as §4 says. It holds no `/` and no `:`, which a path and its
`type:name` labels reserve (`container.md` §2), no character of general category Cc (U+0000 and
U+007F among them), Zl or Zp, and none with the Bidi_Control property. A place's name is never
the one character `*`, which a list of scopes reserves for the whole container (`capabilities.md`
§5; `identity.md` §4). An item's new name is held to an upload `name`'s rule (§4.4 item 1, its
characters included). A name, a place's or an item's, that is not well-formed
Unicode (a lone surrogate) is `400`. Anything else is §3's `400` at the door, before any lookup,
and refused on every other surface. Names given before this stay as they are. Pure capture, when it
names a thread from a title, does three steps in order: it writes each `/` and `:` as `-` and drops
every character of Cc, Zl, Zp or Bidi_Control and every lone surrogate; it keeps the first 40
characters, the length it
keeps today; and where nothing is left, or only `*`, the thread's name falls back to the item's
id. Where a person makes a project or a thread, §4's `POST /v1/scopes` refuses a name a place of
its type beside it already has (v0.7 §AQ, #532; **running**). Threads a capture opens are made
without that check and may share a name (v0.7 §AQ (d)), and other sibling names may repeat; no rule
is added on which type sits under which (v0.7 §AK). A tail naming two places that share a name is
refused as ambiguous (§3).

**Renaming an item: a person's act, as a tombstone is** (§4). `PATCH /v1/items/{id}` with
`{"name", "confirm"?}` → `{"item": <item>}`.

- **Needs** an `interactive` principal holding `organize` and `fetch` where the item sits: the
  answer carries the item as stored, and a name is given by someone who reads what it names. A
  `client` principal gets §3's refusal, and MCP has no tool for it: a person decides on what an
  agent wrote (§4.4), and a name is what the person finds an item by.
- **It sets one field.** An artifact's `content.filename`; a text item's `content.auto_title`, with
  `content.title_engine` set to `person`, so a title a person gave is told from one an engine made
  and no later title pass replaces it (`context-item.md` §3). The bytes, `content.sha256`, `scope`,
  `key`, `tags` and `trust` stay as they were. **The rename moves `lifecycle.version` in the same
  atomic step as its write and its `item.rename`** (`context-item.md` §6), so a confirm on the item
  opened before the rename concludes `mismatch` (§4.2 item 3); `lifecycle.updated_at` moves with
  it. An inbox thread keeps its name when its item is renamed (`container.md` [0.3 · 2]).
- **An item that is not verified and that no person has promoted is renamed at once**, an
  unverified `rule` aside (below). A `confirm` sent with it is ignored and concludes nothing.
- **A verified item, or one a person has promoted (`provenance.approved_by`) whatever its status
  now, an unverified `rule` aside, takes the confirm** (§4.2): renaming curated knowledge goes
  behind a re-authentication, as its tombstone does (§4). The first leg answers `newly: []` and
  names what it renames, `"renames": {"item", "kind", "from", "to"}`, the names untrusted display
  data; its `context.fetch` carries the same as `details.renames`. The challenge is bound to the
  body's `name` and, as on every act on an item, to the item's version, `scope` and
  `trust.status` (§4.2 item 3), so a second leg that names another, or finds the item changed, is
  §4.2's `mismatch`. What a challenge on an item is bound to moves only by an act its own rule
  admits and the chain records, on the item or, for a quarantine, on any item it was derived from
  (`container.md` §5):
  a rename, a promote, a move, a quarantine. A title pass, where one runs, moves the version with
  the title it writes (§4.2 item 3). So any principal whose rule admits such an act, an
  agent holding `organize` among them and a terminal as its person, can keep a person's confirm
  from concluding; each such act is on the chain, revoking that principal ends it, and a
  `mismatch` says nothing of why.
- **One atomic step** holds a second leg's `step_up`, the write, the version's move and its
  `item.rename`, and an item renamed at once is written so, with its `item.rename`, in one atomic
  step too. The step reads the item as it stands under the lock (`storage.md` §3.6) and decides
  there whether it takes the confirm: an item promoted, quarantined, moved or tombstoned since the
  door read it is treated as it then stands, and is never written over. `item.rename` carries
  `kind`, `field` (`filename` or `title`), `from`, the name as it stood, and the new `name`, both
  untrusted display data.
- **A `name` equal to the name the item bears now**, compared as given, changes nothing: after the
  route's own checks pass, the door answers `{"item": <item>}` as it stands, opens no confirm,
  writes nothing, moves no version, and appends one `context.fetch` whose `subject` is the item
  and whose `items` names it, as `GET /v1/items/{id}` does (§4.1 item 3), in place of
  `item.rename`: the answer serves the item, so the entry is a read of it and not a probe's.
- **A taken name** (v0.7 §AV (g); **a1p**; not running). After every refusal above it and never
  before, on the first leg and in the second leg's step before its challenge is concluded, so it
  opens and spends no challenge: an artifact renamed to the name of another file its caller is
  shown in its place, as §4.4 compares them, the item itself never counted, is not renamed, and
  the door answers §4.4's `409` `{"error": "name_taken", "replace"}` with §4's probe. The body
  takes `"replace": <id>`, counting as a person's save's does (§4.4): the rename and that file's
  removal are one atomic step, `item.rename` then carries `replaces` and that file's
  `item.tombstone` `replaced_by`. Where the rename takes the confirm, its first leg's `renames`
  carries `replaces`, the id, and the challenge is bound to it. A text item renamed to the title
  of another text item its caller is shown there gets §4.4's number, and the answer's item shows
  the title as written.
- **Absent, uncovered, tombstoned, quarantined, an unverified `rule` whatever its provenance
  (served only at `GET /v1/pending`), or without `organize` or `fetch`**: §3's refusal and §4's
  probe, the same for each. So is an item `GET /v1/items/{id}` does not serve its caller (§3's
  list), as the grant stands in the step (**a1p**): a name is given by someone who reads what it
  names, and the answer carries the item.

**Renaming a place: the container's admin's act, behind the confirm.** `PATCH /v1/scopes/{id}`
with `{"name", "confirm"?}` → `{"node": <node>}`. The place is a `project` or a `thread`
(`container.md` §1); a node of any other type is not renamed (below).

- **Needs** a person holding a provider token whose grant holds `admin` over the whole container
  (`["*"]`), as §4.3's `GET /v1/grants` needs (a container `Token` gets §3's refusal, as there),
  and `organize` and `fetch` on the node; any such person may, the owner or another admin. The
  door tests the caller before it reads the body, then the body's and the name's shape (`400`),
  then the node. The answer carries the node. After a rename a path names whatever bears the name
  now. The rename
  changes no coverage and no audience, since tokens, grants and registrations hold ids; it changes
  only what a path names. So it is kept to the container's admin, who already decides who may see
  and act on every place, and made a confirmed act the chain records with the old name and the
  new. The name it frees is free, and so is every path that ran through it. Anyone who may make a
  place under a parent by §4's `POST /v1/scopes`, a person or an agent, may make one that bears
  the name, before the rename or after it, and a pure capture names an inbox
  thread from its title; a tail that matches then names that place, without the confirm. A read
  or a write still addressed by the old path then reaches that place and its audience, and a
  grant or a registration asked for by a tail is written over the place the tail names when the
  door resolves it (`identity.md` §4), its first leg naming no place. A move or a copy still
  passes the gate, which names who would newly see the item at the place the path names now
  (§4.2). Nothing here refuses the rest: the door keeps no old name to refuse it by. That is why a
  client keeps ids, and sends an id wherever an act takes the confirm.
- **It takes the confirm** (§4.2). The first leg answers `newly: []` and names what it renames,
  `"renames": {"node", "type", "from", "to"}`, the names untrusted display data; its
  `context.fetch` has the node as `subject` and carries the same as `details.renames`. The
  challenge is bound to the node's id and its name as the first leg read it, and to the body's new
  `name`: a sha256 over the three raw strings as a sorted JSON object, never their compared form
  (§4; **a1p**), so a second leg that finds the node's name changed, or that names another,
  concludes `mismatch` (§4.2 item 3). A name renamed away and back between the legs matches again,
  and the rename concludes as the first leg showed it. A `client` principal never gets the confirm
  (§4.2 item 6), MCP has no tool for it, and a terminal's token concludes no second leg (§4.2 item
  3, `identity.md` §5): the door answers it §3's refusal and §4's probe before either leg (**a1p**,
  running).
- **What a rename changes.** The node's id never changes, and a rename writes the node alone: a
  container `Token`'s `scopes`, and a grant and an agent registration this door writes, hold node
  ids (`capabilities.md` §5, `identity.md` §4). A reference held as a path may stop resolving, or
  may come to name another node that now bears the name; nothing redirects from an old name
  (`container.md` §2). A path names every ancestor of a node, covered or not (`container.md` §2;
  §4.1 item 8), so whoever reads a path beneath a renamed place it does not cover, a principal
  holding `fetch` there, a person or an agent, or a person shown a proposal at `GET /v1/pending`,
  sees the new name in its paths from the moment of the rename: a place's rename shows its new
  name, and so that it was renamed and when, to whoever reads a path beneath it. **decided** (the Chief, 2026-11-26; v0.7 §AK). For a
  principal that reads no path beneath the place, a tail it gives through the old name no longer
  reaches the place and, unless it now matches another place that bears the name (above), gets
  §3's refusal, the same answer as for a place its token no longer covers. It may so learn
  that a name it gave itself no longer names the place, and when; it never learns the new name. A client that keeps a place to act on keeps its id, never its path, and acts on the id
  a path resolved to at once.
- **A proposal is shown as its ids now stand.** A parked proposal keeps the `from_path` and
  `to_path` it was parked with (`container.md` §6), which may hold a name a place no longer bears.
  This door never serves them: `GET /v1/pending` renders both from the proposal's ids as they
  stand when it is served (§4.1's `<proposal>`), an approve's or a deny's first leg carries no
  path (§4.2 item 1), and a proposal is decided on ids. A place's rename is not served without
  this (§4.6).
- **One atomic step** holds the second leg's `step_up`, the node's write (`storage.md` §3.6) and
  its `node.rename`, which carries `type`, `from`, the name as it stood, and the new `name`, both
  untrusted display data.
- **A `name` equal to the name the place bears now**, compared as given, changes nothing: after
  the route's own checks pass, the door answers `{"node": <node>}` as it stands, opens no confirm,
  writes nothing, and appends one `context.fetch` with `items: []` and the node as `subject`, in
  place of `node.rename`.
- **A rename to a name another place of its type beside it already has**, the same name as §4's
  `POST /v1/scopes` reads it, is refused as §4 has that route refuse a taken name,
  after every refusal above it and never before; it opens no confirm, on either leg (**a1p**,
  v0.7 §AQ, #532; **running**).
- **Only a `project` or a `thread` is renamed.** The inbox, the personal root and `global` are
  never renamed, and no other type is renamed in this change (v0.7 §AK). A node of any other type,
  an absent or uncovered node, a `client` principal, and a caller short of what this needs get §3's
  refusal and §4's probe.

### 4.6 · What this door serves

`GET /v1/limits`, to any valid token, a `client` principal's included, and over MCP as
`egzos_limits` (§4.7, **running**) → `{"contract", "features": [<word>], "upload_max_bytes",
"inline_max_bytes", "uploads_held_max", "agent_uploads_held_max"}`, and
`"agent_kept_max_bytes"` and `"file_call_max_bytes"` beside them (**a1p**; running), and
`"agent_places_max"`, `"agent_place_name_max"` and `"agent_item_moves_max"` beside them
(**decided**, v0.7 §AO; not running until its code lands). **a1p**
(v0.7
§AK; #360), **running**, its `features` naming `terminals.machine` and `grants.own` until another
word's code runs.

- `upload_max_bytes` and `inline_max_bytes` are `blobs.upload_max_bytes` and
  `blobs.inline_max_bytes` as they stand (`container.md` §8), and `uploads_held_max` is §4.4's 16:
  facts about the caller's own container and no secret, so a client says "too big" before it opens
  an upload. `agent_uploads_held_max` is §4.4 item 1's 4 (**a1p**, running);
  `agent_kept_max_bytes` is `blobs.agent_kept_max_bytes` as it stands (**a1p**, running), and
  `file_call_max_bytes` §4.7's 131,072 (**a1p**, running). **It is a read of config keys and
  constants, not a config surface**: it sets nothing and serves no other key, and config stays on
  the CLI (§4.4).
- `agent_places_max` is 32, `agent_place_name_max` is 48 and `agent_item_moves_max` is 3 (§4.8;
  **decided**, v0.7 §AO; not running until its code lands).
- `contract` is the contract set's version (`README.md`), `"1.1"` today. `features` names, one word each and in
  no order, what this door serves beyond the set as release 0.2.0 served it: `terminals.machine`
  (§4.3's `machine` line), and §4.5's `items.rename` and `scopes.rename`, each only once its code
  runs, and `items.rename` only where its rename moves `lifecycle.version` in the same step as its
  write (§4.5) and every confirm on an item, an approve of a proposal that names it included, is
  bound to the item's `lifecycle.version`, `scope` and `trust.status` (§4.2 item 3): the route is
  not served without both. `scopes.rename` is named only where `GET /v1/pending` renders a
  proposal's paths from its ids as they stand (§4.5): the route is not served without it, so no
  proposal parked before a rename shows a name a place no longer bears. Both run, so this door
  names `scopes.rename`, and not `items.rename` (**a1p**, running). A client ignores a word it
  does not know.
  `grants.own` (§4.3's `GET /v1/grant`) is named only once its code runs, and only where the door
  runs every rule §4.3 says lands with that read and keeps §4.5's rule on a place's name (v0.7
  §AM): the read is not served without them.
  `files.agent` (v0.7 §AL) is named only once §4.4's address (item 2a), its keeping of an agent's
  artifact (item 3) and its bound on an agent's kept bytes, `storage.md` §4's place for deleted
  bytes, and §4.7's file tools, all run: an agent that finds it can save and read back files of any
  kind, each up to the smaller of `upload_max_bytes` and `agent_kept_max_bytes`, through the MCP
  door (**a1p**, not running).
  `agents.places` (v0.7 §AO) is named only once §4's rule for an agent's grant at
  `POST /v1/scopes` and at `POST /v1/items/{id}/copy` runs: a client that finds it knows an agent
  makes a thread or a project only holding `organize` and `fetch`, and copies nothing (**a1p**, not
  running).
  `scopes.remove` (v0.7 §AO, §AP) is named once `DELETE /v1/scopes/{id}` removes an empty place
  and a place that holds things as §4.8 says, and no write lands in a removed place, and only on
  a store that answers the entry that made a subject (§4.8; on Postgres, once the owner's schema
  step has run): a client that finds it offers the removal of a project or a thread. Where another's access names the place or
  a place under it, the route answers the `409` until §4.8's paragraph of that name runs
  (**a1p**, running).
  `scopes.tree` is named once `GET /v1/scopes?tree=1` answers as §4.1 item 5 says: a client that
  finds it reads every place it covers under a start in one request, and on a door without it
  goes on listing them one place at a time (**a1p**, #518, running).
  `scopes.move` (v0.7 §AS) is named once `POST /v1/scopes/{id}/move` moves a thread as §4.8's
  "Moving a thread" says, every write that lands in a place checks again that its writer covers
  it (§4.8, "Where a write lands"), and `GET /v1/pending` renders a proposal's paths from its ids
  as they stand (§4.5), and only on a store that answers the entry that made a subject (§4.8): a
  client that finds it offers to move a thread into another project (**a1p**, running).
  `files.names` (v0.7 §AT) is named once §4.4's rule on two files of one name runs at an
  upload's open and at its item, the open's and the item's `replace` and the item's `name` with
  it: a client that finds it shows a taken name as one and sends `replace` or another `name`,
  and on a door without it sends neither, which such a door answers `400`. It says nothing of
  §4.7's tools, whose arguments are their own (**a1p**, running).
  `files.names.acts` (v0.7 §AV) is named once §4.4's rule runs on a move, a copy and an approve,
  their `replace` and a copy's `name` with it: a client that finds it sends `replace` or a copy's
  `name` there, and on a door without it sends neither, which such a door answers `400`; a client
  that finds `items.rename` too knows a rename is held to the rule (**a1p**, running).
  `agents.sort` (v0.7 §AO) is named only where `agents.places` and `scopes.remove` are, and only
  once every rule of §4.8 runs: an agent's grant makes places and moves items only as §4.8 says,
  under a `client_id` of `identity.md` §4's form; `<node>` carries `made_by` and `named_by`; an
  item an agent saves carries `lifecycle.sort`; `POST /v1/scopes/{id}/keep` runs; this answer
  carries §4.8's three limits; and §4.7's `egzos_make_place` and `egzos_move` run. An agent that
  finds it can make places and move what it saves, as §4.8 says, and a client offers the choice
  that grants it (**a1p**, not running).
- **A container from before this route answers it with §3's refusal**, and a client reads that as
  none of the words: it offers none of those acts, rather than reading a later `404` on one as a
  refusal of the act.
- Reading it appends one `context.fetch` with `items: []` and `details.read: limits`, as §4.3's
  reads do, its `subject` null as a container-wide `config.set`'s is (`events.md` §1) and its
  `scope` null, as `scope` may be (`events.md` §2): it serves no item or node, but `events.md` §4
  invariant 2 excepts nothing else.

### 4.7 · The MCP tools

The tools both MCP transports serve: over stdio as the client `Token`
the door was started with, at `/mcp` as the bearer the door verified (`identity.md` §7).
**decided** (v0.7 §AL), that the MCP door carries every file a person's other doors carry, that an
approved agent's file is kept at once, and that a file larger than one call goes to a single-use
address; **a1p**, every other clause of this subsection, which the Chief may veto clause by clause.
**Not running**, but for what the table marks running, until the code lands. **Running**, that an
agent saves a file of any kind, each up to the smaller of `upload_max_bytes` and
`agent_kept_max_bytes`, through these tools, where the
door can give an address (§4.4 item 2a); and that it is kept at once (§4.4 item 3), running on
sqlite, and on Postgres once the owner's schema step has run.

**A tool does what one route, or a fixed sequence of routes, does, under the same capabilities,
coverage, validation and refusal; it appends nothing its routes would not, and it may serve less
than its routes, never more, beyond naming a limit `GET /v1/limits` serves.** A tool that would
need a rule of its own is a route first, defined
in §4–§4.6. The token that can call a tool can call its routes.

**Answers, in the running tools' channels** (§3's last paragraph):

- **Not live:** `{"ok": false, "reason": "this token is no longer valid"}`, the same from every
  tool (**running**).
- **Malformed:** the word `invalid_request` in the tool's error result, decided on the arguments
  alone and before any lookup: an argument the tool does not define, as §4.1 refuses a field a row
  does not name (**running** since #421), an argument not of its exact JSON type (an integer is
  never a string, a boolean or a float; **running**, for every tool the door serves), U+0000 or a
  string that is not well-formed Unicode (§3), and each shape §4.1 and §4.4 refuse with `400`, but
  for a size over a limit (below; **running** in `egzos_add_file` and `egzos_upload_open`, and in
  `egzos_upload_finish`, which takes no size).
  `busy`, `internal` as §3 says.
- **Too big:** a file larger than the limit in force answers `{"ok": false, "reason": "too_big",
  "limit": <its §4.6 field>, "max_bytes": <its value>}`; the route's `400` for the same request
  stays as it is. The limit is `file_call_max_bytes` for `egzos_add_file`, where a caller that
  holds a `put_url` uses the upload tools instead; for an open, the smaller of `upload_max_bytes`
  and `agent_kept_max_bytes`, and then the caller tells its person. **running** for
  `egzos_upload_open`, naming the smaller (`upload_max_bytes` where the two are equal), for a
  `client` principal, whose open the bound counts; a person's limit is `upload_max_bytes`, as at
  its route (§4.4 item 1). And for `egzos_add_file`, whose limit in force is (**a1p**) the
  smallest of `file_call_max_bytes`, `upload_max_bytes` and, for a `client` principal,
  `agent_kept_max_bytes`, naming the smallest, so it serves no file its route's open refuses.
- **§3's refusal.** A read answers its empty result, as `egzos_fetch` does, so a refused read and an
  empty one are one answer. A write answers `{"ok": false, "reason": "scope not found"}`, and a tool
  that takes an `upload` answers `{"ok": false, "reason": "upload not found"}`, each one answer for
  every case §3 lists, a missing capability included. Either appends §4's probe, a `context.fetch`
  with `items: []`. `egzos_remember`'s running texts for a missing `remember` and an unknown `kind`
  stand as they run until #155 brings them into line with §3. **running**, a write's, in
  `egzos_add_file` and `egzos_upload_open`, and `upload not found` in `egzos_upload_address`,
  `egzos_upload_finish` and `egzos_upload_discard`, each appending the probe its route appends.
- **Ambiguous:** a read carries `"ambiguous": [<path>]` beside its empty result, as `egzos_fetch`
  does; a write answers `{"ok": false, "reason": "ambiguous", "matches": [<path>]}`; only to a
  principal holding `fetch`, and to any other §3's refusal (§3); **running**, a write's, in
  `egzos_add_file`, `egzos_upload_open` and `egzos_upload_finish`.
- **A fact about the caller's own:** where a route answers `429`, the tool answers `{"ok": false,
  "reason": <the route's error word>}`: `too_many_uploads`, `too_many_bytes` (§4.4).
  **running** for `egzos_add_file`'s and `egzos_upload_open`'s `too_many_uploads` and
  `too_many_bytes`.

**Every string an item, a file or a node holds is untrusted data.** `egzos_fetch` and `egzos_get`
open with the data banner (**running**), `egzos_inbox` with its titles banner (**running**), and
`egzos_places` carries none, its names keys of each `<node>` (**running**). An item's body or
`inline` text sits inside the response's fence; titles, tags, file names, types and place names
are keys of the block beside it (**running** in `egzos_fetch` and `egzos_get`).
Every tool's answer, and every answer the door writes at the protocol's level, is JSON text in
which every character of general category Cc, Cf, Zl or Zp, every lone surrogate, and every
character with Unicode's Default_Ignorable_Code_Point property is written as its JSON escape (a
character beyond the Basic Multilingual Plane as its UTF-16 pair), except four kept as
themselves: U+200C and U+200D, which Persian and other Arabic-script text, Indic scripts and
emoji sequences need, and U+FE0E and U+FE0F, the text and emoji presentation selectors; the text
reads back to exactly the same values (**a1p**, **running**).

| tool | arguments | result | mirrors | events |
|---|---|---|---|---|
| `egzos_fetch` | `scope?`, `query?`, `kinds?` | `{"banner", "fence", "scope", "chain", "items": [<block>]}` | `GET /v1/fetch`, minting no grant | `context.fetch` |
| `egzos_remember` | `text`, `kind?`, `scope?`, `key?`, `tags?` | `{"ok": true, "id", "status", "auto_title", "scope"}` | `POST /v1/items` (text) | `item.add`; `context.fetch` on a refusal |
| `egzos_inbox` | — | `{"banner", "items": [{"id", "kind", "trust", "thread", "auto_title"}]}` | `GET /v1/inbox` | `context.fetch` |
| `egzos_places` | `under?` | `{"nodes": [<node>]}` | `GET /v1/scopes` (§4.1 item 5) | `context.fetch` |
| `egzos_limits` | — | `GET /v1/limits`' answer (§4.6) | `GET /v1/limits` | `context.fetch` (`read: limits`) |
| `egzos_get` | `id` | `{"banner", "fence", "items": [<block>]}`, one block | `GET /v1/items/{id}` | `context.fetch`; `blob.grant` per §6 |
| `egzos_add_file` | `scope`, `name`, `mime?`, `content_base64`, `sha256?`, `key?`, `tags?`, `replace?` (§4.4; not running) | `{"ok": true, "id", "status", "scope", "name", "size", "sha256"}` | §4.4's open, bytes and item, as one step | `upload.put`, `blob.put`, `item.add`; where it replaces a file of its name (§4.4; not running), then that file's `item.tombstone`, and `blob.delete` where §4 says; `context.fetch` on a refusal |
| `egzos_upload_open` | `scope`, `name`, `mime`, `size`, `sha256`, `replace?` (§4.4; not running) | `{"ok": true, "upload", "expires_at", "put_url", "put_expires_at"}` | `POST /v1/uploads` | none; `context.fetch` on a refusal |
| `egzos_upload_address` | `upload` | `{"ok": true, "upload", "put_url", "put_expires_at"}` | `POST /v1/uploads/{id}/address` | none; `context.fetch` on a refusal |
| `egzos_upload_finish` | `upload`, `scope?`, `key?`, `tags?`, `name?` (§4.4; running) and `replace?` (§4.4; not running) | `{"ok": true, "id", "status", "scope", "name", "size", "sha256"}` | `POST /v1/items` (`kind: artifact`) | `blob.put`, `item.add`; where it replaces a file of its name (§4.4; not running), then that file's `item.tombstone`, and `blob.delete` where §4 says; `context.fetch` on a refusal |
| `egzos_upload_discard` | `upload` | `{"ok": true}` | `DELETE /v1/uploads/{id}` | `upload.discard`; `context.fetch` on a refusal |
| `egzos_make_place` | `name`, `kind`, `under?` | `{"ok": true, "place": <node>}` | `POST /v1/scopes`, for a thread or a project | `node.create`; `context.fetch` on a refusal |
| `egzos_move` | `item`, `to` | `{"ok": true, "result": "moved", "item": {"id", "scope"}}` | `POST /v1/items/{id}/move`, never parking a proposal | `item.move` with `gate.pass.silent`; `context.fetch` where it moves nothing, and on a refusal |

`egzos_make_place` answers `{"ok": false, "reason": "name_taken", "place": <id>}`,
`{"ok": false, "reason": "name_too_close"}` and `{"ok": false, "reason": "too_many_places"}` as its
route's `409`s and `429`. Each of the two serves an agent's grant alone and answers every other
token with §3's refusal; `egzos_move` serves less than its route: where the route would park a
proposal, it answers §3's refusal. Each tool's description states §4.8's rules from the limits in
force when the list is served. `egzos_places` serves `made_by` and `named_by` in each `<node>` as
§4.1 says. **decided** (v0.7 §AO; #479), and **not running** until their code lands.

The first eleven are **running**; `egzos_make_place` and `egzos_move` are **decided** (v0.7 §AO)
and **not running** until their code lands. When `egzos_move` runs, a taken name answers
`{"ok": false, "reason": "name_taken", "replace": null}`, its route's `409` (§4.4; v0.7 §AV (d));
it takes no `replace` (**a1p**, not running).
Where a file is saved in a place that serves verified items only
(§4.4 item 3), `egzos_add_file`'s and `egzos_upload_finish`'s answers carry `"served": false`
beside `status` (**running** for `egzos_add_file`; for `egzos_upload_finish`, running on sqlite,
and on Postgres once the owner's schema step has run).
**Each file tool's description says**, in the code's words, with the limits in force when the tool
list is served: `scope` is named as for `egzos_remember`; `size` is the file's length in bytes and
`sha256` its SHA-256 as 64 lowercase hex characters; `mime` takes no parameters; `content_base64`
is the file's raw bytes in standard base64 with padding, on one line, with no `data:` prefix; a
caller whose code can reach the container sends every file through the upload tools; the bytes go
as the whole body of one `PUT` to `put_url`, sent as they are, with no `Authorization` header and
any `Content-Type`, before `put_expires_at`; the file is saved only by `egzos_upload_finish`,
before `expires_at`; a `404` from `put_url` means one call to `egzos_upload_address` for a fresh
address, or to `egzos_upload_finish` where that answers `upload not found`, and a wait before
trying again; a `400` means the bytes did not match `size` or `sha256`; `too_big` from an open
means no tool saves that file, and the caller tells its person the size and the limit;
`too_many_uploads` means finish or discard its own uploads; a `429` from `put_url` means a fresh
address after a wait, once its own or its person's other transfers end (`too_many_transfers`) or
its person frees a slot (`too_many_uploads`); `too_many_bytes` means its person makes room by
removing or promoting its files; `egzos_get` returns a text file up to
`inline_max_bytes` whose bytes are UTF-8 (#407) in `content`, with no `download`, and a
`download.url` is fetched once by the
caller's own code with no bearer; a file answered `"served": false` is kept, waits for its person
and is served back once its person promotes it; and whether an agent's file is kept at once on this
container or waits for its person. The tools that hand out `put_url` also say that it
is good once, for 900 seconds, at this container only, and is never shown or sent anywhere else:
their answer is the one place it reaches a model's context. **running**, every fact (`"served":
false`'s and whether a file is kept, running on sqlite, and on Postgres once the owner's schema
step has run), each in the descriptions of the served tools it
concerns, rendered from the limits as they stand each time the list is served (**a1p**).

- **`<block>`** is `egzos_fetch`'s running item block, `{"id", "kind", "key", "layer", "trust",
  "shadowed_by", "auto_title", "tags", "content"}`, `content` the fenced body or `inline` text, and
  `trust` the item's `trust.status`, with `"by"` beside it, the item's `provenance.actor`, so an
  agent's file is told from its person's. **For an artifact it also names the file**: `"name"` (its
  `content.filename`), `"mime"`, `"size"` and `"sha256"`, read from the item as stored. **a1p**,
  **running**, `"by"` and the file keys. Two people's registrations of one client show the same
  `"by"`; the entry that wrote the item names the person (§4.4 item 3).
- **`egzos_fetch` mints no grant**, at any scope: a fetch names files and carries no address for
  their bytes. **running**, that it mints none.
- **`egzos_limits`** is `GET /v1/limits`, its answer and its read, for a caller that cannot reach
  the route (**running**).
- **`egzos_get(id)`** is `GET /v1/items/{id}`: `fetch` on the item's scope and the route's serving
  check (an `interactive` principal holding `curate` is shown every covered item but quarantined
  ones and unverified rules, as `GET /v1/items/{id}` shows it, **running**), one block whose `layer`
  is its own node and `shadowed_by` `null`, one `context.fetch`. For an artifact whose bytes do not
  ride `inline`, it asks Trust for §6's grant and, where Trust mints one, carries `"download":
  {"url", "expires_at"}` beside the block, `url` being `grant_url` written on the container's
  public origin (`identity.md` §2). Where the container names no `identity.origin` and the call
  came over stdio, it asks for no grant and carries no `download`. Its banner adds that the
  address is good once, for five minutes, at this container only, to be fetched by the caller's
  own code and never shown or sent anywhere else. Refused, it answers `{"banner", "items": []}`.
  **running**.
- **`egzos_places`** is §4.1 item 5's read, **running** (#415).
- **`egzos_add_file`** writes a file small enough to ride in the call's own arguments: §4.4's open,
  bytes and item **as one step**, with every check of each, in the routes' order:
  1. The shapes, before any lookup: `name` and `mime` as §4.4 item 1 has them, a `mime` left out
     read as `application/octet-stream`; `content_base64` standard base64 (RFC 4648 §4), padded,
     with no line break or prefix, of at most 174,764 characters, checked before it is decoded,
     that decodes to at most
     131,072 bytes (`file_call_max_bytes`, §4.6), longer being `too_big`; `sha256`, where given, as
     §4.4 item 1 has it; `key` and `tags` as `POST /v1/items` takes them. The same bound holds on
     both transports; at `/mcp` it leaves room for the call inside the 262,144 bytes the door reads
     of a request.
  2. `remember` on `scope`, which is required, as at `POST /v1/uploads`; otherwise the write's
     §3 answer. A place the caller's terms do not cover is refused, never held.
  3. §4.4 item 1's caps, counted as the route counts them, and, until item 3's keep runs, a
     `client` principal's file among its person's 16 at once, its item staged, since its bytes
     arrive with the call (§4.4 item 1); once keep runs, the file holds no slot. The call reads no
     upload body at the door, so it takes no read (§4.4 item 2).
  4. The container computes `size` and `sha256` from the decoded bytes; where the caller gave
     `sha256`, the bytes must hash to it, otherwise `invalid_request` and nothing is written. The
     upload record, the item and their entries commit together in the container's database or not
     at all, and the bytes are promoted in that block, as `storage.md` §3.6 runs every `promote`'s
     copy, their staged copy deleted only once it commits: a call that fails leaves no
     upload, no slot taken and no entry but §4's probe, and discards the bytes it staged, as an
     upload's discard does, so nothing it staged goes untracked (v0.7 §Z); a copy in the promoted
     store that a failed commit leaves names no item and is never served (`storage.md` §3.6), and
     is deleted after the failed block, in a short block of its own that first re-checks, under the
     lock, that nothing holds the address, as §3.6 deletes a `promote`'s staged copy; "holds" as
     `storage.md` §4 has it for an address in `sha256/` (**a1p**; running on sqlite, and on
     Postgres once the owner's schema step has run; until then, a removed item whose provenance
     names a `client` principal and that no person promoted holds nothing). A crash, or a short block that
     does not run, leaves the copy where it is, naming no item and never served, as a failed
     COMMIT's copy is, and no sweep deletes it (**a1p**).

  `scope` in the answer is answered as `egzos_remember` answers it: the resolved path to a
  principal holding `fetch`, the caller's own argument otherwise (§4.1 item 8). A caller whose own
  code can reach the container's public origin sends every file through the upload tools.
  **running**, `egzos_add_file` as these four steps and this paragraph have it, the slot a kept file
  does not hold included (running on sqlite, and on Postgres once the owner's schema step has run).
- **`egzos_upload_open`, `egzos_upload_finish` and `egzos_upload_discard`** are §4.4's open, item
  and discard for a file of any kind up to `blobs.upload_max_bytes`, under the routes' checks and
  answers, each taking only the caller's own upload. **`egzos_upload_address`** asks for a fresh
  address (§4.4 item 2a). The bytes never travel through a tool: the caller's own code sends them
  to `put_url`, which the door redeems with no bearer (§4.4 item 2a). Where no address can be
  given (§4.4 item 2a), `egzos_upload_open` opens nothing: for a file within `file_call_max_bytes`
  it answers `{"ok": false, "reason": "use_add_file"}`, and for a larger one `too_big` with
  `file_call_max_bytes`, so the caller tells its person. An open that answers `"ok": true` with no
  `put_url`, the store being busy while its address was signed (§3), is an open upload whose
  address the caller asks for with `egzos_upload_address`. After a transfer whose answer did not
  arrive, the caller calls `egzos_upload_finish` first: it succeeds where the bytes arrived and the
  upload is still live; an upload that ran out meanwhile is an orphan its person sees (§4.4).
  `finish`'s `scope` is answered as `egzos_add_file`'s is. **running**; until item 3's keep
  runs, an agent's finished file stays staged, holding a slot of its person's 16 until a person
  decides on it (§4.4 items 1 and 3); a person's discard of an orphan its agent opened stays the
  route's. Where `POST /v1/items` refuses an upload already written, `egzos_upload_finish` asked
  again by its opener for its own live upload whose item was written, under the first finish's
  checks, answers `{"ok": true, "again": true, "id", "scope", "name", "size", "sha256"}` from the
  upload's record alone (its recorded place, named by the first answer's rule), with no `status`
  and no `served`, which say how the file stood when it was saved, writing nothing and appending
  the probe the route appends; its description says to ask again within the upload's hour after
  a finish whose answer did not arrive, and what the answer leaves out (**a1p**; **running**).

**What stays out:**

- **No human-only act has a tool**: promote, approve, deny, tombstone, a rename, a grant or a
  registration, a confirm (`identity.md` §7). **running**. A file tool's `replace` (below;
  §4.4; not running while held) removes one file its caller's own upload wrote, inside its
  save, as §4.4 says: no tool tombstones what its caller did not save.
- **`replace`, `name` and `name_taken`** (v0.7 §AT; **a1p**; **running**, the answer to a taken
  name and its probe, `name` and what the descriptions say of a taken name; **not running** until
  the Chief's word and its code (§4.4), `replace` and what they say of it). `egzos_add_file`, `egzos_upload_open` and
  `egzos_upload_finish` take `replace`, an item's id, and `egzos_upload_finish` takes `name`, as
  their routes do (§4.4); they answer a taken name
  `{"ok": false, "reason": "name_taken", "replace": <id>}`, `null` where no replace is the
  caller's, appending the probe their routes append. A tool replaces only a file its caller's own
  upload wrote, whoever calls it (§4.4). Each one's description says that two files in one place do
  not share a name; that `name_taken` means saving under another name, or, where `replace` is an
  id, calling again with that `replace`, which removes that file and saves this one in its place;
  that only a file the caller saved itself, that nobody has promoted, is replaced; and that the
  file saved is a new item with a new `id`. `replace` is an item's id of 1 to 64 characters, and
  `name` a file's name as §4.4 item 1 has it, each read with the call's other shapes before any
  lookup, anything else `invalid_request`; a `null` is the argument left out, as for every argument
  a tool takes as optional, though the route answers a `null` `replace` with `400` (**a1p**).
  `replace` at `egzos_upload_open` lets the open past the name's check and removes nothing: the
  file is replaced only by `egzos_upload_finish` called with the same `replace`, as at the routes.
  With `name`, `replace` is held against that name, so a `replace` naming a file of another name is
  a save without one, as at item 3. The removal is decided at item 3, by the door that writes the
  item, whichever door opened the upload. `egzos_upload_finish` asked again for an upload already
  written answers as above, whatever its `replace` and `name` say, and removes and renames nothing
  (**a1p**). Each description also says that what the caller's own save replaced counts toward its
  `agent_kept_max_bytes` for 30 days (§4.4) (**a1p**; not running).
- **One tool makes a place, and only as §4.8 says.** `egzos_make_place` makes a thread or a
  project for an agent's grant that holds `organize` and `fetch`, within its bound, under the
  agent's name rule, marked as the agent's own; the person keeps or removes it with
  `POST /v1/scopes/{id}/keep` and `DELETE /v1/scopes/{id}`. No tool moves, renames, keeps or
  removes a place. **decided** (v0.7 §AO; #479), and **not running** until its code lands; until
  then no tool makes a place.
- **No tool fetches an address a caller chose.** The container never fetches a URL on a caller's
  behalf; the bytes arrive in the call or at this door. **running**, that no tool takes an
  address.

### 4.8 · What an agent sorts

**An agent's grant** is the token an agent's provider token becomes (`identity.md` §4): principal
`client`, owner `agent:<client_id>`, acting for the person whose registration it is. A person's
token, at a browser or at a terminal, and every container token are not an agent's grant, and
the rules of this section leave them as they are. **a1p** (v0.7 §AO; #479).

**An agent sorts only what it saved, and only where it was given.** An agent's grant that holds
`organize` and `fetch` makes threads and projects under the places it covers, and moves the items
it saved between them. It removes nothing, renames nothing, and copies nothing. **decided** (v0.7
§AO; #479), and **not running** until its code lands. One removal is an agent's, whatever its
grant holds beside `remember`: of a file its own upload wrote, inside a save that replaces it
(§4.4; **a1p**, v0.7 §AT (g); **not running** until its code lands).

**Where it makes a place.** A thread is made only in a project; a project only in a project or in
the personal root. An agent's grant makes no place in the inbox, in a thread, or of a type above
project, and no place inside a place an agent made that is itself inside a place an agent made.
**a1p**, and **not running** until its code lands.

**How many.** An agent's grant holds at most `agent_places_max` places it made for one person that
stand and carry its `made_by`. One more answers `429` with `{"error": "too_many_places"}` and §3's
headers, as does a place the nesting rule refuses: one answer for both, so that it tells nothing of
who made the places above. The places it counts are those it made at `POST /v1/scopes` or
with §4.7's `egzos_make_place`. **decided**, and **not running** until its code lands.

**An agent's place name.** A place an agent's grant makes is named with 1 to
`agent_place_name_max` characters from `A`-`Z`, `a`-`z`, `0`-`9`, the space, and
`- _ . , ( ) & ' +`. It begins with a letter or a digit, and ends with a letter or a digit, or
with `)` where a `(` stands before it; it holds no two spaces together, and it is not 26 characters
that read as a place's id. Any other name is §3's `400`, decided before any lookup. **decided**,
and **not running** until its code lands.

**The fold.** Two names are the same name where their folds are equal. A name's fold is made in
this order: a run of characters that are not letters or digits, standing between two digits,
becomes one `.`, and every other character that is not a letter or a digit is dropped; each `I`
becomes `l`; every letter is set in lower case; then each `0` becomes `o`, each `1` becomes `l`,
each `m` becomes `rn`, each `w` becomes `vv` and each `d` becomes `cl`. Letters and digits are
those of `A`-`Z`, `a`-`z` and `0`-`9` only, so a name of any other characters folds by the same
steps. **a1p**, and **not running** until its code lands.

**Names that stand.** A name equal, letter case aside, to the name of a live place directly beside
it answers `409` with `{"error": "name_taken", "node": <id>}`, that place's id. A name whose fold
equals the fold of such a place's name, and that is not equal to it, answers `409` with
`{"error": "name_too_close"}`. A name is §3's `400` where its fold, or the fold of the name with its
leading and trailing runs of digits, spaces and marks dropped, equals the fold of any of `inbox`, `global`,
`home`, `root`, `trash`, `deleted`, `egzos`, `admin`, `owner`, `you`, `verified`, `unverified`,
`agent`, `new`, `here`, `more`, `itself`, `next page`, `private`, `personal`, `only you`,
`only me`, `secret`, `shared` or `self`, written in lower case, with a capital first letter, or in
capitals; or where its fold holds the fold of `by you` or of `egzos`. **a1p**, and **not running**
until its code lands.

**The order of checks** at `POST /v1/scopes` for an agent's grant: the body and the name's shape
(`400`); the parent found and covered, `organize` and `fetch` held, and the kind and the parent's
kind allowed (§3's refusal, with its probe); then, under the write lock in which the place is
written, the grant read again and held to the same test, the parent found again by its id, its
kind, the name against its siblings (`409`), and the bound and the nesting (`429`). Neither `name_taken`, `name_too_close` nor `too_many_places`
answers about a parent the caller does not cover. **a1p**, and **not running** until its code
lands.

**The maker.** A place an agent's grant makes records `made_by` and `named_by`, its
`agent:<client_id>`, and `made_for`, the person it acts for, which is never served. A thread a
capture opens for an agent's grant (`container.md` §2) records them too; its name is the capture
name with every character outside the alphabet above dropped, trimmed to its first and last
letter or digit, with no two spaces together, kept to its first 40 characters, and the item's id
where nothing is left. **decided**, and **not running** until its code lands.

**What it saves is marked as its own.** An item an agent's grant holding `organize` saves carries
`lifecycle.sort` (`context-item.md` §6), naming that agent, the person it acts for, and the place
it was saved in. That agent's move of it for that person counts it up. Any other write to the
item, by anyone through any door, ends it for good: a person's move, a promote, a quarantine,
removing it, a rename, bringing it back once removed. An item saved by a grant without
`organize`, or before the container ran this rule, carries none. **decided**, and **not running**
until its code lands.

**What it moves.** An agent's grant moves an item only where the item's `lifecycle.sort` names that
agent and the person it acts for, that agent has moved it fewer than `agent_item_moves_max`
times, the item is unverified, and its `provenance.approved_by` and `provenance.derived_from` are
null; and only into an inbox, a thread or a project, never into a thread inside the inbox. The
door decides this again, with the grant and the audience read again, under the write lock in
which the move lands. Any other move by an agent's grant is §3's refusal, with its probe. A move by
an agent's grant that would widen the audience is §3's refusal and parks no proposal. A call by an
agent's grant that names the place the item is already in answers `moved`, moves nothing, counts
no move against `agent_item_moves_max`, leaves `lifecycle.sort` as it is, and appends
`context.fetch`, as a read of the item does; nothing moved, so it appends no `item.move` and no
gate entry. **decided**, and
**not running** until its code lands.

**Where a write lands.** Every write that lands an item or a place in a place (a move, a copy, a
confirmed move, an approved proposal, a save, an upload's finish, a place made) finds that place
again, by its id, under the write lock in which it lands, and lands nothing where the place is
gone. **a1p**, **running**. Such a write also checks again, in that step, that its writer still
covers the place where it then stands, and lands nothing where it does not: a save or an upload's
finish into a thread that moved meanwhile lands only where its writer covers the thread under its
new parent, and is otherwise §3's refusal (v0.7 §AS). **a1p**, **running**. An upload's open lands
nothing, and reads its place the same way, under the lock in which it records the upload (§4.4
item 1; **a1p**, v0.7 §AT (c); **running**).

**Removing a place.** A person removes a project or a thread with `DELETE /v1/scopes/{id}`: an
empty one at once, as v0.7 §AO has it; and one that holds things with what it holds, after a
notice of the counts and the person's yes, never where it holds another person's things (the
Chief, v0.7 §AP). **decided**; the removal of an empty place, the places never removed and
the removal of a place that holds things **run**, the last where no other's access names it or a
place under it ("Removing a place another's access names" is **not running**, and such a place
answers the `409` below to every caller who covers it until its code lands), and only where the
store answers the entry that made a subject (`storage.md` §3.8): on sqlite, and on Postgres once
the owner's schema step has run. On a store that does not, every place that holds things answers
the `409`, and `scopes.remove` is not named (§4.6). Every mark in this file, in `container.md` §2
and in `events.md` §1 that says the removal of a place that holds things runs is read with these
two conditions. The rest of this paragraph binds that ruling; where a clause is the operator's
and not the Chief's it is marked **a1p**.

Whose a place or an item is (**a1p**). Who made a place is read from its `node.create` entry
(`events.md` §1): its actor, where that is a person. A place an agent made for a person, the
person in that entry's `details.for`, counts as made by that person (put to the Chief on
2026-11-29; not yet answered). An item is the caller's where the entry that made it, its
`item.add` or, for a copy, its `item.copy`, names the caller as its actor or in its
`details.for`. So what a person's own terminals and agents made or saved counts as that person's.
A place or an item whose entry names no person, the container's own `self` included, or whose
entry cannot be read, has no maker here: it is not the caller's, and it stops a removal as
another person's does.

- **An empty place goes at once, and only an empty one** (v0.7 §AO; **decided**): no live item is
  in it; no live place is under it; no held or orphaned upload names it; no open proposal names
  it; and no artifact removed from it has its bytes in the place for deleted bytes within their 30
  days (`storage.md` §4; once v0.7 §AW runs that counts a file a person saved and removed from it
  within 30 days too, so such a place takes the confirm; **a1p**, not running; his words "empty
  means no live files" would let a place whose only things are removed files go at once). It
  answers `{"result": "removed"}` and appends `node.remove` (**running**).
- **A place that is not empty holds things, and goes for the person who made it, with the
  confirm** (§4.2; **decided**). The first request removes nothing. Its first
  leg answers `newly: []` and names what would go, `"removes": {"node", "type", "name", "places",
  "items"}`: how many live places are under it and how many live items are in it and under it,
  every one the second leg would remove; its `context.fetch` carries the same as
  `details.removes`. The second leg, with the confirm, removes the place, every place under it and
  every item in them, in one atomic step, or nothing. A `removes` is answered only once the rules
  under which a place is never removed (below) have passed: every place and item it counts is the
  caller's and one the caller can read, and there is no other in the place or under it.
- **The route's own checks come first on each leg** (§4.2 item 1; **a1p**). On the second leg
  they, the challenge's checks and the removal are one atomic step under the write lock (§4.2
  item 3): nothing is read between them, and the removal relies on nothing read outside that
  step. The first leg reads what it counts without the write lock, taking it only to append its
  `context.fetch` and issue its challenge; nothing is decided on that read, since the second leg
  reads it all again (**a1p**). Where the rules under which a place is never removed
  refuse it, a second leg answers the `409` as a first leg does: no proof concludes and its
  challenge is not spent. Where they pass and what the first leg found
  no longer holds (an item, a place or another's access added, removed or moved since), the second
  leg concludes `mismatch` (§4.2 item 4) and removes nothing; its answer is §4.2 item 4's, a fresh
  challenge and the `removes` as it now stands. A terminal's token may ask both legs; it concludes
  none (§4.2 item 3), and the act is finished in a browser.
- **Each item goes as `DELETE /v1/items/{id}` removes one** (§4; **decided**), with its
  `item.tombstone`, its staged bytes released and an agent's kept file's bytes put in the place
  for deleted bytes with `blob.delete`, as §4 says; the place's confirm stands for each item's
  own. An agent's kept file's bytes reach that place after the step, copied by the pass, as
  `storage.md` §4 says for a place's removal (**a1p** (#482)). A held or orphaned upload of the caller's that names the place or a place under it is
  discarded with it, as `DELETE /v1/uploads/{id}` discards one, with its `upload.discard`
  (**a1p**). Each place is marked removed (`storage.md` §3), the places under it first, each with
  `node.remove`.
- **These are never removed**, and the answer, to a caller that covers the place, is `409` with
  `{"error": "not_empty"}`, the same for each: a place that holds things in which, or under
  which, a live place or a live item is another person's (**decided**); and, as the operator
  binds the ruling (**a1p**), one in which, or under which, a live place or a live item has no
  maker here; one that the caller did not make; and one in which, or under which, a live item is
  one the caller cannot read (§4.3's reads). So a place that holds
  things goes only where every live place under it and every live item in it and under it is the
  caller's. The answer says only that the place cannot go: not which rule, nor what, whose or how
  many. These rules are read before the bound: one removal touches at most a fixed number
  of items, of bytes of items and of places and records at most a fixed number of files for the
  place for deleted bytes, constants of the door as §4.4's are, and a place whose removal would pass one is
  not removed either; where that is the only reason the `409` also carries `"removes"` and appends
  `context.fetch` with `details.removes` in the same step, as a first leg does (**a1p** (#482):
  the values of the items and the places follow a measurement of the second request of a removal
  of notes with the database about 7 ms away a round trip, 2,000 items in 100 places in about 1.2
  seconds, and are provisional until one is made on a hosted database; the number of files
  follows the same measurement, the files recorded in the step with one write for all of them and
  copied by the pass after it: 200 of an agent's files in about 0.7 seconds, 500 in about 1.3;
  the bytes of items, each counted as the store writes it, keep one removal's write and memory
  small on the door's smallest machine: 16 MiB of notes at their largest took about 1.1 seconds
  through the same relay and under 100 MB more of the door's memory; the bytes of those files
  are not bounded here, the pass copying one file a turn, each no larger than one upload, §4.4)
  (since v0.7 §AW every file the removal tombstones whose bytes are not staged counts toward that
  number of files, not only an agent's, so a place of more than that many files no longer goes in
  one removal; **a1p**; not running; his words "raise the bound" would have it measured again and
  raised). A place with
  more places or items in it and under it than twice the bound has its places and its items
  listed and nothing more read of it, none of the entries that made them and no upload or
  access, and its `409` carries no `"removes"` and appends nothing (**a1p**). The inbox, the personal root and
  `global` are never removed.
- **What does not stop the removal of a place that holds things** (**a1p**): an open proposal
  that names the place or an item in it (it is left as removing one item leaves it today, and
  nothing it names lands in a removed place, "Where a write lands"); another person's held or
  orphaned upload (it is left, and its finish finds the place gone, §4.4); and bytes in the place
  for deleted bytes within their 30 days (`storage.md` §4).

The removal runs under the same write lock as the writes that land in a place, with what the
caller holds on the place, who made each place, whose each item is, and every grant, registration
or token serving anyone but the caller that names the place or a place under it read again under
it. No read finds a removed node, and a grant, a registration or a token that names one covers
nothing there. **decided**; **running** for an empty place, for a place that holds things that
no other's access names, and for every read of a removed node, and **not running** for a place
another's access names until its code lands.

**Removing a place another's access names.** A place that no grant, registration or token
serving anyone but the caller names, and under which no place is so named, is removed as above.
A place that one names, or under which one names a place, is removed only by one who may remove
it as "Removing a place" has it and who could also end that access under §4.3: an admin over
`["*"]`, as a gated revoke is (§4.3, "Ending someone else's access takes the confirm"); and only
with §4.2's confirm.
For anyone else who covers the place it is the `409` "Removing a place" gives, one answer for
every reason a covered place cannot go (v0.7 §AP; §AO answered §3's refusal here), and §3's
refusal for one who does not. The first leg answers `newly: []` and, in `"revokes"` (and its
`context.fetch`'s `details.revokes`), the node and each grant, registration or token whose access
there ends, at the place and under it; where the place holds things, the same first leg carries
`"removes"` as above. Its challenge is bound to the node's id, to what `"revokes"` names and to
the ids `"removes"` counted (§4.2 item 3), so a second leg that finds another set concludes
`mismatch` (§4.2 item 4). The second leg is held to §4.3's rules for a gated revoke, the fresh sign-in included, and then
appends `step_up` and the entries "Removing a place" names; every rule of that paragraph is read
again under the write lock in which the node is removed. **a1p**, and **not running** until its
code lands.

**Moving a thread.** A thread moves from one project to another project, and a move that shows it
to new people asks for confirming (the Chief, 2026-11-29, v0.7 §AS: "move a thread from one project
to another project"; "a move that shows it to new people, asks for confirming"). **decided**, and
**running**. The rest of this paragraph binds those words. Every clause
below is the operator's, **a1p** (v0.7 §AS), and **running** where it does not say otherwise; six of them
were put to the Chief on 2026-11-30 and are not yet answered, and each says so.

- **The route.** A person moves a thread with `POST /v1/scopes/{id}/move`, body `{"to",
  "confirm"?}`, the thread and the project each named by id alone, within one container. The
  thread keeps its id, its name, its `made_by` and `named_by`, and every item in it; only its
  parent changes (`container.md` §2): the move writes the node alone and no item, and adds no
  field to the node (`storage.md` §3.6).
- **Who.** An `interactive` principal holding `organize` and `fetch` on the thread and on the
  project it goes to, and only the person who made the thread, read as "Removing a place" reads
  who made a place (put to the Chief on 2026-11-30; not yet answered). A `client` principal gets
  §3's refusal. No tool moves a place (§4.7), and a terminal's token
  concludes no second leg (§4.2 item 3).
- **What moves, and where to.** A thread whose parent is a project or the inbox, with no place
  under it, moves into a live `project` that is not its parent. A thread moves out of the inbox
  and never into it (put to the Chief on 2026-11-30; not yet answered). A thread with a place
  under it does not move, a project does not move, and nothing moves into a team, a thread, the
  personal root or `global`, in this change (put to the Chief on 2026-11-30; not yet answered).
  A `to` that names the thread's own parent changes nothing: after the route's own checks pass,
  the door answers `{"node": <node>}` as it stands, opens no confirm, writes nothing, and appends
  one `context.fetch` with the node as `subject`, in place of `node.move`.
- **What it holds.** A thread in which a live item is another person's, by "Removing a place"'s
  reading of whose an item is, or in which a live item is one the mover cannot read (§4.3's
  reads), does not move (put to the Chief on 2026-11-30; not yet answered). One move reads at
  most the items one removal touches ("Removing a place"), and a thread that holds more does not
  move.
- **Who newly sees it.** Who newly sees the thread is `container.md` §6's audience delta,
  computed for the thread: its audience under the new parent less its audience now, by token id,
  over every live token, grant and registration. Access that names the thread itself keeps it
  wherever it goes; access that reaches it only through its old parent ends; access that names
  the new project, or a place above it, begins. Where the delta is empty the move is done at once,
  answers `{"result": "moved", "node": <node>, "from": <id>, "loses": <count>}`, `from` its old
  parent and `loses` how many of the grants and registrations the caller may see under §4.3 no
  longer cover it, and appends `gate.pass.silent` and `node.move`. A move that only takes the thread out of someone's sight is
  not asked first, and its answer says how many no longer see it (put to the Chief on 2026-11-30;
  not yet answered).
- **Where the delta is not empty, the move takes the confirm** (§4.2), and needs `publish` as
  well, as an item's widening move does (`capabilities.md` §1). The first leg moves nothing and
  answers `newly`, each newly seeing grant's or registration's display name, and `"moves":
  {"node", "name", "from", "to", "items"}`, `items` how many live items are in the thread; its
  `context.fetch` carries the same as `details.moves`. The second leg, with the confirm, moves the
  thread and appends `step_up`, `gate.pass.confirmed` with `audience_delta`, and `node.move`. A
  `client` principal never gets the confirm (§4.2 item 6).
- **The route's own checks come first on each leg**, as "Removing a place" has them. On the
  second leg they, the challenge's checks and the write are one atomic step under the write lock,
  with what the caller holds, the thread, the project, who made the thread and whose each item is
  read again under it, and the delta recomputed there. Where the rules refuse the move, a second
  leg answers the `409` below as a first leg does, and its challenge is not spent. Where they pass
  and what the first leg found no longer holds (an item, a grant, a registration or the thread's
  parent changed since), it concludes `mismatch` (§4.2 item 4) and moves nothing; its answer is a
  fresh challenge with `newly` and `moves` as they now stand.
- **One answer for every refusal.** To a caller that covers the thread and the project, every
  reason the thread cannot move is `409` with `{"error": "cannot_move"}`, the same for each: one
  the caller did not make; one that holds an item another person's or one the caller cannot read;
  one with a place under it; a destination that is not a project; and one past the bound. The
  answer says only that the thread cannot move: not which rule, nor what, whose or how many. A
  thread or a project that is absent, removed or not covered, and a caller short of
  `interactive`, `organize` or `fetch`, get §3's refusal and §4's probe: the thread checked before
  the body is read, and the project as soon as `to` is read, before any rule of this paragraph. A
  move that widens, asked without `publish`, gets §3's refusal as well, the same text as one short
  of `organize`, as an item's widening move does (`capabilities.md` §1).
- **A name.** A thread is not moved into a project that has a live thread of the same name,
  "the same" as §4's paragraph on names reads it (**decided**, the Chief, 2026-11-30; v0.7 §AQ:
  "2 threads should not be able to have the same name"). Nothing moves, and the caller is
  answered `409` with `{"error": "name_taken"}`, which carries no id and no path: every caller
  that can move holds `fetch` on that project, so it can list its threads already. The thread's
  own name never refuses its own move, and a removed thread's name is free. It appends what
  `409 cannot_move` appends: one `context.fetch` with the thread as `subject`, on each leg. This
  answer's shape, its entry, and its place after every reason that answers `cannot_move` and
  before a widening move's need of `publish`, on each leg, are the operator's reading (**a1p**,
  v0.7 §AS). **running**.
- **What a move shows.** A path names every ancestor of a place, covered or not (`container.md`
  §2), so whoever reads the thread or what is in it sees its new project's name in its paths from
  the moment of the move, as a rename shows a new name (§4.5). A client keeps ids. A parked
  proposal is decided on ids: its approval meets `container.md` §6's manifest check, which binds
  the audience, and is stale wherever those who would newly see the item are no longer the ones
  it was parked with, as after a move of its source's thread; `GET /v1/pending` renders its paths
  from ids as they stand (§4.5). An upload open against the thread finishes into it where it now
  stands, as "Where a write lands" says. Access that names the thread itself keeps it in its new
  project, and that project is then one under which another's access names a place ("Removing a
  place another's access names").
- **No agent and no tool moves a place** (§4.7; put to the Chief on 2026-11-30; not yet
  answered). An agent moving a copy of a place is a later change of its own; this paragraph does
  not provide it.

**Keeping a place.** A person keeps a place an agent made with `POST /v1/scopes/{id}/keep`:
`made_by` becomes null and the place stops counting toward that agent's bound; `named_by` stays
until a person renames the place (§4.5), and a person's rename makes both null. It appends
`node.keep`. **decided**, and **not running** until its code lands. It needs `organize` and
`fetch` on the place, as removing it does (removing also needs its maker), since it answers the node, read again under the write
lock in which it lands. Kept on a place no agent
made, or one already kept, it answers the node as it is, changes nothing, appends no `node.keep`,
and appends `context.fetch`, as a read of the node does. **a1p**, and **not running** until its
code lands.

**Seeing what it sorted.** The places carrying an agent's `made_by` (`GET /v1/scopes`) and the
items carrying its `lifecycle.sort` (`GET /v1/find`, §4.3's reads) are what that agent sorted, its
revoked registrations' included. Putting an item back is the person's own move to the place
`lifecycle.sort` names, with §4.2's confirm where it widens. **decided**, and **not running**
until its code lands.

**How a client shows them.** A client draws every place whose `made_by` or `named_by` is set with
its own mark beside the name wherever it lists or names that place, and names the agent by
`agent:<client_id>`; a client that prints a place's path as one string marks the place it lists.
A client draws an item whose `lifecycle.sort` counts a move as moved by that agent, from the
place it names. **decided**, and **not running** until its code lands.

## 5 · Audit coverage

`events.md` §4 invariant 2 binds this door without exception: every read, grant mint and blob pull
is an event, and a door that produces an effect without one is non-conforming. **decided.** The
whole list is given below, under **The whole list**. A test per row asserts the event.

The two invariant-2 exceptions (the owner's read inside an AS session; refresh rotation) are the
AS's, and neither reaches this door: §2 accepts no session. **decided.**

**The whole list** of what the door appends is the tables of §4 and §4.3, §4.2's, §4.4's, §4.5's and
§4.6's clauses, and §2 item 7's `rest.tally` and `authz.release`. §4.7's tools append only what the
routes they mirror append.

**New events.** `item.copy` (a copy is made; `subject` the new item, `details.from` the source),
`gate.pass.confirmed` (a widening move or copy confirmed inline; `audience_delta` and the `step_up`'s
`seq`), §4.3's `identity.grant`, `identity.revoke` and `identity.credential`, and §4.4's `upload.put`
and `upload.discard` are this door's. Like `identity.md`'s, they enter `events.md` §1 and `_types.py`
with the code that appends them, because the conformance tests pin that table to running code. **a1p.**
So do §4.5's `node.rename`, which has entered the table with the store's rename of a place, and
its `item.rename`, which has entered it with the store's rename of an item (v0.7 §AK); `storage.md` §4's
`blob.delete` has entered with the move, and its `blob.purge` (v0.7 §AN) with the pass.

## 6 · `BlobGrant` — issue and redemption

**Issue. decided** (F5; `context-item.md` §3; `storage.md` §4):

1. When a read in §4 serves an `artifact` item, `inline` carries the bytes only when the size is at
   or below `blobs.inline_max_bytes` **and** `mime` matches `text/*`.
   **a1p** (#407, running): a third condition holds too, the bytes are valid UTF-8, so that
   `inline` encoded as UTF-8 hashes to `content.sha256`; otherwise `inline` is absent and item 2
   applies. No answer of this door carries an `inline` that is not exact, for items written before
   this sentence too: a list, an item, `GET /v1/pending`, and the item a move, a copy, an approve
   or a promote answers with (`context-item.md` §3).
2. Otherwise (**a1p**: whenever `inline` does not carry the bytes) the door asks Trust:
   `Trust.authorize_pull(token, item) -> BlobGrant | silence`. Trust applies the same capability,
   coverage and serving check as a fetch: **artifact download IS fetch**. A minted grant appends
   `blob.grant`. On silence the item is served with no grant.
   Trust is silent, too, on an artifact an agent wrote that was not kept (below), until a person
   promotes it, and on a copy of one, until the copy or its source is promoted: such an upload
   stays staged that long, unaddressable (`storage.md` §4, §4.4 here). **a1p.** An agent's artifact
   is kept when the upload it was written from was promoted with its item (§4.4 item 3; that record
   says so, `storage.md` §4). Trust reads that record, and judges a copy by the record its chain of
   sources (`provenance.derived_from`) first reaches, tombstoned items on the way included, or as
   promoted where a person promoted an item on the way; then it decides on it as on any artifact.
   An agent's artifact with no such record stays staged until a person promotes it (v0.7 §AL;
   **a1p**; running on sqlite, and on Postgres once the owner's schema step has run; until then
   Trust reads no record, and judges as before keep).
3. Store renders the grant into a URL. It decides nothing, and it never mints on its own authority.
4. The response carries the item with `grant` (the descriptor `{sha256, item, token, expires_at,
   sig}`) and `grant_url` beside it. **a1p**: the two field names.

**The URL. a1p:**

```
/v1/blobs/<sha256>?item=<item id>&token=<Token.id>&expires_at=<UTC ISO-8601>&sig=<sig>
```

`token` is the `Token.id`, an identifier and not a value (`capabilities.md` §5); for a provider
token, its grant's: `user:<sub>`, or `agent:<client_id>:<sub>`, or for a terminal's token
`terminal:<client_id>:<sub>` (v0.7 §AJ), each of which check 5 re-derives from `identity.md` §4's
records. `expires_at` is written to the microsecond, `%Y-%m-%dT%H:%M:%S.%fZ`,
fixed width, so two compare as the times they are; two mints for one token and item within one
tick of the clock are one grant. **a1p.**

**A provider token's id names exactly one `(client_id, sub)` pair. a1p** (GHSA-9g46-638p-v4xm,
#316). The id is a kind followed by each part, joined by `:`. Where no part holds `%` or `:`, the
kind is `user`, `agent` or `terminal` and each part is written as it is: the form above. Every
Supabase-issued
id has that form, since a UUID holds neither character. Where any part holds `%` or `:`, the kind
is `user%`, `agent%` or `terminal%`, and in each part every `%` is written `%25` and every `:` is
written `%3A`: `user%:<sub>`, `agent%:<client_id>:<sub>` or `terminal%:<client_id>:<sub>`, with each
part so escaped. A string is read back only
where its parts, none empty, decode to a pair that writes the same string, so no other spelling
names a pair, and a container `Token`'s id, which holds no `:`, names none. This id is not
attribution: `actor` and `details.for` carry their one part raw (`identity.md` §3a).

**A terminal's token is told apart by its id, and is still its person. a1p** (v0.7 §AJ). What is
issued to a token is issued to that id: a challenge (§4.2 item 3), a `BlobGrant`, an upload (§4.4)
and the per-token bucket (§2) are that terminal's alone, so the browser's token and another
terminal's get `foreign`, or §3's refusal, on them, and a grant minted through a terminal that has
since been ended is refused at check 5. The bucket is each terminal's own on purpose: a terminal
that spends its bucket does not spend its person's browser's, and the cap on live terminals (§4.3)
bounds what one person's tokens spend together. What is counted or kept per person stays per person,
under `user:<sub>`: confirm credentials, the cap on uploads, the audience and `actor`.

**Redemption is the descriptor, and only the descriptor. a1p**, from `context-item.md` §3: *"a stdio
client receives the descriptor and redeems it at the REST door"*. A stdio client holds no token
value, so redemption takes no `Authorization` header and consults none. **The cost, stated for the
review:** a grant URL is redeemable by whoever holds it, so the grant is bounded twice.

**A grant is single use and lives 300 seconds. decided** (the Chief on #165 item 1, option (a),
2026-10-09, https://github.com/Egzos/egzos/issues/165#issuecomment-6073462009):

- **Single use.** The first verified redemption spends the grant. **a1p**, reading "verified" as
  checks 2 and 3 below: a redemption whose `sig` verifies and whose `expires_at` has not passed
  spends the grant at check 4, **whatever checks 5–8 then decide**. A grant refused at check 5 is
  still spent.
  The spend is atomic: of two concurrent redemptions of one grant, at most one passes check 4.
- **A fixed contract lifetime of 300 seconds from the mint.** Trust sets `expires_at` to the mint
  time plus 300 seconds (`_types.py`'s `BLOB_GRANT_LIFETIME_SECONDS`). **It is not configurable**:
  no config key, no flag and no client parameter lengthens or shortens it.
- A leaked `grant_url` is therefore dead after one pull, or after five minutes at most.
- The spent record is kept at least a lifetime past the grant's `expires_at`, keyed on the sha256
  of the descriptor's `sig` and never on the `sig` itself: with the other four fields, the `sig` is
  the credential, and a credential is kept only as its hash, as `Token.secret_hash` is
  (`model.py`). **a1p.** Where it persists is decided with the key, below.

**The redemption checks, in this order. decided** for each check, **a1p** for the order:

1. Every query parameter is present and well-formed. Otherwise, §3's refusal.
2. `sig` verifies under the container key, over every descriptor field other than `sig`, compared in
   constant time (`context-item.md` §3).
3. `expires_at` has not passed.
4. The grant has not been spent, and this redemption spends it (single use, above).
5. The named token is live (revocation first) and still holds `fetch` over the item's scope, checked
   now, not at mint. **a1p**: a person's grant or an agent's registration written since the mint is
   not the one the descriptor named, so a caller revoked and granted again since is refused here.
6. The item is still served to that token: not tombstoned, not quarantined, within the serving
   policy. **a1p**: its bytes out of staging (issue, item 2).
7. `<sha256>` in the path equals the descriptor's `sha256` and the item's `content.sha256`.
8. The bytes at `<sha256>` in the container's blob store are there, and a file of one piece or
   less hashes to it (v0.7 §AU; a longer file, below).

Any failure is §3's refusal, byte-identical, whichever check failed. **decided**
(`capabilities.md` §6 clause 1, `storage.md` §5). One failure cannot be answered so, and the
paragraph on the bytes below says how it is answered: bytes of a file longer than one piece that
turn out, as they are sent, not to hash to `<sha256>` (v0.7 §AU). Between checks 2 and 3 the door reads §2 item 7's
per-token bucket for the named token; while it holds, the redemption stops there with the same
refusal, so the response never says which bucket or check refused it. **a1p**, the placement.

**On success** the door streams the bytes and appends one `blob.pull` (when, below; `subject` the item, `scope`,
`sha256`, `size`), attributed to the token the descriptor names. **decided** (`events.md` §1).

**The bytes are read once, a piece at a time, and hashed as they are read** (v0.7 §AU; #564).
**decided**, that there is no second read and that a download is done as the services the Chief
named do it, at this container's size (the Chief, 2026-12-02, amending for a file longer than
one piece what he decided for check 8 on 2026-11-29); **a1p**, every clause of this paragraph;
**running**. As at those services, the whole is checked against a checksum its reader already
holds: `<sha256>` in the address is the SHA-256 of the bytes, and a client that hashes what
arrived has checked them. The door reads at most 1 MiB at a time, off its loop. Bytes that are
not there fail check 8 before a byte is sent. A file of 1 MiB or less is hashed whole before a
byte of it is sent, in however many pieces its store answers it, so one that does not hash to
`<sha256>` fails check 8 as well, as every file did; so does a longer file whose first bytes
already pass the item's `size`. Any other longer file is sent as it is read: its `blob.pull` is
appended before its first byte, so that no byte leaves unrecorded, its `size` the item's; each
piece goes out once the next is read; and the last is held back until exactly `size` bytes have
hashed to `<sha256>`, the door reading to the end of what is stored, so that stored bytes longer
or shorter than `size` never have their last piece sent. Where they do not, or a read fails on the way, the door appends the
`context.fetch` a refusal at check 8 appends, counts it as one, and closes the body short of its
declared length, so that it never arrives as a whole file; the status and the headers have gone
out by then. Nothing marks such a file, and each redemption reads it again. The container keeps
no checksum per piece: the check of each stored block as it is read is its storage's own.

**Redemption stays at the container, on every substrate. a1p** (v0.7 §AF). Check 8 reads the
bytes from the container's own blob store, a directory or an object-store prefix (`storage.md` §4),
and the door streams them itself, under the headers below. `grant_url` is always this door's
`/v1/blobs/` URL: no storage vendor's signed URL, and no object-store location, reaches a client,
in a response body or through a redirect. A vendor's URL is honoured by the vendor, not the
container, so it would bypass the single-use spend and the other checks, those headers and
`blob.pull`'s entry.

**The bytes are never rendered on the container's origin. a1p**: the AS's pages share this origin,
so an HTML or SVG artifact served as its own `mime` would run script beside the login. The response
carries these six headers, and its `Content-Length` (**a1p**, the length):

```
Content-Type: application/octet-stream
Content-Disposition: attachment
X-Content-Type-Options: nosniff
Content-Security-Policy: sandbox
Cache-Control: no-store
Referrer-Policy: no-referrer
```

**A refused redemption leaves a trace.** #138's audit note: no refused pull may leave no trace.

- Where the descriptor verifies (check 2 passed), the refusal appends `context.fetch` with
  `items: []` and the failed check in `details`, attributed to the named token. The lifeboat records
  a refused download this way. **a1p.**
  A replayed or expired grant is refused this way. Such a refusal counts toward §2 item 7's
  per-token bucket, keyed on the descriptor's `token`, and toward neither the container-global nor
  the per-source bucket. While that token's bucket holds, a redemption naming it is refused
  without evaluation and appends no entry; the bucket's release is the trace. **decided** (the
  Chief on #184, 2026-10-09).
- Where it does not verify (check 1 or 2 failed), the container has no caller it can name, and no
  entry is attributed to one. The refusal is counted by the `rest` throttle and tallied under
  `forged` in the window's `rest.tally` (§2 item 7), so a flood of forged descriptors leaves a
  trace. **decided** (the Chief on #165 item 2, option (b), 2026-10-09); **a1p**, the shape.

**The key. a1p** (#165 item 4), for a container its owner runs (`init`: a local or a self-hosted
one). The MAC is HMAC-SHA256 over every descriptor field but `sig`, written as `canonical` JSON
(`events.md` §3), from the standard library.

- **Provisioned at first need**, never at `init`: the first mint, address or redemption that
  finds no key makes one, 32 bytes from the platform CSPRNG (`capabilities.md` §5), so a
  container made before this clause needs no step to get one. A `grant.key` that is not 32 bytes
  signs and verifies
  nothing: Trust is silent, every redemption is refused, an open carries no upload address (§4.4
  item 2a), and reads go on.
- **Stored as `grant.key` in the container's home, 0600**, written as `throttle.key` is (`storage.md`
  §3.1): whole, linked into place, first writer wins. It is never a config key (`container.md` §8)
  and never a row of the container's state, so no read route serves it. **No export or sync
  carries `grant.key` or `throttle.key`**: a place makes its own, and a grant verifies only at the
  place that minted it, where its spent record is. A copy of the whole home carries the key with
  the state, and restoring one brings both back as they stood, so a grant spent since the copy
  reads unspent for what is left of its 300 seconds: after such a restore the owner replaces the
  key (below). Restored without the key, the container makes a new one at first need, which voids
  every grant minted under the old one.
- **Rotated by the owner, from the CLI with the owner `Token`** (`egzoscore blob rotate`): a new
  key replaces the old one in place, every outstanding grant and upload address fails check 2 from
  then on, and `blob.rotate` is appended, `actor` the owner and no key material. Every mint,
  address and redemption reads the key afresh, so a rotation reaches a running door at its next
  request. The act is an interactive principal's with `admin` over the whole container; anyone
  else is refused before anything changes. In one block under the write lock the entry is
  appended and the key then replaced, whole and by a rename, so a reader holds the old key or the
  new one; the replacement is the block's last step before its commit. A key that cannot be
  replaced leaves no entry, so the chain never names a rotation that did not happen. A block that
  fails once the key is replaced leaves the new key with no entry, as deleting `grant.key` does:
  the command says so, and run again it records itself. Deleting the file stays the remedy where
  the command cannot run. **running** (**a1p**, #487).
- **The spent records persist in the container's state**, as `storage.md` §3.5's `GrantState`, on
  the `ContainerState` substrate as the confirm's challenges are: a spend is one atomic write every
  process serving the container sees. A record is a `sig`'s sha256 and its grant's `expires_at`, no
  secret, kept at least a lifetime past that.
- **A container egzos hosts** keeps its key on its home's volume, and its operator, not its owner,
  replaces it: `identity.md` §4 (v0.7 §AF).

**The lifeboat's same-origin route** redeems the same descriptor under the same checks on its own
host (#138). It is a5-dinghy's and is not an endpoint of this door. The deployment preview limit
#138 asks for is `container.md`'s, open on #138.

## 7 · Browser clients

**CORS is decided: `identity.md` §6.** The door answers CORS for `identity.browser_origins` exactly,
with headers that do not vary with the outcome, and a preflight that does not map the routes. #153's
other four questions were the retired authorization server's and close with it.

## 8 · What this document does not fix

Who may call the door, provider-token verification, grants, the confirm, CORS and MCP over HTTP →
`identity.md`. Copy, the confirm, the human-only routes, grants, agents, credentials, upload,
renaming items and places, and what the door serves → §4–§4.6 here. The MCP tools' shapes → §4.7
here; their transport → `identity.md` §7. The lifeboat →
`spec/design/lifeboat.md`. The grant key of a container egzos hosts →
`identity.md` §4.
The look of any client → its design spec.
