# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **A copy and a move of a file keep the name rule, and a person renames an item** (`rest.md` §4.4,
  §4.5, v0.7 §AV; #570, #579, #581, #583, #584, #585, #587). Where a file the caller is shown in the
  target place has the name, a move or a copy that lands at once or parks, and one that takes the
  confirm, and the approve of a parked one, each answer `409` `{"error": "name_taken", "replace"}`
  and move, copy or park nothing. The door's move and copy and the approve take `"replace"`, the id
  that answer named, and a copy takes `"name"`; `egzoscore mv` takes `--replace`. An agent is
  offered no replace on a move or a copy. A moved text item keeps its title; a copy's is numbered as
  a saved one's is. `PATCH /v1/items/{id}` renames an item, an artifact's file name or a text item's
  title, for a person holding `organize` and `fetch`, with the confirm where the item is verified or
  a person promoted it, appended as `item.rename`; a taken file name answers `409 name_taken` as
  above. `GET /v1/limits` names `files.names.acts` and `items.rename`.
- **Every confirm on an item is bound to its version, scope and status** (`rest.md` §4.2 item 3,
  v0.7 §AK; #577): a promote, a tombstone, a move's or a copy's confirm and an approve conclude
  `mismatch` where an item changed between the two requests, nothing is written, and the person gets
  a fresh first request showing the item as it now stands. The terminal's and the presence page's
  approve hold the same reading under the lock.
- **`egzos_upload_finish` takes `name`** (`rest.md` §4.7, §4.4 item 3; #574): a save refused for a
  taken name goes on under another name without its bytes being sent again, as `POST /v1/items`
  does. The upload's record keeps the name it was opened with as `opened_as`. The three file tools'
  descriptions say that two files in one place do not share a name and what a taken name means.
- **`egzoscore deleted count`** (`storage.md` §3.7, §3.8, §4, v0.7 §AW; #576, #578, #580, #586,
  #582): reading only, it answers how many removed files and how many of their bytes the first run
  of v0.7 §AW would record, and what each of the owner's words would change. It opens no container
  and appends nothing: it is the operator's tool on the substrate. sqlite is opened in its file's
  read-only mode. A named database is read only where the container at that home would open it:
  through `HomeBinding.reading`, which makes every stop of the open in its words, never writes the
  home's binding and hands over the backend alone; its session's transactions are read-only, asked
  for at the start and read back on the connection. `DeletedState` gains the two reads the count
  uses, and `first_run_decision` says, for one address, what that run would do.
  `docs/ops/deleted-count.sql` is a read-only paste for a hosted database's own SQL editor: an upper
  bound of the same figures. The rule's own code is not in this version: nothing a removal or the
  daily pass does changes.
- **A person can rename a project or a thread** with `PATCH /v1/scopes/{id}` and the confirm
  (`rest.md` §4.5, v0.7 §AK): a person whose grant holds `admin` over the whole container with
  `organize` and `fetch`, never from a terminal's token. The first request names what it renames;
  the second, in one atomic step that reads the node and the grant again, writes the node's name
  alone with `node.rename`. A name a place of its type beside it already has is `409 name_taken`
  (v0.7 §AQ). The confirm is bound to the node's id, its name as read and the new name as given.
  `GET /v1/limits` names `scopes.rename`.
- **The open-time sweep ends an unfinished upload's parts** (`storage.md` §3.6): on an S3-style
  store, a transfer's copy whose writer never closed, as when the container stopped mid-upload,
  leaves parts the store's listing does not show; the next open lists them and ends each by the
  rule it keeps for a transfer's own copy. Nothing a person sees changes.
- **`egzoscore blob rotate`: the owner replaces the grant key** (`rest.md` §6, #487): a new key
  takes the old one's place in the container's home, every download grant and upload address
  minted before it stops verifying, at a running door from its next request, and `blob.rotate`,
  a new event, is appended with the owner as `actor` and no key material. The act is the owner
  token's, with `admin` over the whole container; anyone else is refused before anything
  changes. The entry is appended and the key replaced in one block, the key last, so the chain
  never names a rotation that did not happen. Deleting `grant.key`, the only way until now,
  records nothing; it stays the remedy where the command cannot run. `events.md` §1 lists forty-two events, thirty-three
  running.
- **Every place a caller covers, in one read** (`rest.md` §4.1 item 5, §4.6,
  `GET /v1/scopes?tree=1`; #518): with `tree=1` the listing answers every place under its start
  that the token covers, each as the `<node>` the listing serves, sorted by path and then by id,
  the whole list with no pagination: what a client assembles today from one listing a place. The
  start is `under`, or with none the personal root for a token over everything and, for a
  narrower one, every place `egzos_places` lists for it, each served as there. It appends one
  `context.fetch` with `read: tree` and the number of places served. `GET /v1/limits` names
  `scopes.tree`; a client that does not find it goes on listing one place at a time. The store is
  read once for the places whatever their number: on a cloud of 101 places a client made 102
  listings for what this answers in one.
- **A person moves a thread into another project** (`rest.md` §4.2, §4.8, `POST
  /v1/scopes/{id}/move`, body `{"to", "confirm"?}`, both places as ids; v0.7 §AS): only its parent
  changes, written with `node.move`. Where nobody new would see it, it moves at once and answers
  `{"result": "moved", "node", "from", "loses"}`; where someone would, the first request names them
  in `newly` with `"moves"` and moves nothing, and the second, with the confirm and `publish`, moves
  it in one step under the write lock, or answers a fresh first request where what the first found
  changed, who would no longer see it included. `to` its own parent answers `{"node"}` as a read;
  every rule that refuses a covered thread answers `409 cannot_move`; a project that has a live
  thread of its name answers `409 name_taken` (v0.7 §AQ) and moves nothing; and everything else, a
  widening without `publish` included, §3's refusal. `GET /v1/limits` names `scopes.move` on a store
  that answers the entry that made a subject, as it names `scopes.remove`. An approval computes a
  proposal's audience delta again from where its items stand, and a proposal whose delta differs
  from the one it was parked with is stale (`approval.stale`).
- **A person removes a project or thread that holds things** (`rest.md` §4.2, §4.8,
  `DELETE /v1/scopes/{id}`; v0.7 §AP): the first request removes nothing and answers the confirm
  with `"removes"`, how many places are under it and how many items are in it and under it; the
  second, with the confirm, removes them all, with the caller's own uploads naming them, in one
  step under the write lock, or nothing. Only where the caller made the place and every place
  and item in it and under it is the caller's and one the caller can read, read from the entries
  that made them (`copy_entry(..., made=True)`, `storage.md` §3.8); otherwise `409 not_empty`.
  One removal touches at most 2,000 items, 16 MiB of items as the store writes them and 100
  places, and records at most 500 of an agent's files for the place for deleted bytes; a place
  far past that is read no further and answered the `409`
  with no counts. The first request reads what it counts outside the write lock; the second reads
  the uploads, what names each file and the entries that made every place and item once for the
  whole removal, writes its items and its places in one call each and appends its entries as
  one run on the chain, so its database calls do not grow with its items (one read of a place's
  children for each place): measured with the database about 7 ms away a round trip, the second
  request took 0.22 s for 30 notes, 0.45 to 0.69 s for 2,000 and 1.1 to 1.2 s for 2,000 in 100
  places (about 60 s for 2,000 notes before); 16 MiB of notes at their largest took 0.8 to 1.1 s
  and under 100 MB more of the door's memory. A place another's access names still answers the
  `409`. An agent's kept file costs the removal no storage request: its step records the file
  for the place for deleted bytes, all of them in one write, and the door's pass, woken once the step has
  committed, copies the bytes there one file at a time, resting between files, the 30 days
  counted from the removal; a pass that cannot copy tries again at the next wake, open or turn,
  and bytes never copied are deleted when their 30 days end. Measured the same way, 30 of an
  agent's files took 0.53 s (3.4 s when each was copied in the step), 200 took 0.67 s (21.7 s
  before) and 500 1.3 s.
  `GET /v1/limits` names `scopes.remove`.
- **A person removes an empty project or thread** (`rest.md` §4, §4.8, `DELETE /v1/scopes/{id}`;
  `container.md` §2, `events.md` §1, `storage.md` §3; v0.7 §AO, §AP): an `interactive` person
  holding `organize` and `fetch` removes a place that holds nothing, with `node.remove`. A removed
  place is read by nothing, and no save, upload, move, copy or new place lands in one. A place
  another's access names answers the `409` until its code lands.
- **An approved agent sorts what it saves, in the contract** (`rest.md` §4, §4.1, §4.3, §4.5–§4.8,
  `identity.md` §4, `capabilities.md` §1, `container.md` §2, §7, `events.md` §1, `storage.md` §3,
  `context-item.md` §6, v0.7 §AO; #479): an approved agent given "Read, save and sort" makes
  threads and projects in the places its person chose and moves what it saved; its places and moves
  are marked; a person removes a place they made (see the next entry), with the confirm where it
  ends another's access, and keeps one; a move to the place an item is in is read, not moved. Not running until its code lands.
- **A person removes a place they made, with what it holds, in the contract** (`rest.md` §4,
  §4.1, §4.2, §4.3, §4.8, `container.md` §2, `events.md` §1, `storage.md` §4, v0.7 §AP): an empty
  place goes at once; one that holds things goes, with every place and item in it, after a first
  request that names how many and the person's confirm; a place that holds another person's place
  or item is not removed. Not running until its code lands.
- **A person moves a thread they made into another project, in the contract** (`rest.md` §4,
  §4.1, §4.2, §4.3, §4.6, §4.8, `capabilities.md` §1, `container.md` §2, `events.md` §1, v0.7 §AS):
  `POST /v1/scopes/{id}/move` moves a thread with no place under it out of a project or the inbox
  into another project; only its parent changes. A move that shows the thread to someone new takes
  the confirm and needs `publish`; one that shows it to no one new is done at once and says how
  many of the grants and registrations its mover may see no longer see it. A thread that holds
  another person's item, or one its mover cannot read, does not move (`409 cannot_move`, one answer
  for every reason), nor does a thread move into a project that has a thread of its name (`409
  name_taken`, v0.7 §AQ). A save checks again where it lands that its writer still covers the place.
  A project does not move in this change, and no agent or tool moves a place. The operator's
  bindings are put to the Chief and not yet answered. Not running until its code lands.
- **A finish asked again answers the saved file again** (`rest.md` §4.7; #405):
  `egzos_upload_finish`, asked again by its opener within the upload's hour, answers `ok` with
  `again: true` and the file's `id`, `scope`, `name`, `size` and `sha256` as they were saved, from
  the upload's record, writing nothing.
- **Both blob stores read and take a file a piece at a time** (`storage.md` §4; #283): a
  private reader of promoted bytes, holding a few pieces whatever the file's size, which the
  removal's check now reads through, and a private writer of a transfer's own copy under its own
  name, of at most its declared size, which an object store sends a part at a time and which is
  whole at its name only once closed; a copy not kept is closed, then deleted. No answer or
  entry changes.
- **A transfer's body can be hashed and written a piece at a time** (`rest.md` §4.4 item 2a;
  #283): `Uploads.receiving` takes a body in pieces under the transfer's own name, refusing the
  piece that would pass the declared size with nothing of it written, and keeps the copy only
  where length and sha256 match; the locked step answers from it exactly as from the same bytes
  whole, and every other end deletes what was written. No answer or entry changes.

### Changed

- **An upload opens only where its place stands under the lock** (`rest.md` §4.4 item 1, §4.8; #568,
  #571): `Uploads.open` reads its place again by its id in its locked step and checks that its
  caller, its grant read again, covers it; a place gone or no longer covered records nothing, and
  `POST /v1/uploads` and `egzos_upload_open` answer as for a place refused at the lookup, with the
  same probe. `Store.add` takes exactly one of a body, a file or an upload, saves a file only as an
  artifact and text only under a text kind, and `egzoscore add` refuses the other pairing in one
  line.
- **A store that was given no coverage check covers no caller** (#575): `Store.add` and
  `Uploads.held` judge as `NodeService.create` and `Uploads.open` do. The container always gives the
  store its check, so no door answers differently.
- **The contract says that a person's own removed files are erased 30 days later** (`storage.md` §4,
  v0.7 §AW; #573), every clause marked not running: which bytes, what holds them, the first run over
  removals made before the rule, and the count before it.
- **A note's title gets a number, and a note is never refused for it** (`rest.md` §4.4, v0.7
  §AT; #559). A text item saved into a place where a text item its writer is shown already has
  its title is written with ` (2)` after the title, or the first number that is free, the title
  cut where the whole would pass 80 characters. A capture that opens its own thread is held
  against nothing, and titles that already repeat stay as they are.
- **Two files in one place no longer share a name** (`rest.md` §4.4, v0.7 §AT; #559). A save
  whose name a file its caller is shown there already has writes nothing: `POST /v1/uploads` and
  `POST /v1/items` answer `409` `{"error": "name_taken", "replace"}`, the three file tools answer
  `name_taken`, and `egzoscore add` says so. `replace` is that file's id where its caller could
  replace it, else `null`. Files that already share a name stay.
- **A save replaces the file that has its name, where asked** (`rest.md` §4.4, v0.7 §AT; #559).
  `POST /v1/uploads` and `POST /v1/items` take `"replace"`, the id a `409 name_taken` named: the new
  file is written and that one removed in one step, each entry naming the other; any other id is
  answered as a save without one. A person replaces a file they could remove at once; an agent only
  an unverified file its own upload wrote that nobody promoted, and what it replaced counts toward
  its bound on kept bytes for 30 days. `POST /v1/items` also takes `"name"`, so a save refused there
  goes on without sending its bytes again. `egzoscore add --replace` does the same at a terminal.
  `GET /v1/limits` names `files.names`. No tool replaces a file yet. **Until the Chief's word only a
  person's save replaces** (v0.7 §AT (o); #569, #572): a `client` principal at the routes, and every
  save made through a tool, is answered `"replace": null` for a taken name, and a `replace` it sends
  counts as a save without one. The tools' `replace` is written in §4.7 and marked not running.
- **No caller reaches into a backend's connection** (`storage.md` §3, §3.6; #337): the storage
  Protocol gains `audit_at(seq)`, one entry of the chain by its key, and `close()`. A home's
  binding reads the chain's first entry and the one it last saw through the first, and a
  container closes its backend through the second, where each ran a statement or a close on the
  backend's own connection. The command line no longer keeps an invocation's context once it has
  ended. Nothing changes in what is stored or answered.
- **Where the content address is checked** (`storage.md` §4; #340): the contract says what both
  blob stores run. Bytes are re-hashed at `get`, through which every reader of promoted bytes
  reads, and `promote` moves what is staged without re-hashing it. It said `promote` would treat
  staged bytes that do not hash to their address as nothing staged, which neither store ran. §6's
  table of what moves to Vault lists `store/objects.py` and its `_multipart.py`. Nothing changes
  in what runs.
- **A write lands in a place only where its writer still covers it** (`rest.md` §4.8, "Where a write
  lands"; v0.7 §AS): a save, a capture, a place made under a parent and an item's move or copy read
  the place again under the write lock and check there that the writer's grant, read again as it
  stands, covers the place as it stands. Where it does not, nothing is written and the answer is the
  one an uncovered place gets.
- **A refused `POST /v1/grants` names the field at fault** (`rest.md` §3, §4.3; #372): where the
  body is well formed but for the value of `sub`, `name`, `role`, `capabilities` or `scopes`, the
  `400` carries `"field"` beside `"error":"invalid_request"`: the first at fault in that order.
  It is decided on the body alone, before any lookup, as every `400` is. A `400` for any other
  cause (a missing key, a key the body may not carry, text no request may hold, a malformed
  `confirm`), and every other route's, is unchanged. Additive: a client that does not know the
  key ignores it.
- **The sweep at open reads once, and waits for no writer where nothing is staged**
  (`storage.md` §3.6; #351): the sweep asked what holds each staged address one address at a
  time, each time reading every upload record and the items naming that address; it now reads
  both once for all of them. An open whose store lists no staged address and no transfer's own
  copy no longer takes the write lock for the sweep, so it waits for no writer; where the store
  lists one, the sweep deletes under the lock as before. An unfinished upload is never ended on
  marks read with no lock: where one looks stale they are read again under it, which waits for a
  renewal still being written. The line an open logs for it counts what it counts: staged
  addresses, transfers' own copies and the unfinished uploads it ended.
- **A listed credential names the host it was made at** (`rest.md` §4.3, #376): `<credential>`
  gains `rp_id`, the host of the origin the key was made at, on `GET /v1/credentials` and on the
  answer that registers one. A key is asserted only at an origin of the host it was made at,
  and the list holds a person's keys of every origin, so a client could not tell which of them a
  first leg would offer. Additive: a client that does not know the key ignores it.
- **Two threads, or two projects, beside each other may not have the same name** (`rest.md` §4,
  §4.5; v0.7 §AQ; #532): `POST /v1/scopes` for a project or a thread whose name a live place of the
  same type with the same parent already has answers `409` `{"error":"name_taken"}` to a caller that
  holds `fetch`, and to any other caller the route's `404` refusal; either appends the route's probe
  and nothing is made. Two names are the same once the white space at both ends is dropped and
  they are compared by Unicode's canonical caseless match. The check is made in the write lock in
  which the place is written, after every refusal the route gives today. `egzoscore mk` prints one
  plain line. A removed place's name is free again; places that already share a name stay as they
  are; the inbox and the threads a capture opens are made without the check.
- **The lists of agents and terminals read `last_seen` and `ended_at` from the chain's newest
  end** (`rest.md` §4.3, `storage.md` §3; #522): the three readers behind them each walked every
  entry of the chain into the process, a thousand entries a statement on Postgres. The store now
  answers each row with the newest entry that has the values asked for (`audit_newest_each`, on
  both stores): it tests rows on the values' own text and the exact test is made on each entry
  found. A row whose values the store can test is first tried on the chain's newest entries (a
  thousand for each row, fewer as the rows are more, sixteen thousand in all; one statement for
  all of a reader's rows on Postgres). Rows that read does not answer are read on to the chain's
  end where they are four at most, and by one walk for all of them where they are more, so each
  of the three readers costs at most that first read, four passes on the store's side and one
  walk. It adds no index and
  needs no step of the owner's, and the answers are the same.
- **A search reads the places once and asks the store for all of them together** (`rest.md`
  §4.1, `GET /v1/find`, the command line's `find`, the lifeboat's search; #514): `find` asked the
  store for items once for every place it searched, and each of its callers then named every
  result's place by reading that place's parents again, the command line twice, so the calls one
  search made grew with the places and with the results. It now works out what the token covers
  and what lies under a `scope:` from its one read of the places, asks the store for all the
  places it searches together, 500 at a time, and hands the places it read to its caller, which
  names each result's place from them. Beside looking a `scope:` up, a search makes one
  `list_nodes` and one `query` for each 500 places, however many results there are: on a cloud
  of 9 places with 4 results, 2 calls, where `find` made 10 and the door 8 more. What a search
  answers and its order are as before; what the token covers, what lies under a `scope:` and
  each result's path now come from the one read of the places at the search's start, where each
  was read on its own, so they can differ only where a place is written while the search runs.
- **The door logs an `internal` answer, and a `busy` for want of a connection** (`rest.md` §3;
  #509): for `internal`, one error line naming the failure's class, and its frames at debug, never
  its message, as the MCP tools and the command line log theirs (#338); until now the door
  answered `500` and logged nothing. For the `busy` it answers before a route while no connection
  to the database can be used (#508), one warning in fixed words. Each kind gets at most one line
  a minute, the next one saying how many it left out, since a request needs no credential to
  reach either answer while a store is failing. No answer changes.
- **Two log lines an operator missed** (`storage.md` §3.7, §3.8; #475): the stop for a database
  that cannot be opened says why in one fixed clause, chosen by the driver's error class or by a
  fixed phrase its text holds: the certificate is not trusted, the certificate is for another
  name, timed out, refused, the name did not resolve, the sign-in was refused, or could not
  connect; a database reached that holds no egzos schema this container may read says only
  that. The driver's own text, which can echo the connection string, is never shown. And a
  backend that logged that the place for deleted bytes is not ready logs once more, as a
  warning so that a door shows it, when it finds the place ready.
- **An owner sets the confirm's window** (`container.md` §8; #117): `step_up.window_seconds` is
  settable with `egzoscore config set`, a whole number of seconds from `0` to the default `300`
  (shorter, never longer), an admin's act recorded by `config.set` and not itself confirmed; `0`
  makes every human-only act ask. The window is read from the container as it stands at each act
  (still rounded up to whole minutes), else the 300 s default. `EGZOS_STEP_UP_WINDOW_SECONDS`, set
  to a number, now only shortens that window for one process (it used to replace the default, so a
  value above 300 now gives 300); nothing writes it and `config get` does not show it. No window
  opens when the page pressed on (the tap's or the lifeboat's) said none would, and one that
  opens lasts no longer than that page said.
- **A token that lacks the capability is refused as a scope that is absent** (`capabilities.md` §6
  clause 1; #169): `Store.add` without `remember`, `NodeService.create` of a container above the
  floor without `admin`, and the MCP tool `egzos_remember` without `remember` now answer "scope not
  found", as for an absent or uncovered scope, instead of naming the capability. The command line
  prints that text too.
- **An approved agent's file is kept at once** (`rest.md` §4.4 item 3, §4.7, §6; `storage.md` §4;
  #405): an agent's or a client container `Token`'s file is promoted with its item, `blob.put`
  appended, and stays unverified and the agent's; it holds no slot of its person's 16 and counts
  toward the agent's bound. Trust reads the upload's record, a copy's through its chain of
  sources. `egzos_upload_finish` answers `"served": false` as `egzos_add_file` does, and both say
  whether keep runs here. On sqlite, and on Postgres once the owner's schema step has run; until
  then an agent's file is staged as before. Files written before keep stay staged.
- **A body a route may go without is read under the door's one bound** (`rest.md` §3; #405): at
  most 256 KiB, as every other JSON body at the REST door; one declared longer answers
  `invalid_request` before a byte is read.
- **A receiving mark carries a lease** (`rest.md` §4.4 item 2; #405): a transfer's receiving
  mark carries a lease that the door reading its body renews; the mark lapses at its cut-off or a
  minute after its door last renewed it.
- **The door takes an upload's body a piece at a time** (`rest.md` §4.4 item 2; `storage.md`
  §3.6, §4; #283): on both routes, an upload's body is read, hashed and written a piece at a time
  under its transfer's own name, so the door holds a few pieces of a body at once, whatever its
  size; a body of the wrong length or hash is deleted at its end. A request that is answered, on a
  store that works, gets the answer and the entry it got before.
- **A download is read once and sent a piece at a time** (`rest.md` §6, `storage.md` §4, v0.7
  §AU; #564). `GET /v1/blobs/<sha256>` reads 1 MiB at a time off the door's loop, hashing as it
  reads, and answers with a `Content-Length`. Bytes that are not there, and a file of one piece
  or less that does not hash to its address, are refused before a byte is sent, as before. A
  longer file goes out as it is read, `blob.pull` first, its last piece held back until the whole
  has hashed; else a `context.fetch` with `check: 8` follows and the body ends short.
- **`egzoscore connect --apply` says when it replaced an entry** (#397): where Claude Code had an
  `egzos` entry, one more line says it was replaced and that the token it held stays live until
  `egzoscore token revoke`; the `--json` answer carries `"replaced": true`. A `claude mcp add`
  that fails ends the command with its status in fixed words, never the command it ran, and the
  token minted for it is revoked.
- **`egzoscore grant ls` writes `[revoked]` right after a row's id** (`identity.md` §4): on an
  agent's row after its client id, on a person's grant after its `sub`, in place of `REVOKED` at
  the row's end; the mark sits right after the id, as on the terminal rows.
- **The contracts record what already runs** (no behaviour changes): `storage.md` §2 marks the
  same-second tie-break `(created_at DESC, id DESC)` running on both backends (#326). `rest.md`
  says `GET /v1/find` with an empty or absent `q` answers every item a search shows the token,
  never a `400` (§4.1, #356); that where the consent page denies it tells the provider to deny,
  and whatever it refuses it stays and never navigates to the client's redirect (§4.3, #379); and
  that the confirm speaks the WebAuthn Level 3 JSON forms and a gated `DELETE` carries `confirm`
  in its body alone (§4.2, §4.3, #374). `container.md` §4 and §7 replace two `TODO(a1p)`
  paragraphs: a refusal without `fetch` carries `withheld: 0`, and a node is created only under a
  parent the token covers (#486).
- **More of what already runs is in the contracts** (no behaviour changes): a move's trust status
  and `details.reset` (#121), the grant routes' act names, `revokes` keys and `sub` rule (#299),
  staged deletes after the COMMIT (#351), and `egzoscore` where a verb is this program's alone
  (#395).
- **The identity contract no longer speaks of the stand-in origin as current** (`identity.md` §2,
  §3a; #382, no behaviour changes): egzos.io was bought on 2026-11-12, which ended the stand-in
  v0.7 §AE set until then. §3a says so with the date, and the `identity.browser_origins` row
  loses its "while the stand-in holds" sentence.

### Fixed

- **A failed COMMIT leaves no block open, and one refused as busy answers busy** (`storage.md`
  §3.6): sqlite can leave the block open behind a COMMIT that failed, and the file's lock with
  it, until the connection's next block; it is now rolled back before the failure is raised,
  whatever failed. Where the COMMIT failed because the file was still locked past the writer's
  bound, `StorageBusy` is raised, as for a lock not taken, where the door answered `internal`.
  On Postgres a COMMIT refused as a serialization failure or a deadlock, with the connection
  still up, is `StorageBusy` too. Any other refusal of a COMMIT stays the backend's own failure,
  and a rollback that fails behind a failed COMMIT never replaces the COMMIT's own failure.
- **Work queued for after a commit cannot fail the act it follows** (`storage.md` §3.6; #351):
  a function queued to run once a block has committed that raised would stop everything queued
  behind it, and its failure would reach a caller whose act had already committed. None queued
  today is known to raise; the block now holds it for any. Each runs on its own: one that fails
  is logged by the kind of its failure alone, and the next still runs. A stop of the process
  still stops.
- **The walk for staged bytes takes each chain of copies once**: deciding whether an address's
  bytes are still staged, at a removal, a discard, a release and the sweep at open, walked every
  item's chain of sources afresh, so the work grew with the square of a chain's length, under
  the lock that holds every other write. Each item's walk now remembers how it ended. A chain
  of sources that comes back on itself ended no walk; it is now not read, and the bytes are
  kept.
- **An agent's open no longer fails where a stored item cannot be read** (`rest.md` §4.4 item 1):
  the bound on an agent's kept bytes reads the items that name its files' addresses, and a
  stored item whose document could not be read ended the open with `500`, for every agent that
  had saved a file. Every upload the agent wrote then counts as still held until the item can be
  read: never less than the true count, so an agent under the bound so counted keeps saving and
  one past it is refused as any other. The kind of the failure is logged once, with nothing of
  the item's text. A file's removal on a store without the index of items by address keeps the
  bytes in the same case, where it failed.
- **`egzoscore web` opens in Safari** (#205): the hand-off that gives the browser its session on
  the launch's private `<random>.localhost` address now answers with a small page that moves on
  to `/` by itself, where it answered with a redirect. WebKit leaves a `SameSite=Strict` cookie
  out of the request a redirect makes when the browser came by a redirect from another site, so
  Safari was handed the session and then shown "Nothing here". The cookie, the single-use launch
  key and the single-use hand-off are unchanged. A browser that goes back to the hand-off's
  address with its session is sent on to `/`.
- **A quarantine reaches every generation derived from the item** (`container.md` §5, #486):
  quarantining an item quarantines each item derived from it, each item derived from one of those,
  and so on, with reason `derived from <id>`, the id of the item the quarantine was made on. An
  item already quarantined keeps its own reason and a deleted item is not written again, and what
  was derived from either is reached through it; a chain of sources that comes back on itself is
  walked once. The one `trust.quarantine` entry carries every affected id. Before, the sweep
  stopped at the items derived directly from the quarantined one, so an item derived from one of
  those kept its status.
- **One record that cannot be read no longer stops the pass for deleted bytes** (`storage.md`
  §3.8, §4): `deleted_due` and `deleted_unsettled` hand each record's document as it is stored,
  and the pass parses each in the block that takes it. A record whose document cannot be read is
  counted by the kind of its failure and left as it is, neither settled nor purged, at every
  pass that lists it, and the records around it are settled and purged as they are due. Before, one such row
  made its whole list unreadable, so the pass ended and nothing was deleted for good until the
  row was repaired.
- **`ls` and `find` rows name the place's path in `--json`** (#524): each row keeps `scope`, the
  id of the place the item is in, and gains `path`, that place's path, as `cd` and `pwd` answer
  both. The rows were written to carry the path under `scope`, where the item's own field of that
  name replaced it, so a reader of the JSON got the id and never the path the text shows. `ls`
  also works each place's path out once for a listing, where it read the place's parents twice
  for every item.
- **A parked proposal shows its two places as they stand now** (`rest.md` §4.1's `<proposal>`,
  §4.5): `GET /v1/pending`, `egzoscore trust pending`, `egzoscore mv`'s gate line, the line after
  a decision, the lifeboat's pending page and the page a person decides on render `from_path`
  and `to_path` from the proposal's ids when they show it, so a place renamed since it was parked
  shows the name it bears; an end whose place is gone shows no name. What a proposal stores, its
  manifest and the decision on its ids are unchanged.
- **A busy store on the tap page answers `busy`** (`rest.md` §3): a decision made on the tap page,
  the command line's or the one the lifeboat hosts for a promote, that meets a busy store (its
  write lock not taken in time) now
  answers `503` with `Retry-After: 1` on the tap's own page, with its error line unchanged
  ("That didn't go through. Nothing changed. Try again."), back at ready and still live for
  another press, where it answered `200`. The act is not carried out; the presence check is on
  the chain as after any failed act, when the chain can take it. Every other failure keeps `200`.
- **The lifeboat and `trust pending` answer as the door does** (`rest.md` §3; #338): a U+0000,
  or a string that is not well-formed Unicode, in a lifeboat path, query or posted form gets the
  uniform not-found page on every route, before any route's work, where some answered the
  generic error card; a busy store answers `503` with `Retry-After: 1` on the error card, its
  words unchanged, on a read and on an act the lifeboat's own pages perform: a read records
  nothing and the act is not carried out. A decision made on the tap page keeps the tap's own
  error line, as before. `egzoscore trust pending` shows
  the four parts `GET /v1/pending` serves (`rest.md` §4.1 item 9; #497), by the door's own
  function: with the items and proposals, the uploads never written into an item and the files
  staged past retention, each narrowed as the door narrows it, in `--json` under the door's keys,
  and named in the read it records.
- **A move, a quarantine and a tombstone move the item's `lifecycle.version`** (`context-item.md`
  §6; #305): each raises it by one and sets `updated_at`, once for each item it changes: a
  quarantine's derived copies too, and each item a place's removal tombstones, in the write that
  changes the item. A refused, parked or repeated act moves neither. Before, only a promote moved
  the version, and a move only `updated_at`.
- **The postgres backend opens a new connection once its own has ended** (`storage.md` §3.6,
  `rest.md` §3; #420): after a database restart, a failover or an idle connection closed on the
  way, the next request works again instead of every request answering `500` until a restart. A
  read outside a block is run once more; a write in which a statement before its COMMIT finds the
  connection ended answers `503` `busy`, nothing written; one whose COMMIT finds it ended answers
  `500` `internal`, its outcome not known. Nothing that could write is ever sent twice. A new
  connection is checked against the home's binding first (`storage.md` §3.7): a database put back
  in time or swapped stops the container's use of it, `500`. Connecting waits at most 5 seconds,
  and after a failed attempt no new one is made for 5 seconds.
- **A request made while the database cannot be reached answers `busy`** (`rest.md` §3,
  `storage.md` §3.6; #508): while the postgres backend could open no new connection (a failed
  attempt, and the 5 seconds after it in which none is made), every request answered `500`
  `internal`, since each one's first read (the allowed origins, or the throttle's counters) failed
  before any block was reached. Such a read now raises `StorageAway`, and the door answers it
  `503` `busy` with `Retry-After: 1` where no route has run, to every caller alike, nothing
  written. Inside a route it stays `500`, as do a COMMIT whose outcome is not known and a
  container its binding stopped. A failure reading the allowed origins, for a request that names
  an `Origin`, now gets the door's own `500` with its four headers, where it got the framework's
  page.
- **A file of 0 bytes is saved on an object store** (`rest.md` §4.4 item 1; `storage.md` §4;
  #473): where a service answers a HEAD of an empty object with no length, the object store asks
  whether a key is there, and how long it is, by a read of at most one byte, and writes 0 bytes
  where it would copy them; a file with bytes takes every step as before.
- **`egzoscore` and the MCP tools answer an unexpected failure `internal`** (`rest.md` §3; #338):
  the command line exits 1 with `Error: internal` (`{"error": "internal"}` for `--json`), and a tool
  call ends with `internal` in its error result, never a traceback or the exception's message. The
  log gets one error line naming the exception's class (and, for a tool, the tool), and the frames
  at debug, never the message. Every other answer is as before.
- **`egzoscore trust pending` shows a token only what it covers or decides over**
  (`capabilities.md` §6; #275): an unverified item where the token covers its place, and a
  proposal it decides over, as `GET /v1/pending` serves them (`rest.md` §4.1 item 9); the rest is
  absent, and the entry lists what was shown.
- **`egzoscore ls` needs `fetch`** (`capabilities.md` §6; #275): a token without it gets what a
  token covering nothing gets, "scope not found" for a named scope and an empty capture queue,
  with the same entries.
- **`egzoscore credential rm` reads the credential again under the lock** (`rest.md` §4.3; #328):
  as the door's removal does; of two removals racing, one records a removal and the other answers
  "no credential with that id".
- **`egzos_remember` refuses an empty text as the door does** (`rest.md` §4.7; #428): an empty text
  and one over the door's limit get `invalid_request`, saving and recording nothing, as
  `POST /v1/items` does.
- **A small text file whose bytes are not valid UTF-8 reads back whole** (`context-item.md` §3,
  `rest.md` §6 item 1; #407): such a file (Windows-1252 or UTF-16 text, a cut multi-byte
  sequence) is written with no `inline`. `GET /v1/items/{id}`, `GET /v1/fetch` and `egzos_get`
  serve it with a grant that redeems to the bytes written, and no answer carries a lossy
  `inline`. An item written before keeps its record; every read leaves its lossy `inline` off,
  so no migration is needed, and a copy of it stores none.

## [0.3.0] — files through the MCP door, and a place for deleted bytes (2026-11-28)

### Added

- **An agent's kept bytes are bounded** (`rest.md` §4.4 item 1, §4.6, §4.7; `container.md` §8;
  #405): `blobs.agent_kept_max_bytes` (default 1 GiB; an admin may change it) bounds what the
  uploads one agent opened keep, counted per agent across its registrations, under the lock with
  the open. An open past it answers `429` `too_many_bytes`, the tools' `too_many_bytes`; one whose
  size alone passes it is the `400` of a size past `upload_max_bytes`, and `egzos_upload_open`'s
  `too_big` names the smaller limit. `GET /v1/limits` and `egzos_limits` serve it.
- **The MCP door's upload tools** (`rest.md` §4.7; #405): `egzos_upload_open` answers `put_url`
  on the door's public origin, or, where none can be given, opens nothing; `egzos_upload_address`
  and `egzos_upload_discard` take only the caller's own upload. The file tools' descriptions name
  the limits in force when the list is served. `egzos_upload_finish` saves the file once its bytes
  arrived at `put_url`; an agent's file stays staged until its person decides on it. Each upload
  tool appends what its route appends, nothing more.
- **An upload's address delivers its bytes at the door** (`rest.md` §2 items 5
  and 7, §3, §4.4 item 2a; #405): a `PUT /v1/uploads/{id}` with no `Authorization` header and any
  of the address's parameters is read as an address, with no bearer, and checks 1 to 6 run before
  a byte of the body is read, each answering §3's one refusal. A malformed or forged address is
  counted by the throttle and tallied under `forged`; one refused at checks 3 to 6 appends
  `context.fetch` with the check and the upload's id, attributed to its opener, and counts in the
  opener's bucket, and while that bucket holds its addresses are refused unspent and untraced.
  Check 4 spends the address. The transfer is then admitted, read and staged as a bearer `PUT`'s
  is, with its answers and `upload.put` entries, attributed to the opener, and cut off 900 seconds
  after the address's `expires_at`; an upload whose hour passes meanwhile still gets its bytes,
  counted against its person's 16 again where it held no slot before them. A discard ends a
  running transfer's read within a second where it reaches the door reading it, and at its last
  step or its cut-off where it reaches another, the read held until then; that transfer is
  refused as check 5 refuses, and where that step finds the store busy, answers busy and has its
  mark cleared at a later step. An opener granted in its address's own second is the one it
  named. A `PUT` that carries the header is answered as before. `POST /v1/uploads` now answers
  `put_url`, on the container's public origin and never a forwarded header's, and
  `put_expires_at`, 900 seconds on; where the key signs nothing the upload still opens, with
  neither. `POST /v1/uploads/{id}/address`, with no body and no query, hands its opener a fresh
  address, appending nothing, while the upload is its own, live with 900 seconds left, its bytes
  not arrived, and `remember` is still held on its scope; any other case is §3's one refusal and
  §4's probe. An earlier address stays good.
- **The schema step for the place for deleted bytes** (`storage.md` §3.7, §4, v0.7 §AN; #405):
  `upgrade_schema` gives a postgres schema made before it the place's objects, as the owner from
  outside the container, each part under the container's write lock, saying what it made and how
  long it held; run again it changes nothing, and it refuses where another role would hold anything
  on them. `downgrade_schema` takes them away until the first record or an agent's kept file. A new
  schema, and every sqlite open, has them already. Nothing reads them yet. The undo refuses,
  dropping nothing, where a relation of another kind holds one of the step's names; an index of
  its name is dropped whatever its definition. A sqlite open makes again a place index held with
  another definition, keeping every record.
- **Detection and the indexed lookups of the place for deleted bytes** (`storage.md` §2, §3.4,
  §3.8, §4; #405): `deleted_ready` says whether a store holds every object the place needs, by
  definition, valid and granted, and logs the missing piece by kind. `items_naming` (every item
  naming an address) and `upload_of` (an item's upload) read their index, or raise `NotIndexed`
  and read nothing. Nothing calls them yet. Every index of the place orders its text byte-wise,
  on Postgres too, and `upload_of` and `copy_entry` compare the same way.
- **The record of a deleted address, and who made a copy** (`storage.md` §3.8, §4; #405): one
  record per address, replaced in place and never deleted, read back as written; the records due
  and those not settled are read from their own indexes, the records due by time, then address.
  `copy_entry` finds the `item.copy` a copy starts with from the chain's index, and `agent_copy`
  reads an agent's copy from it alone: a
  `client` principal, an `agent:` actor and the person its grant acted for. A copy a person made,
  approved or confirmed, or a client container `Token` made, is not an agent's. Nothing calls them
  yet.
- **What holds an address, and which removed file is an agent's** (`storage.md` §4; #405):
  `held` reads (c) from the place's lookups alone, `agent_file` walks a removed item's chain of
  sources for (a) and (b), and `deletable` asks both, keeping the bytes, with one log line naming
  the kind of error, where any of it cannot be read. `agent_kept` reads the opener as the uploads'
  own count does, its recorded actor that agent's own; the schema step's undo refuses as before. A
  copy a failed `egzos_add_file` left is now kept by exactly what storage.md §4 says holds an
  address, where the place is there. The postgres lookups name the container's own schema.
- **A removed agent's file sends its bytes to the place for deleted bytes** (`storage.md` §4,
  `rest.md` §4, `events.md` §1; #405): where a person removes an agent's kept file that no person
  promoted and nothing else holds its address, at the door or with `egzos rm`, the bytes are
  copied whole to `deleted/<hash>` in the removal's own step, recorded with a `purge_after` 30 days
  after it, and `blob.delete` is appended. Bytes the promoted store lost, or that do not hash to
  their address, move nothing; a copy that fails answers busy and writes nothing; a lookup that
  fails keeps the bytes and the removal lands. The answer is the same either way. On postgres,
  nothing moves until the owner's schema step has run.
- **The promoted copy of a removed agent's file goes after the removal commits** (`storage.md`
  §4; #405): in a short block under the lock, the copy in the promoted store is deleted where
  nothing holds its address by then and its copy in `deleted/` is there, and the record is marked
  settled whether it went or was kept; nothing is appended. A write of the same bytes before that
  block keeps them. Where that block fails, the lock busy, a lookup or the store's delete, it is
  logged, the record stays not settled for the pass to come, the removal still answers as it did,
  and work queued after it still runs. On postgres, once the owner's schema step has run.
- **Removed agents' bytes are deleted for good at the first open 30 days after their latest
  removal** (`storage.md` §4, `events.md`; #405): at every open a pass settles each record not
  settled, then marks each record whose `purge_after` has passed purged, appends `blob.purge` with
  the remover's actor and principal and the latest `blob.delete`'s `seq`, and deletes its copy from
  `deleted/` after the COMMIT, unless a removal since has kept it. Each record is taken in a short
  block of its own; a record that cannot be settled is never purged, and one that fails is left for
  the next pass, logged once a run by kind; a list that cannot be read ends the run, logged once. A
  container says once an open that the place is not ready. The copies no record names are later
  work. On postgres, once the owner's schema step has run.
- **The pass for deleted bytes runs every 12 hours while a door runs** (`storage.md` §4; #405):
  the REST door, with `/mcp`, and the lifeboat run the pass on their own event loop as a task of
  its own, each time 12 hours have gone by on the wall clock, a machine's sleep counted, so a
  container that stays up deletes removed agents' bytes 30 days on without a reopen.
  It lets the door's other work run after each record's blocks, never inside one; one container
  runs one pass at a time; a pass that fails is logged by kind and runs again at the next turn; the
  door's end cancels it between records. A delete after a purge's COMMIT that does not take the
  lock in time now ends the pass after its record, as the lock not taken does anywhere in it. Where the place is not ready it does nothing, said once
  an open. The stdio door does not run it yet. On postgres, once the owner's schema step has run.
- **A removal checks its bytes a piece at a time** (`storage.md` §4; #405): a removal that sends
  an agent's kept file's bytes to the place for deleted bytes checks them in its step a piece at a
  time, holding none of them in memory. No answer or entry changes.
- **A terminal may say what kind of machine it is** (`rest.md` §4.3, `identity.md` §8; #394):
  `POST /v1/terminals` takes an optional `machine` line beside the name, held to the name's rule
  and kept as the terminal's own claim. A terminal that gave one is listed with it
  (`GET /v1/terminals`); the confirm that registers it shows the line and is bound to it; and
  nothing is decided on it.
- **Renaming, in the contract** (`rest.md` §4.5–§4.6, v0.7 §AK; #404, #360): a person renames an
  item (`PATCH /v1/items/{id}`; a verified or promoted item with the confirm) or a project or a
  thread (`PATCH /v1/scopes/{id}`; the container's admin's act, with the confirm: its id stays, a
  path names whatever bears the name now, nothing redirects from an old name, and the name it frees
  may be borne by a place anyone covering a parent makes, a person or an agent, so a client keeps
  ids; a path beneath the place shows its new name at once, and so that it was renamed
  and when, as the Chief decided). A confirm on an item, an
  approve of a proposal that names it included, is bound to the item's version, scope and trust
  status, and a rename moves the version in the same step as its write; the item rename is served
  only where both hold. A proposal's paths are shown from its ids as they stand, and the place
  rename is served only so. A place's name, on any surface, holds no `/`, no `:`, and no control,
  line-break or bidirectional-control character, and is never `*`. `GET /v1/limits` says which of
  these a container serves, with its upload limits. Removing a place follows in its own change. Not
  running until the code lands.
- **A place's name keeps its shape where it is made** (`rest.md` §4.5, `container.md` §2, v0.7
  §AK): `POST /v1/scopes`, `egzoscore mk` and `NodeService.create` refuse a name that is empty,
  longer than 255 characters, `*`, or holds a `/`, a `:`, a control, line- or paragraph-separator,
  bidirectional-control character or lone surrogate (the door with `400` before any lookup, `mk`
  with `invalid_request`); pure capture writes `/` and `:` as `-`, drops those characters, keeps
  40, and names a thread left with nothing, or only `*`, by its item's id. Names given before stay.
- **`GET /v1/limits`** (`rest.md` §4.6, v0.7 §AK; #360): any valid token, an agent's included, reads
  the contract's version (`"1.1"`), the words for what this door serves beyond release 0.2.0
  (`terminals.machine` today) and the upload limits (`upload_max_bytes`, `inline_max_bytes`,
  `uploads_held_max`), as one `context.fetch` with `read: limits`; a parameter is `400`.
- **An agent's terms at the door** (`rest.md` §4.3, v0.7 §AM; #377): on `POST /v1/agents` a scope
  is `"*"` alone or has the form of a node id and is read as an id alone (`"*"` beside another
  entry, a path tail or any other string is `400`); the first leg answers `terms` beside
  `registers`, and `replaces` where a live registration of that client already serves the caller,
  each also on its `context.fetch`; the challenge is bound to both, so a registration that appears,
  ends or changes between the legs is `mismatch`; the second leg finds each place again by its id
  under the lock and registers nothing where one is gone; and `identity.grant` carries
  `details.replaces`.
- **`GET /v1/grant`** (`rest.md` §4.3, §4.6, v0.7 §AM; #377): a person signed in through this
  container's own client reads their own grant, `{"grant": {"capabilities", "scopes"}}`, each scope
  a node id that exists or `"*"`, and nothing of any other grant; an agent, a container `Token` and
  a registered terminal's token get the one refusal and its probe; a parameter is `400` to every
  caller alike; one `context.fetch` with `read: grant`. It lands after every rule it needs, and
  `GET /v1/limits` now names `grants.own`.
- **An agent gets what its person ticks, in the contract** (`rest.md` §4.3, §4.6, `identity.md`
  §3a, §4, §5, §8, v0.7 §AM; #377): an agent registration's capabilities and places, or the whole
  container as one choice of its own, are the person's own choice on the consent page, within their
  grant; the provider's own scopes give nothing here. `GET /v1/grant` serves a signed-in person
  their own grant (their capabilities and the node ids their grant names), so the page can list
  what is theirs to give; `GET /v1/limits` names `grants.own` where it is served. An agent chosen
  for again replaces what it had, and its first leg is to show what is replaced. The page tells the
  person in fixed words that the agent signs in to this cloud as them within what they tick and can
  read their account's record at the sign-in provider; the consent page approves an agent only
  while two dated records of the operator's stand: that the identity project gives an agent's token
  nothing more, and that a live test at the provider passed against the release it runs. The door
  checks neither. Place names on the choose step are drawn as untrusted display, and the step waits
  on §4.5's rule on a place's name. The door already refuses terms wider than the person's grant,
  before the confirm and again inside it, and binds the confirm to the terms. The read, the terms
  the first leg says it bound, and what a registration replaces are not running until their code
  lands, which they do together and only after §4.5's rule on a place's name runs.

- **`egzos_places`** (`rest.md` §4.1 item 5; #415): an agent lists the places it may use over MCP,
  as `GET /v1/scopes` lists them, so it can find a place's exact name and path before it saves or
  fetches. With no `under`, an agent given particular places is shown every one of them.
- **`egzos_limits`, and each file named on `egzos_fetch`** (`rest.md` §4.6, §4.7, v0.7 §AL;
  #405): an agent reads `GET /v1/limits`' answer over MCP, appending the same read; each block
  `egzos_fetch` serves names its writer (`by`) and, for a file, its `name`, `mime`, `size` and
  `sha256`, keys `GET /v1/fetch` already serves the same caller; and every tool reads an argument
  by its exact JSON type, so a `"5"`, a `5.0` or a `true` is never an integer and a null, a list or
  an object never a string: `invalid_request`, before any lookup.
- **`egzos_get`, with a one-time download address** (`rest.md` §4.7, §6, `context-item.md` §3,
  v0.7 §AL; #405): an agent reads one item by its id over MCP as `GET /v1/items/{id}` serves it,
  one block and one read, and an item it may not read answers as an absent one. A file whose bytes
  do not ride inline carries `download`, Trust's grant written on the container's public origin:
  good once, for five minutes. Over stdio with no `identity.origin` no grant is asked for, an
  agent's file is served with no `download` until its person promotes it, and `egzos_fetch` still
  carries none.
- **File names, and an agent's uploads with no bytes yet** (`rest.md` §4.4 item 1, §4.6, v0.7 §AL;
  #405): an upload's open refuses a name holding a control, line-separator or bidi-control
  character with `400`, before any lookup, and the owner's local add of a file does the same. An
  agent's upload holds no slot of its person's 16 until its bytes arrive; an agent holds at most 4
  such uploads, a 5th open answering `429` `too_many_uploads`, and its bytes are refused with that
  `429` while its person holds 16, the upload staying open to try again. `GET /v1/limits` and
  `egzos_limits` name the 4 as `agent_uploads_held_max`.
- **`egzos_add_file`, a small file in one call** (`rest.md` §4.4, §4.6, §4.7, v0.7 §AL, §AN; #405):
  an agent saves a file of up to 131,072 bytes, carried in the call as standard base64, as the
  upload routes' open, bytes and item in one step under their checks; malformed base64 is
  `invalid_request`, a larger file `too_big`, and a failed call leaves no upload, item or entry,
  and no bytes but those an item holds. Until keep runs, an agent's file is staged and holds one
  of its person's 16; the limits name `file_call_max_bytes`.

- **Files through the MCP door, in the contract** (`rest.md` §4.4, §4.6, §4.7, v0.7 §AL; #405): an
  agent saves a file of up to 128 KiB in one call (`egzos_add_file`), or a file of any kind up to
  the upload limit through `egzos_upload_open`, a single-use address its own code sends the bytes
  to (`PUT /v1/uploads/{id}` with no bearer; a fresh one from `POST /v1/uploads/{id}/address`), and
  `egzos_upload_finish`; it reads a file back with `egzos_get`, which carries a one-time download
  address, while `egzos_fetch` names an artifact's file and its writer and mints none; and
  `egzos_limits` serves it the limits in force. An approved agent's file is kept at once in a place
  its terms cover, the agent's and unverified, within a per-agent bound
  (`blobs.agent_kept_max_bytes`, 1 GiB by default; `too_many_bytes` past it); an agent's upload
  whose bytes have not arrived holds no slot of its person's 16, and an agent holds at most 4 such. A file's name holds no control,
  line-separator or bidi-control character. No tool makes a place. Not running until the code
  lands.

- **A place for deleted bytes, in the contract** (`storage.md` §4, `rest.md` §4.4, `events.md`
  §1–§2, `container.md` §8, v0.7 §AN; #405): when a person removes an agent's kept file that no
  person promoted, and nothing else holds its bytes, they go to a place no read path reaches, are
  kept there 30 days, and are then deleted for good, with `blob.delete` and `blob.purge` on the
  chain. A person's own files and copies, promoted files and staged bytes keep their rules. A `PUT`
  refused during a running transfer, and a stalled transfer cut off, now leave their own trace
  (`receiving`, `stalled`). Not running until the code lands.

- **The blob stores keep the place for deleted bytes** (`storage.md` §4, v0.7 §AN; #405): the
  home's blob directory and an object store keep `deleted/<hash>` beside `sha256/` and `staging/`,
  can copy promoted bytes there whole and delete them from there alone; `get` and `exists` never
  read it. Nothing moves bytes there yet. Answers and entries are unchanged.

### Changed

- **A refusal's trace keeps a name only where it is short plain text** (`rest.md` §4; `events.md` §1;
  #405): the `context.fetch` a refused call appends carries the id or reference it gave, as given,
  where that is text of 1 to 1024 characters with no tab, no newline and no character the door
  writes as its escape; any other is written as `(name not kept)`, so the entry stays bounded, at
  every route, every tool, the address route and a grant's redemption. No answer changes.
- **A blob lands whole and is served only as its address says** (`storage.md` §3.6, §4; #405): the
  home's blob directory writes each blob under a name of its own, flushes it to disk and renames it
  into place, so no reader meets a part-written file, and a crash of the process, or a power loss
  on a disk that keeps a flush, leaves the address as it was or whole and at most a copy the first
  open an hour or more later deletes;
  a `put` over a file of another size at its address writes the blob whole again; bytes that no
  longer hash to their address are never served. A local add of a file writes its bytes inside the
  step that records the item. Answers and entries are unchanged.
- **An upload's bytes are staged outside the lock** (`rest.md` §4.4 item 2a, `storage.md` §3.6, §4;
  #405): a `PUT` to `/v1/uploads/{id}` is hashed and written on a worker thread under a name of the
  transfer's own before the container's write lock is taken. Its answers and entries are unchanged.
- **Each upload transfer is admitted before its body is read** (`rest.md` §4.4 item 2; #405): one
  body at a time per opener, two per person, one for a person's agents together, else `429`
  `too_many_transfers`; a second `PUT` while one runs is `400` (`receiving`); one still reading
  1800 seconds after admission is cut off (`stalled`). The reads are counted from the upload
  records that hold a mark alone (`list_uploads(receiving=True)`, `storage.md` §3.4); the
  open-time sweep leaves a transfer's own copy a minute past its mark's time; bodies are hashed
  and written on two workers of the door's own; and staged bytes of another size at an address
  are replaced when a transfer's copy settles there. On Postgres the owner's schema step
  (`upgrade_schema`) also makes the index those reads are counted through, and `downgrade_schema`
  drops it; when the door ends, the next run's workers are in place before the old ones shut down.
- **The upload's readings, settled** (`rest.md` §2, §4.4, §4.7, `storage.md` §3.5, §4, `events.md`
  §1; a note under v0.7 §AN): an agent's bytes are refused while its person holds 16, counted at
  admission and again when they are recorded; each transfer is admitted before its body is read,
  one at a time per opener, two per person and one for the person's agents together
  (`too_many_transfers`), and a bearer transfer is cut off 1800 seconds after admission; an
  address's last step does not re-check the upload's hour, and its check 6 refuses an opener
  granted again since its issue; `size` is signed only as its decimal string; bytes staged before
  the lock carry a name of the transfer's own; spent records are kept at least 900 seconds. Not
  running until the code lands, but where marked.

- **The provider's scopes, corrected** (`rest.md` §4.3; a note under v0.7 §AM): the sign-in provider
  accepts a fifth scope word, `offline_access`, beside `openid`, `email`, `profile` and `phone`. It
  decides nothing a client receives: the provider hands a client a refresh token with or without
  it. The consent page no longer refuses an authorization for naming it, and its fixed words now
  say that an approved agent stays signed in to this cloud, with no end date of its own, until its
  person or an admin ends its access.
- **The MCP tools say and do what the contract says** (`rest.md` §3, §4.1): a tool call carrying
  an argument the tool does not define answers `invalid_request` before any lookup, as a malformed
  call does; `egzos_remember` takes the kinds `POST /v1/items` takes from a body, so never
  `artifact`; and the three descriptions and the server's instructions say how a place is named
  (`Music/drafts`, names exactly as they are, or an id), where a call starts without one, what
  comes back, and the size limit.

### Fixed

- **Request strings must be well-formed Unicode** (`rest.md` §3): the REST door, the MCP tools and
  the CLI refuse a string anywhere in a request that holds a surrogate code point outside a pair,
  as they refuse U+0000 (`400 invalid_request` before any lookup, `invalid_request` in a tool's
  error result), standard input to `egzoscore add -` included.
- **MCP answers escape control and format characters, as the REST door does** (`rest.md` §4.4
  item 1, §4.7): every MCP tool answer writes each control, format (zero-width, soft hyphen, U+FEFF,
  tag characters and the rest), line- and paragraph-separator character inside its strings as its
  JSON escape, so a title, a tag, a body, a file's name or a place's name reads back to the same
  value and none of those characters reaches a reader raw. The zero-width non-joiner and joiner
  (U+200C, U+200D) keep their characters, as Persian, Indic scripts and emoji sequences need them;
  printable text, accents, CJK and emoji included, keeps its characters. A call to a tool the door
  does not have is answered `Unknown tool`, without the name it was sent. Every other message the
  door sends over stdio and `/mcp` (an echoed id, a protocol error and its data) escapes the same
  characters, `prompts/get`, `resources/read` and a method the door does not have are answered
  `Unknown prompt`, `Unknown resource` and `Method not found` without the name, uri or method, and
  the door's log lines show those characters as escapes. The same class, which now also takes
  every invisible character (Default_Ignorable_Code_Point: variation selectors, Hangul fillers,
  U+034F, the whole tag block) but the text and emoji presentation selectors U+FE0E and U+FE0F, is
  what the command line prints as escapes, in words and with `--json`, with the presence page's
  error line, and the message, traceback and stack of every `mcp` and `egzos` log record are
  escaped on whichever handler they reach. The presence page, where a person confirms an act, and
  the lifeboat's pages (`egzoscore web`) draw the same class as escapes in every value that came
  from an item, a file, a place, a proposal, a token's name or a request (a surrogate held in
  stored text, which the lifeboat drew as U+FFFD, now shows as its escape too), while a link, a
  form action and a form value keep their characters, so each leads and submits what it did.

## [0.2.0] — the door opens, and the package becomes egzoscore (2026-11-15)

### Added

- **`egzoscore serve` can sit behind a host's TLS-terminating proxy** (`EGZOS_EDGE_PROXY=1`), on a
  private address and with an https `identity.origin`.
- **The container verifies sign-ins from your identity provider** (Supabase Auth, or a self-hosted
  one): `spec/contracts/identity.md` §3's seven checks, in order, with PyJWT. A person signs in
  once, at egzos.io; the token is bound to this one container, and what it may do is the grant
  written here. An agent's token is admitted only through a registration the person it serves made.
- **`egzoscore link --issuer … --client-id … --sub …`** links the container to the provider and grants
  your provider user everything here. The owner token keeps working, as the way back in.
- **`egzoscore config get` / `config set`** for the provider keys (`identity.*`), each change recorded
  as `config.set`; **`egzoscore grant ls` / `grant rm`** for who may sign in. The last admin grant over
  the whole container cannot be revoked.
- Granted people and agents count in an item's audience, so moving something where a granted
  person would newly see it stops at the gate, as it does for a minted token.
- **The REST door, `egzoscore serve --http`** (`spec/contracts/rest.md`): `/v1/fetch`, `/v1/find`,
  `/v1/items/{id}`, `/v1/inbox`, `/v1/scopes` and `/v1/pending` to read, and `POST /v1/items` and
  `POST /v1/scopes` to write. It accepts a container token or a provider sign-in. It answers CORS
  for egzos.io (`identity.browser_origins`). Every refusal is one `404`, every unauthenticated
  request one `401`, and a sweep is throttled and tallied on the chain. Plain HTTP only on
  loopback; anywhere else, `--tls-cert` and `--tls-key`.
- **The confirm at the door** (`rest.md` §4.2): a move or copy that someone new would see, and
  approve, deny and promote, ask first. The first answer shows who would newly see it and issues a
  one-time challenge; the second spends it with a proof, and the act lands in the same transaction.
  An agent's widening move or copy still parks for a person to decide.
- **Face ID / Touch ID for the confirm** (`rest.md` §4.3, `identity.md` §5): register a device's
  WebAuthn credential at `/v1/credentials`, and confirm with it. Once a person has a credential,
  the button is refused for them, so a stolen session cannot skip the biometric; adding a second
  credential needs the first one's biometric, and removing one needs a biometric, never the button.
  A first credential needs the button and a sign-in under five minutes old. The owner's recovery
  path is `egzoscore credential ls` / `credential rm`. Verified with the maintained `webauthn` library.
- **Grants at the door** (`rest.md` §4.3): an admin signed in at the provider lists who may sign in
  (`GET /v1/grants`), grants a person access (`POST /v1/grants`: a role or capabilities, over
  scopes named by id or path, never beyond the admin's own) and ends a person's access (`DELETE
  /v1/grants/{sub}`). Granting takes the confirm, which shows who would newly see something, and so
  does ending someone else's access, which shows whose access ends and every agent it takes with
  it; ending your own does not. With the button, both also need a sign-in under five minutes old.
  The last grant holding `admin` over the whole container is never revoked, nor re-granted anything
  short of that. Revoking a grant, here or with `egzoscore grant rm`, also revokes every agent serving
  that person, each on the record, so a later grant starts with no agents.
- **Agents at the door** (`rest.md` §4.3): a person signed in at the provider lists the agents
  serving them, with when each last acted for them (`GET /v1/agents`; an admin over the whole
  container sees everyone's), and registers one to serve themselves (`POST /v1/agents`, from the
  consent page). Registering takes the confirm, which names the agent; a registration never
  reaches beyond the person's own grant, and with the button registering needs a sign-in under
  five minutes old. An authorization registers one agent, once; a person holds at most 16. The
  person an agent serves ends it at once (`DELETE /v1/agents/{client_id}`); an admin ending one
  that serves someone else takes the confirm, which names the agent and whom it serves, and with
  the button a sign-in under five minutes old. Either reads what an agent did for that person,
  newest first (`GET /v1/agents/{client_id}/log`): only what the reader's grant covers today,
  never a refusal, and never an entry's details.
- **Terminals at the door** (`rest.md` §4.3, v0.7 §AJ): each terminal a person signs in at is a
  client of its own at the provider, and the container keeps it as that person's own. The person
  registers it from a browser with the confirm, which names it (`POST /v1/terminals`); it holds no
  capabilities or scopes, and its token holds the person's grant as it stands at each request.
  What is done at a terminal is on the chain under the person, with the terminal named beside
  them. A person lists their terminals with when each was last used (`GET /v1/terminals`, the
  ended ones with `ended=1`), reads what was done through one, newest first
  (`GET /v1/terminals/{client_id}/log`), and ends one at once (`DELETE /v1/terminals/{client_id}`);
  an admin ending one that serves someone else takes the confirm. An ended terminal's next request
  is refused, and it never returns. A terminal's token gives no one access and concludes no
  confirm. A person holds at most 16.
- **Copy** beside move (v0.7 §V): a new, unverified item derived from the source, through the
  same gate.
- **Upload artifacts at the door** (`rest.md` §4.4): open an upload (`POST /v1/uploads`), send its
  bytes (`PUT /v1/uploads/{id}`, checked for length and sha256), then write the item (`POST
  /v1/items` with `kind: artifact`). A person's file is stored at once; an agent's stays staged and
  unreadable until a person promotes it. Nothing staged is deleted on a timer: an upload that
  expired with its bytes sent is listed under `uploads` in `/v1/pending` until its opener, the
  person an agent opener serves, or an admin discards it (`DELETE /v1/uploads/{id}`), and an agent's
  file still waiting after `blobs.staging_retention_days` is listed under `staged`. A person and
  every agent serving them share one cap, and each container token keeps its own: at most 16 uploads
  nobody has decided on; `blobs.upload_max_bytes` (100 MiB) caps each.
- **Tombstone an item** (`rest.md` §4): `DELETE /v1/items/{id}`, for a person holding `organize`
  where the item sits, never an agent. An item nobody has promoted goes at once, so a person can
  turn down an agent's file without promoting it: its staged bytes go with it, unless another
  upload or staged item holds the same bytes, and its upload slot frees. An item a person promoted
  takes the confirm first. Promoted bytes are never deleted, and the inbox thread a capture opened
  keeps its name. `egzoscore rm <id>` does the same with the owner token for an item nobody promoted;
  a promoted item goes only at the door, with the confirm.
- **Agents connect over the internet: MCP over Streamable HTTP at `/mcp`** (`identity.md` §7), on
  the door `egzoscore serve --http` opens. The same tools as `serve --mcp`, run as the bearer the door
  verified: an agent's sign-in reaches only what both its registration and its user's grant
  cover, and what it reads is on the chain under its name and the user's. The `401` names
  `/.well-known/oauth-protected-resource`, which tells a client where to sign in. It is stateless
  and holds no stream open, so there is no session for anyone else to pick up, and it shares the
  door's throttle and body limit. Built on the MCP SDK's transport. MCP over stdio is unchanged.
  Behind a TLS-terminating proxy or on a wildcard address, set **`identity.origin`** to the origin
  clients reach, written as a browser sends it (`egzoscore config set identity.origin https://…`), and
  the metadata and the `401` name it instead of the origin `serve` binds (#294);
  `identity.browser_origins` entries are held to the same form. The metadata is never throttled,
  and with no provider linked it names no authorization server at all. `/mcp` answers CORS as
  `/v1/` does, its preflight included, and a `GET` or `DELETE` there answers `405` with
  `Allow: POST`. A person's own sign-in works at `/mcp` too: no MCP tool does anything only a
  person may do. The owner's CLI token does not: at `/mcp` it is answered as no credential. Whoever holds a person's token can use it at `/v1/` as well, so give one to an
  MCP client only as you would to any software (registering Face ID / Touch ID, or setting
  `confirm.allow_button` to `false`, keeps the button out of its reach).
- **An ambiguous scope reference names its matches only to a token that may read** (`fetch`), at
  the door and over MCP alike. Any other token gets the answer for a scope that is not there: the
  door's one `404`, or `egzos_remember`'s "scope not found" (`rest.md` §3, #294).
- **Download artifacts at the door** (`rest.md` §6): `/v1/fetch` and `/v1/items/{id}` carry a
  grant beside an artifact whose bytes do not ride inline, and `GET /v1/blobs/…` redeems it by the
  grant alone, once, within five minutes, as a download that never renders. The grant is signed
  with a key the container makes in its home (`grant.key`) and never exports. Every grant and
  every download is on the chain, and a refused download is recorded or tallied.
- **A container can keep its state in Postgres** by setting `EGZOS_DATABASE_URL`
  (`pip install "egzoscore[postgres]"`), and its home stays bound to that database
  (`storage.md` §3.7): another database, an unset variable, an unreachable or restored database, or
  a new home on a database that already holds a chain stops the container before it serves.
- **Blobs can live in an object store** through OpenDAL (`pip install "egzoscore[objects]"`,
  `storage.md` §4): the same content-addressed store, its staging unaddressable until promoted,
  checked on a directory and in memory. No container chooses it yet; the next change wires it.
- **A container with a named database can keep its blobs in an object store**, such as Supabase
  Storage, by setting the six `EGZOS_BLOBS_S3_*` variables (`pip install "egzoscore[objects]"`); its
  home stays bound to that store (`storage.md` §3.7, §4).

### Fixed

- **`egzoscore serve --http` and `egzoscore web` stop on SIGTERM as on Ctrl-C.** A host's stop (Docker, systemd, Kubernetes) now ends the command normally, so it closes its container before it exits.
- **A stopping door no longer waits without limit for requests in flight.** `egzoscore serve` gives them 5 seconds (uvicorn's `timeout_graceful_shutdown`), then closes them, so one held request cannot keep a host's stop waiting until a hard kill skips what runs after the door exits, such as a replicator's last sync.

- `POST /v1/scopes` serves a created node's path only to a token that may read (`fetch`); any
  other gets `path: null` (`rest.md` §4.1).
- **A usage error under `--json` printed plain text.** `egzoscore --json nosuchcommand`, a missing
  argument or a bare group now prints `{"error": …}` on stdout, as every other `--json` failure
  does, and still exits 2 (#203). A `--json` after `--` is data, not the flag.
- **Principal ids are now unambiguous** (#316, `rest.md` §6). Every id whose parts hold neither `%`
  nor `:`, every Supabase-issued id among them, is unchanged. On another provider, a proposal parked
  or an upload opened before the upgrade under an id that held either may need to be made again.
- A write that must not lose a concurrent update now holds the container's write lock from its read
  (`storage.md` §2, §3.6).

### Changed

- **The package and its command are renamed to `egzoscore`**: install it with
  `uv tool install egzoscore` or `pipx install egzoscore`, and type `egzoscore init`,
  `egzoscore serve`, `egzoscore web` and the rest. The command line for an egzos cloud is a
  separate program, `egzos`, on npm. The import package (`egzos`) and every environment variable
  (`EGZOS_HOME`, `EGZOS_TOKEN` and the rest) are unchanged. `egzos` 0.1.x on PyPI is left as it is.
  If you ran `connect --apply` before, run `egzoscore connect --apply` once: it replaces the
  Claude Code entry, which still names the old command, and also one you added by hand from the
  printed `claude mcp add` line. The token the earlier entry held keeps working until you end it
  with `egzoscore token revoke`. Remove the old tool (`uv tool uninstall egzos` or
  `pipx uninstall egzos`) so its `egzos` does not stand beside the cloud's command of that name.
- **Items written in the same second list newest id first** (v0.7 §AF, `storage.md` §2), so
  `egzoscore ls`, the inbox and every backend agree on their order; they listed in no fixed order before.
- **Contracts: where a hosted container's state lives** (the Chief's decisions of 2026-10-25, v0.7
  §AF). A container egzos hosts may keep its state on its own Supabase project's Postgres and its
  files in that project's Storage, and its owner token is shown once at provisioning, with only its
  hash kept (`storage.md` §1, §3.7, §4; `identity.md` §4; `rest.md` §6). Writes take one lock per
  container, typed as `_types.Transactional` with `ChainConflict` beside it (`storage.md` §3.6).
  Nothing runs differently yet.
- The README quickstart states the Python 3.11+ floor and installs with `uv tool install egzoscore`,
  which fetches a suitable Python when the system one is older (macOS ships 3.9, and `pip` then
  answers only "Ignored the following versions that require a different python version").
  Homebrew users can install uv with `brew install uv`.
- `egzoscore trust quarantine` refuses an item that is already quarantined, and keeps its first reason.

### Removed

- **The container's own authorization server** (`egzos.authz`'s login, consent, device-code, token,
  revocation and metadata modules, their page templates and their sqlite tables). It was never
  mounted, and v0.7 retires it: Supabase Auth signs people and agents in, and the container verifies
  its tokens (`spec/contracts/identity.md`). The MVP step-up tap stays until the Face ID / Touch ID
  confirm replaces it, and the REST door keeps its throttle counters. Two contract v1.1 amendments
  came with it, by the Chief's merge of #286: `identity.md` §9 now removes the server ahead of the
  PR that lands §3, keeping the tap, its two value helpers and the throttle counters; and
  `storage.md` §3.1's draft `ASState` and `ASGateState` (#173) became `ThrottleState`.

## [0.1.2] — the CLI works from the home directory (2026-10-09)

### Fixed

- **`egzos add`, `ls` and every verb that reads the sticky scope crashed when run from `~`.** The
  sticky scope is a `.egzos` *file* in the working directory, and in the home directory `.egzos` is
  the container itself, a *directory* (`EGZOS_HOME`'s default), so the read raised
  `IsADirectoryError`. Only a file is a sticky scope now, and `egzos cd` refuses to write one where
  `.egzos` is a directory.
- **Usage errors printed a Python traceback.** An unknown command or option (`egzos --version`), a
  missing argument or a bare group (`egzos token`) now prints one `Error:` line and a `--help`
  hint on stderr and exits 2. What was typed is echoed through the terminal sanitizer.

### Changed

- The README installs from PyPI: `pipx install egzos`.
- `typer>=0.27.2`, the first release that exports `typer.TyperException`, which the usage-error
  handler catches (0.27.0 and 0.27.1 do not, and do not depend on click either).

## [0.1.1] — source-available under PolyForm Strict 1.0.0 (2026-10-09)

### Changed

- **Relicensed.** From this version on, egzos is source-available under the PolyForm Strict License
  1.0.0 (`LICENSE`): use for any noncommercial purpose; no distribution, no changes or new works, and
  no commercial use without a separate license from the copyright holder. Versions up to and
  including 0.1.0 were released under Apache-2.0 and stay so. Every source header now reads
  `SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0`; `README.md`, `CONTRIBUTING.md`,
  `TRADEMARKS.md`, `NOTICE`, `CLAUDE.md` and the agent definitions say the same, and the brand's
  social preview carries the new licence line.

## [0.1.0] — the open core's first release (2026-10-09)

Phase 2's milestone: the doors open. Everything in 0.1.0a1 below, hardened through review, plus:

### Added

- The lifeboat, `egzos web`, on its specified stack: FastAPI + Jinja + htmx, in-process, tokens as
  CSS variables. It renders list, search and the pending queue (#127).
- The authorization server's first mechanics in `egzos.authz` (#166 slices 1–2). These are
  storage-free and not yet served:
  - the scope grammar and grant lifetime;
  - PKCE (S256 only, constant-time);
  - the redirect allowlist, with `localhost` refused in every spelling;
  - the metadata document;
  - the `continue` allowlist and the loopback-only plain-HTTP rule;
  - issued values.
- Contracts v1.0, frozen at 0.3 (below), with the REST door and the authorization server's state as
  drafts for Phase 5.

### Security

- A proposal is decided once under racing deciders, and the decider is re-checked under the lock
  (#146, #149, #151).
- The audit chain refuses an unattributed append. Its principal vocabulary is closed to
  `interactive`, `client` and `none`, and the five caller-less events carry `none` and only `none`
  (#151, #160, #162).
- Minting refuses a principal outside the token vocabulary (#154).
- Consent pages send `Referrer-Policy: same-origin` (#146).

### Changed

- Releases publish to PyPI by trusted publishing (OIDC) when the Chief publishes a GitHub release,
  with no stored token and a hash-locked build toolchain (`.github/workflows/release.yml`). The README
  names `pipx install egzos` once the first upload is live. Until then, install from the release tag:
  `pipx install "git+https://github.com/Egzos/egzos@v0.1.0"`.

## Contracts v1.0 — post-freeze status changes

### Added

- `spec/contracts/rest.md`: the REST door contract, **draft** at the Phase 2 boundary (#42), for
  the Chief's and a6's review before any builder implements against it.
- `storage.md` §3.1: the authorization server's state as `ASState` and `ASGateState`, **draft**
  binding beside the frozen `ContainerState`, with the partition as a TODO(chief) (#173).

### Changed

- `storage.md` §3.1, `rest.md` §2 item 7, `authorization-server.md` §11.0 and `_types.py`: all AS
  state is `ContainerState` (#173, option (A)); all six surfaces' throttle rates are decided
  (`AS_THROTTLE_RATES`, #141, #184), and the REST door counts verified-descriptor refusals in a
  per-token bucket keyed on the descriptor's token (rate open on #141). The REST door's accepted
  owner lockout is stated as renewable, as §11.0 states it for the AS surfaces, and Trust prefixes
  each `bucket_key` with its kind.
- `rest.md` §2, §6, `events.md`, `authorization-server.md` §12 and `_types.py`: the Chief's #165
  answers — a `BlobGrant` is single use with a fixed 300-second lifetime, and the REST door gets
  the `rest` throttle surface and the caller-less `rest.tally` event (rates open on #141).
- `events.md` §2: the converse principal rule (the five `PRINCIPAL_NONE_EVENTS` carry `none` and
  nothing else) moves from decided, not running to running, citing the ledger check (#160, #159).

### Fixed

- `_types.ClientRegistration` docstring: states the frozen rule that registration refuses a
  `localhost` redirect host in any spelling, with or without a port ([0.3 · 22]), replacing the
  overruled draft sentence (#174).

## Contracts v1.0 — frozen at 0.3 (Chief, 2026-10-08)

### Added

- `spec/contracts/`: the Phase 0.2 draft set, drafted from the walking skeleton's running shapes
  (#25–#30) — `context-item.md`, `capabilities.md`, `events.md`, `storage.md`, `container.md` and
  the prose-derived `authorization-server.md` — with typed stubs in `src/egzos/_types.py`.
- The Chief's 45-item freeze record (#31, 2026-10-03) written into the text as `[0.3 · N]`
  clauses (#109: #111, #139, #147, #152 and this pass). No open→0.3 marking remains in
  `spec/contracts/` or `src/`; the design specs still carry the retired marker, and design-gap
  #157 tracks their revision by A2.
- `spec/contracts/README.md` is the index of the set; each document's status line reads frozen at
  0.3. The Chief's merge declares the freeze. Contract v1.1 is planned at the Phase 5 boundary.

### Changed

- `container.md` §2: an ambiguous path tail is refused with the caller-visible matches named,
  never picked by recency (item 1, as revised by the Chief).
- `_types.py`: `__all__` is isort-sorted, pinned by ruff RUF022 (#30).

## [0.1.0a1] — MVP preview (2026-10-03)

### Added

- The walking skeleton's modules land as the MVP's running core: nodes, items and blobs (store),
  trust engine and the gate, hash-chained ledger, resolver, tokens, the CLI and the MCP stdio door.
- `egzos connect [claude-code] [--apply]`: mints a client token (never admin) and registers the MCP
  server with Claude Code at user scope.
- The container home is owner-only (0700): it holds the chain, every item and the token hashes.
- The presence tap (`egzos.authz.presence`): `egzos trust approve` / `trust deny` open a one-shot
  loopback decision page — *Sign and approve* → *Confirm signature* within 10 s, *Approve without a
  window*, or *Deny*. Every check appends `step_up` with its outcome. A signature opens a window
  for that ring pair bounded to the signed shape, read back from the chain, for
  `step_up.window_seconds` (the contract's default 300; `EGZOS_STEP_UP_WINDOW_SECONDS=0` makes
  every act tap); `egzos trust close-window` ends it. An act lands whole or not at all.
- Token values are 256 random bits, stored only as a hash; the id is public (freeze item 19).
  `egzos token revoke <id>` takes a client token back, in a running `serve --mcp` too: the door
  re-reads its token on every call. A token past its `expires_at` is not live.
- The gate: `organize` for a silent move, `publish` to propose a widening one; a manifest drift is
  `approval.stale` (freeze items 3, 39); an ambiguous path is refused with its matches named, never picked (item 1, as revised).

### Security

- Minting is the owner's act (`connect`, `token create`, `Auth.mint`); the owner's views (`trust
  pending`, `token ls`, `audit`) refuse a client principal; `ls` checks coverage.
- The MCP door answers identically for a scope that does not exist and one the token cannot see.
- `egzos_fetch` fences each item with a fresh per-response nonce, so a body cannot forge the
  delimiters that mark where its data ends.
- An open presence window carries out what was asked: `trust deny` under a window denies.
- Every MCP probe of a scope the token cannot see is on the chain, whichever tool asked.
- `ls` and `trust pending` are audited reads; `blob_pull` checks coverage.
- The tap's one-shot URL is printed only to a terminal, never to an agent's pipe.
- Coverage is checked in the engine (`resolve_ref`, node creation, moves, quarantine, the resolver)
  and on every CLI scope and item reference; a client's `ls` and the MCP inbox are served under the
  serving policy; `%n` belongs to the token whose `find` made it; `connect` prints its secret only
  to a terminal.
- The audit chain cannot fork: one successor per entry, and a writer that loses the race re-chains.
- A proposal goes stale if an item moved since it was filed; POSTs without an `Origin` are refused.

### Changed

- Opus-tier agents run on Opus 5.5 (`claude-opus-5-5`).

## [Unreleased] — Phase 0.0 scaffold

### Added

- Repository scaffold: `LICENSE` (Apache-2.0), `NOTICE`, `README.md`, `SECURITY.md`, `CONTRIBUTING.md`
- `pyproject.toml`: packaging stub (hatchling backend, version `0.0.0a0`, `egzos` entry point)
- `src/egzos/__init__.py`, `src/egzos/_types.py`, `src/egzos/py.typed`
- `src/egzos/cli/__init__.py`, `src/egzos/cli/__main__.py`: CLI stub
- `tests/conftest.py`, `tests/test_smoke.py`, `tests/fixtures/README.md`
- `adversarial/README.md`, `adversarial/conftest.py`
- `.gitignore`
- `.github/PULL_REQUEST_TEMPLATE.md`
- `.github/ISSUE_TEMPLATE/` (config, task, design-gap, contract-change, plan-request)
- `spec/README.md`, `spec/contracts/README.md`
- `spec/design/README.md`, `spec/design/DESIGN-PRINCIPLES.md`, `spec/design/DESIGN-SOURCES.md`
- `docs/README.md`, `docs/build/README.md`
- `docs/build/REVIEW-DECISIONS.md`: review decision register and methodology
- `.github/scripts/post_review_comment.sh`: deterministic review comment formatting across workflows
- Allowed bots allowlist for the forge identity in review workflows

### Changed

- Model pins: Fable 5.1 → Opus 5 for every frontier-tier agent (a1p-planner, a1r-reviewer, a2-conformance, a3-doorman, a3-trust, a6-adversary)
- Workflow prompt delivery: charter now appended to system prompt instead of `--agent` flag
- Dependabot early-pass: review checks pass early on Dependabot PRs (no secrets; the Chief reviews pin-bump diffs directly)
- Platform sibling references: egzos-platform visibility wording and contract parity notes
- Agent documentation: references clarified from "21st MCP" to "21st CLI"
- Ownership map (#32): a1p-planner given a writable test path for `src/egzos/_types.py` (`tests/_types/**`, named to avoid colliding with the stdlib `types` module) and for the previously-unowned `tests/test_smoke.py`; `.github/OWNERSHIP.yml` itself added to `chief_only`, hard-enforced since #38 resolves both the checker and the map from the base ref rather than the PR's own tree; `.claude/agents/a1p-planner.md`'s `Owns` line updated to match

### Fixed

- A6 disclosure: one job per required check name (visibility-agnostic disclosure rationale)
- Action SHA-pins: bumped actions/checkout, actions/setup-python, actions/create-github-app-token, actions/stale to latest resolved SHAs
- CLAUDE.md: Dependabot pin-bump rule now documented
- Contract text, drift report #10 findings F6–F10, F13, F14 and F25 (#102, Phase 0.2 corrections — no contract is frozen yet):
  - `container.md` §8: the dotted keys are canonical on the wire, and `_types.py` carries one named mapping (`CONTAINER_CONFIG_FIELD_FROM_WIRE_KEY`) to its underscored `ContainerConfig` fields (F6). A key present with value `0` is a value — absence is tested by absence, never by truthiness — and for `step_up.window_seconds`, `0` means *no grace period*, the strictest setting, never *no check*
  - `container.md` §6 (#94): both gate branches require `organize` at the source scope, checked before the delta, so parking a proposal is not a cheaper way to reach an item than moving it
  - `container.md` §4: `shadowed_by` is a property of a resolution, not of the item, and has a typed home on the resolver's per-item envelope `ResolvedItem` (F10); §8's preamble counted four configurable values over a six-row table (F14)
  - `authorization-server.md` §11.1: the `client_type` → rendered-kind mapping (`cli` → `device`) is named as `CONSENT_KIND_FROM_CLIENT_TYPE` rather than left to prose (F25). §10: `yes.consume` is gated by the window of the ring pair the act crosses, source → destination, never a global one
  - `events.md` §3: the hash formula now names `seq` explicitly as excluded, agreeing with the bullet below it, `storage.md` §3 and `_types.py`, with the reason recorded — `prev_hash` already binds order, and hashing a store-assigned integer makes a container unverifiable once exported to a backend that numbers differently (F7). §1 counted seventeen running events over an eighteen-row table (F8)
  - `context-item.md` §4 and `_types.py`: `provenance` has six keys, not five (F13); `storage.md` §7's TODO pointed at provisional aliases #28 had already replaced (F9)
