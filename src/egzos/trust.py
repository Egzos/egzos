# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
The trust engine (a3-trust body 1): statuses, the pending queue, promotion, quarantine with
derived_from propagation, and THE CONDITIONAL GATE (v0.4 §2): compute the audience delta of a
move. Zero delta = instant + silently logged (audience_delta:none). Nonzero = a proposal parked
in pending naming people AND agents with roles plus the inheritance blast radius. Approval is
bound to a manifest hash (item ids + target + audience snapshot) and executes only if it still
matches — TOCTOU closed (v0.4 §5).

Human-only acts (approve-from-pending, confirming a publish) demand the interactive principal.
No capability reaches them: a maximally granted client can only PROPOSE.

Trust alone mints a `BlobGrant` (F5, rest.md §6): artifact download IS fetch, so a grant is minted
on the check a fetch applies, and a redemption runs that check again, as things stand then.
"""

from __future__ import annotations

import calendar
import contextlib
import hashlib
import hmac
import re
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from egzos._ids import ulid
from egzos._types import (
    BLOB_GRANT_LIFETIME_SECONDS,
    UPLOAD_ADDRESS_LIFETIME_SECONDS,
    BlobGrant,
    UploadAddress,
    UploadRecord,
)
from egzos.backends.base import Backend, mutated
from egzos.confirm import item_binding
from egzos.ledger import Ledger
from egzos.model import RING_RANK, ROLE_BUNDLES, ContextItem, Node, Token, canonical, now_iso
from egzos.store.blobs import ADDRESS_QUERY, _is_digest
from egzos.store.items import FileNameTaken
from egzos.store.nodes import NodeService, name_key
from egzos.store.uploads import Uploads

#: What a page says for an end of a proposal whose place is gone, in place of any name.
GONE_PLACE = "a place that is gone"


def said(path: str | None) -> str:
    """A shown proposal's path as a page prints it (`Trust.proposal_now`)."""
    return path if path is not None else GONE_PLACE


class TrustError(Exception):
    pass


class ApproveNameTaken(TrustError):
    """An approve whose item meets a taken name where it would land (rest.md §4.4, v0.7 §AV (e)):
    nothing is moved or copied and the proposal stays open. `replace` is the file a person's
    approve could name to replace, or None."""

    def __init__(self, replace: str | None = None):
        super().__init__("a file of that name is already there; nothing was moved or copied")
        self.replace = replace


class HumanOnly(TrustError):
    """Raised when a client principal attempts a human-only act."""


# One refusal for both branches of the gate (container.md §6, capabilities.md §1).
_MOVE_REFUSED = "moving items needs `organize` (and `publish` where the audience widens)"
#: rest.md §6 (a1p): the grant key's file in the container's home, and its length.
GRANT_KEY_FILE = "grant.key"
GRANT_KEY_BYTES = 32
_UTC = "%Y-%m-%dT%H:%M:%S.%fZ"
#: rest.md §6 and storage.md §3.5: one table keeps grants' and addresses' spent records, each kept
#: at least its own lifetime past its expiry, so every forget keeps the longer of the two.
SPENT_KEPT_SECONDS = max(BLOB_GRANT_LIFETIME_SECONDS, UPLOAD_ADDRESS_LIFETIME_SECONDS)
_GRANT_FIELDS = frozenset(BlobGrant.__annotations__)
#: rest.md §4.4 item 2a: an address's fields, the path's and its URL's query's; and the form an
#: upload's own `expires_at` is written in (store/uploads.py).
ADDRESS_FIELDS = ("upload", *ADDRESS_QUERY)
_UPLOAD_ISO = "%Y-%m-%dT%H:%M:%SZ"
#: A size as one decimal writes it: no sign, no space, no leading zero, ASCII digits only, so one
#: descriptor has one signed form.
_SIZE = re.compile(r"0|[1-9][0-9]*")
#: What `_staged`'s walks found for the length of one read (`TrustEngine.one_read`): whether the
#: place is there, the items naming each address, and where each item's walk ended, by rule.
_READ: ContextVar[dict[str, Any] | None] = ContextVar("trust_read", default=None)


def _utc(at: float) -> str:
    """UTC ISO-8601, fixed width to the microsecond, so two of these compare as the times they
    are."""
    return datetime.fromtimestamp(at, UTC).strftime(_UTC)


_UTC_WIDTH = len(_utc(0.0))


def grant_expiry(text: str) -> float | None:
    """A descriptor's `expires_at` as a time, or None when it is not written as `_utc` writes."""
    if len(text) != _UTC_WIDTH:
        return None
    try:
        return datetime.strptime(text, _UTC).replace(tzinfo=UTC).timestamp()
    except ValueError:
        return None


def _text(value: object) -> bool:
    """Whether `value` is a string UTF-8 can write: no lone surrogate, which no message holds."""
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _after(text: str, when: float) -> bool:
    """Whether an ISO-8601 time is later than `when`. One nobody can read counts as later."""
    try:
        at = datetime.fromisoformat(text)
    except (TypeError, ValueError):
        return True
    return (at if at.tzinfo else at.replace(tzinfo=UTC)).timestamp() > when


def _no_grant_key() -> None:
    """`TrustEngine.new_grant_key` until a container wires its home's in."""
    raise OSError("no home keeps a grant key here")


class TrustEngine:
    def __init__(self, backend: Backend, ledger: Ledger, nodes: NodeService):
        self.backend = backend
        self.ledger = ledger
        self.nodes = nodes
        # The audience beyond minted tokens: the container wires in its grants and registrations
        # (identity.md §4), and how to re-read a caller under the lock, whichever kind it is.
        self.principals: Callable[[], Iterable[Token]] = list
        self.refresh: Callable[[Token], Token | None] = lambda t: self.backend.get_token(t.id)
        # Moves a staged artifact's bytes into the promoted store on promotion, True if any moved
        # (storage.md §4); the container wires in its blob store's `promote`.
        self.promote_blob: Callable[[str], bool] = lambda sha: False
        # Whether the promoted store holds an address already: an approval whose promote moved
        # nothing goes on only then (§3.6). The container wires in its blob store's `exists`.
        self.blob_exists: Callable[[str], bool] = lambda sha: False
        # rest.md §6, wired by the container: the grant key, read at every use so a new one
        # reaches every process; the principal a grant names, as it stands now; and the serving
        # predicate a fetch applies (`find.shown`). Unwired, nothing is signed and nothing served.
        self.grant_key: Callable[[], bytes] = bytes
        # rest.md §6's rotation, wired by the container: a new key in the old one's place.
        # Unwired there is no key to replace, and nothing is recorded as a rotation.
        self.new_grant_key: Callable[[], None] = _no_grant_key
        self.named: Callable[[str], Token | None] = lambda token_id: None
        self.shown: Callable[[Token, ContextItem, Node], bool] = lambda token, item, node: False
        self.clock: Callable[[], float] = time.time
        # rest.md §4.4 item 3: whether an agent's file is kept at once here, the uploads' own
        # gate (`Uploads.keeps`), wired by the container. Unwired, no upload's record is read.
        self.kept: Callable[[], bool] = lambda: False
        # rest.md §4.4, v0.7 §AV: the name rule where a move or a copy lands, wired by the
        # container (`Uploads.held`, `Uploads.replaced`, `Store.numbered`); unwired, none.
        self.held: Callable[..., ContextItem | None] | None = None
        self.replaced: Callable[[Token, ContextItem, ContextItem], None] | None = None
        self.numbered: Callable[..., str] | None = None

    # -- coverage & audience -----------------------------------------------------------------
    def covers(self, token: Token, node: Node) -> bool:
        """Grants bind to container ids; coverage is computed at check time down the path."""
        return node.id in self.covered(token, [node])

    def covered(self, token: Token, nodes: Iterable[Node],
                known: dict[str, Node] | None = None) -> set[str]:
        """The ids of `nodes` that `token` covers, `covers`' rule for each: none where the token is
        not live, all of them where it names everything, else those that are a place it names or
        have one on their path up (`NodeService.within`: a parent among `nodes` is not read again,
        and every other parent is read once for all of them; `known` as for `within`)."""
        given = list(nodes)
        if not token.live:
            return set()
        if "*" in token.scopes:
            return {n.id for n in given}
        return self.nodes.within(token.scopes, given, known)

    def audience(self, node: Node) -> list[dict[str, Any]]:
        """Who can see `node`: every live token whose coverage reaches it — people AND agents —
        and every live user grant and agent registration (identity.md §4), counted the same way."""
        out = []
        known = {node.id: node}  # the place's path up, read once for every token
        for t in [*self.backend.list_tokens(), *self.principals()]:
            if node.id in self.covered(t, [node], known):
                out.append(
                    {
                        "token": t.id,
                        "owner": t.owner,
                        "client": t.client,
                        "principal": t.principal,
                        "role": _role_name(t.capabilities),
                    }
                )
        return sorted(out, key=lambda a: a["token"])

    def delta(self, now: Node, then: Node) -> tuple[list[dict[str, Any]], ...]:
        """`container.md` §6's audience delta, by token id: who sees `now`, who would see `then`,
        and who of those does not see `now`. An item's move passes the two places; a place moved
        under a new parent passes itself and itself under that parent (`places.under`)."""
        before, after = self.audience(now), self.audience(then)
        seen = {b["token"] for b in before}
        return before, after, [a for a in after if a["token"] not in seen]

    def blast_radius(self, node: Node) -> int:
        """Inheritance consequence: how many descendants (current) inherit what lands here."""
        count = 0
        stack = [node.id]
        while stack:
            pid = stack.pop()
            kids = self.backend.list_nodes(parent=pid)
            count += len(kids)
            stack.extend(k.id for k in kids)
        return count

    @staticmethod
    def manifest_hash(item_ids: list[str], target: str, audience: list[dict[str, Any]]) -> str:
        return hashlib.sha256(
            canonical({"items": sorted(item_ids), "target": target, "audience": audience}).encode()
        ).hexdigest()

    # -- BlobGrant (F5, rest.md §6) --------------------------------------------------------------
    def authorize_pull(self, token: Token, item: ContextItem) -> BlobGrant | None:
        """A grant to pull this artifact's bytes, or silence: `pull_refusal`'s check, the one a
        redemption runs again. A mint appends `blob.grant`; silence appends nothing of its own, as
        the read that served the item is already on the record. A key that cannot be read is
        silence too: downloads stop, and reads go on."""
        sha, key = item.content.get("sha256"), self._key()
        if (key is None or item.kind != "artifact" or not _is_digest(sha)
                or self.pull_refusal(token, item)):
            return None
        now = self.clock()
        # rest.md §6: a spent record is kept a lifetime past its expiry, then forgotten.
        self.backend.forget_grants(_utc(now - SPENT_KEPT_SECONDS))
        expires_at = _utc(now + BLOB_GRANT_LIFETIME_SECONDS)
        grant: BlobGrant = {"sha256": sha, "item": item.id, "token": token.id,
                            "expires_at": expires_at, "sig": ""}
        grant["sig"] = self._sign(grant, key)
        self.ledger.append("blob.grant", actor=token.owner, principal=token.principal,
                           subject=item.id, scope=item.scope, token=token.id, sha256=sha,
                           expires_at=expires_at)
        return grant

    def rotate(self, *, token: Token) -> None:
        """rest.md §6: the owner's rotation of the grant key, an interactive principal's act with
        `admin` over the whole container; anyone else is refused before anything changes. In one
        block under the write lock `blob.rotate` is appended, with no key material, and a new key
        then takes the old one's place, the last step before the block commits: every grant and
        upload address minted under the old key fails its check from then on, at the next use in
        any process, which reads the key afresh. A key that cannot be replaced raises `OSError`
        and the entry rolls back with the block, so the chain never names a rotation that did not
        happen. A block that fails once the key is replaced leaves the new key with no entry, as
        deleting the file does."""
        if token.principal != "interactive" or not token.has("admin") or "*" not in token.scopes:
            raise TrustError("rotating the grant key is the owner's act")
        with self.backend.atomic():
            self.ledger.append("blob.rotate", actor=token.owner, principal=token.principal)
            self.new_grant_key()  # last: nothing after it but the commit

    def _key(self) -> bytes | None:
        """The container's grant key, read afresh at every use; None when it cannot be read or is
        not `GRANT_KEY_BYTES` long, so nothing is signed or verified under it and reads go on
        without a grant (a1r on #304)."""
        try:
            key = self.grant_key()
        except OSError:
            return None
        return key if len(key) == GRANT_KEY_BYTES else None

    @staticmethod
    def _sign(grant: Mapping[str, Any], key: bytes) -> str:
        """[0.3 · 45]: HMAC-SHA256 under the container's key over every descriptor field but
        `sig`, as `canonical` JSON — each value a quoted string under its name, so no two
        descriptors share a message, and a field added later is covered with no edit here."""
        body = canonical({k: v for k, v in grant.items() if k != "sig"})
        return hmac.new(key, body.encode("utf-8"), hashlib.sha256).hexdigest()

    def verify_grant(self, grant: BlobGrant) -> bool:
        """rest.md §6 check 2: `sig` verifies under the container key, in constant time. A
        descriptor of any other fields is no grant (§4.4 item 2a)."""
        key = self._key()
        return key is not None and set(grant) == _GRANT_FIELDS and hmac.compare_digest(
            self._sign(grant, key).encode(), grant["sig"].encode())

    def spend_grant(self, grant: BlobGrant) -> bool:
        """Check 4: the first verified redemption spends the grant, atomically, whatever the
        later checks decide. Keyed on the sha256 of its `sig`, kept at least until it expires."""
        digest = hashlib.sha256(grant["sig"].encode()).hexdigest()
        return self.backend.spend_grant(digest, grant["expires_at"])

    # -- the bytes' address (rest.md §4.4 item 2a) ------------------------------------------------
    def signs(self) -> bool:
        """Whether the container's key signs, so an address can be given at all (item 2a)."""
        return self._key() is not None

    def address(self, record: UploadRecord, token: Token) -> UploadAddress | None:
        """A fresh single-use address for the bytes of `record`, or None: its opener's alone,
        while it is live with `UPLOAD_ADDRESS_LIFETIME_SECONDS` left, not discarded, its bytes not
        arrived and no item written, and the opener holds `remember` on its scope, checked now;
        and only where the key signs. It appends nothing (item 2a)."""
        key, node = self._key(), self.backend.get_node(record["scope"])
        try:
            ends = calendar.timegm(time.strptime(record["expires_at"], _UPLOAD_ISO))
        except (TypeError, ValueError):
            return None
        now = self.clock()
        if (key is None or node is None or not Uploads.opened(token, record)
                or not token.has("remember")
                or not self.covers(token, node) or record["discarded"] or record["staged"]
                or record["item"] is not None or ends - now < UPLOAD_ADDRESS_LIFETIME_SECONDS):
            return None
        self.backend.forget_grants(_utc(now - SPENT_KEPT_SECONDS))
        address: UploadAddress = {"upload": record["id"], "opener": record["principal"],
                                  "size": str(record["size"]), "sha256": record["sha256"],
                                  "expires_at": _utc(now + UPLOAD_ADDRESS_LIFETIME_SECONDS),
                                  "sig": ""}
        address["sig"] = self._sign_address(address, key)
        return address

    @classmethod
    def _sign_address(cls, address: UploadAddress, key: bytes) -> str:
        """Item 2a's message: the address's five named fields and `"use": "upload"`, which no
        grant carries, so neither kind of descriptor's message is ever the other's."""
        return cls._sign({"use": "upload", "upload": address["upload"],
                          "opener": address["opener"], "size": address["size"],
                          "sha256": address["sha256"], "expires_at": address["expires_at"]}, key)

    def verify_address(self, address: UploadAddress) -> bool:
        """Item 2a check 2: `sig` verifies under the container key, in constant time. Only the
        six fields, each a string, and `size` in its one decimal form; anything else is False."""
        key = self._key()
        if (key is None or not isinstance(address, Mapping)
                or set(address) != set(ADDRESS_FIELDS)
                or not all(_text(v) for v in address.values())
                or not _SIZE.fullmatch(address["size"])):
            return False
        return hmac.compare_digest(self._sign_address(address, key).encode(),
                                   address["sig"].encode())

    def spend_address(self, address: UploadAddress) -> bool:
        """Item 2a check 4: the first verified arrival spends the address in §6's spent records,
        keyed on the sha256 of its `sig`, never the `sig`. The spend commits on its own, so it is
        made outside any `atomic()` block (the backend refuses one inside), and check 5's mark is
        a block of its own after it."""
        digest = hashlib.sha256(address["sig"].encode()).hexdigest()
        return self.backend.spend_grant(digest, address["expires_at"])

    def remembers(self, token: Token, record: UploadRecord, issued: float) -> bool:
        """Item 2a check 6, read now: the opener is live and holds `remember` on the upload's
        scope, and was not granted after `issued` (revoked and granted again since, it is not the
        one its address named), as §6's check 5 reads a grant's token."""
        node = self.backend.get_node(record["scope"])
        return (node is not None and token.has("remember") and self.covers(token, node)
                and not _after(token.created_at, issued))

    def pull_refusal(
        self, token: Token | None, item: ContextItem | None, minted: float | None = None
    ) -> int | None:
        """rest.md §6's checks 5 and 6, as they stand now: 5 when the token is not live, lacks
        `fetch` over the item's scope, or was granted after `minted` (revoked and granted again
        since, it is not the grant the descriptor named); 6 when the item is not served to it —
        absent or tombstoned, quarantined, outside the serving policy, or its bytes still staged.
        None when both pass."""
        node = self.backend.get_node(item.scope) if item is not None else None
        if (token is None or not token.has("fetch") or (node and not self.covers(token, node))
                or (minted is not None and _after(token.created_at, minted))):
            return 5
        if (item is None or node is None or item.status == "quarantined"
                or not self.shown(token, item, node) or self._staged(item)):
            return 6
        return None

    @contextlib.contextmanager
    def one_read(self) -> Iterator[None]:
        """One read of many items (a list): each walk `_staged` makes is made once in it, and the
        gate is asked once, however many artifacts it serves and however long their chains."""
        mark = _READ.set({"kept": None, "naming": {}, "record": {}, "before": {}})
        try:
            yield
        finally:
            _READ.reset(mark)

    def _staged(self, item: ContextItem) -> bool:
        """Whether an artifact's bytes are still staged (storage.md §4). Where agents' files are
        kept (`kept`), the first upload record on its chain of sources decides (rest.md §6 item 2):
        staged where that record says `promoted` false; a person's approval on the way before it,
        not staged. The chain is read among the items naming its address, tombstoned ones
        included, so a copy keeps its source's answer after the source is removed. Nothing on the
        item decides it, and a record that cannot be read reads as none. An item with no record
        on its chain, and every item where agents' files are not kept, is judged as before
        (`_unrecorded`). Never by whether the bytes are stored ([0.3 · 41])."""
        read = _READ.get() or {"kept": None, "naming": {}, "record": {}, "before": {}}
        if read["kept"] is None:
            read["kept"] = self.kept()
        found = self._recorded(item, read) if read["kept"] else None
        return self._unrecorded(item, read["before"]) if found is None else found

    def _recorded(self, item: ContextItem, read: dict[str, Any]) -> bool | None:
        """`_staged`'s answer from the records, or None where its chain reaches none. Every item
        on a walk keeps where the walk ended, so each is walked once in one read."""
        sha, ends = item.content.get("sha256"), read["record"]
        path: dict[str, None] = {}
        found: bool | None = None
        try:
            if sha not in read["naming"]:
                read["naming"][sha] = {i.id: i for i in self.backend.items_naming(sha)}
            at: ContextItem | None = item
            while at is not None and at.id not in path:
                if at.id in ends:
                    found = ends[at.id]
                    break
                path[at.id] = None
                if at.provenance.get("approved_by") is not None:
                    found = False
                    break
                record = self.backend.upload_of(at.id)
                if record is not None:
                    found = record.get("promoted") is not True
                    break
                at = read["naming"][sha].get(at.provenance.get("derived_from") or "")
        except Exception:  # noqa: BLE001 - judged as before, which never serves more
            return None
        ends.update(dict.fromkeys(path, found))
        return found

    def _unrecorded(self, item: ContextItem, ends: dict[str, bool]) -> bool:
        """An agent's, until a person promotes the item; a copy's, which names its source's bytes,
        until it or its source is promoted. A source no longer read is judged by what the copy
        carries of it. Every item on a walk keeps its answer for the rest of one read."""
        seen: dict[str, None] = {}
        while True:
            if item.id in ends:
                answer = ends[item.id]
                break
            seen[item.id] = None
            if item.provenance.get("approved_by") is not None:
                answer = False
                break
            source_id = item.provenance.get("derived_from")
            source = self.backend.get(source_id) if source_id and source_id not in seen else None
            if source is None:
                answer = item.provenance.get("principal") != "interactive"
                break
            item = source
        ends.update(dict.fromkeys(seen, answer))
        return answer

    # -- pending -------------------------------------------------------------------------------
    def pending(self) -> dict[str, Any]:
        items = [i for i in self._all_items() if i.status == "unverified"]
        proposals = self.backend.list_proposals(status="open")
        return {"items": items, "proposals": proposals}

    def _all_items(self) -> list[ContextItem]:
        scopes = [n.id for n in self.backend.list_nodes()]
        return self.backend.query(scopes)

    # -- promotion / quarantine ------------------------------------------------------------------
    def promote(self, item: ContextItem, *, token: Token, actor: str) -> ContextItem:
        self._human_only(token, "approve.pending")
        node = self.backend.get_node(item.scope)
        # Human is not enough: the human must also cover the item (#131). An uncovered item gets
        # the answer an absent one gets, before anything about it (even quarantine) is said.
        if node is None or not self.covers(token, node):
            raise TrustError("not found")
        if item.status == "quarantined":
            raise TrustError("quarantined items are not promoted; lift the quarantine deliberately")
        with self.backend.atomic():
            # Promoted as it stands under the lock: a quarantine or a move since it was read is
            # observed, never written over (a6 on #289).
            item = self._fresh(item, refusal="quarantined items are not promoted; lift the "
                               "quarantine deliberately")
            audience = self.audience(node)
            manifest = self.manifest_hash([item.id], item.scope, audience)
            item.trust = {"status": "verified", "promoted_at": now_iso(), "manifest": manifest}
            item.provenance["approved_by"] = actor
            item.lifecycle["updated_at"] = now_iso()
            item.lifecycle["version"] = int(item.lifecycle.get("version", 1)) + 1
            self.backend.put(item)
            self.ledger.append(
                "approval.promote",
                actor=actor,
                principal=token.principal,
                subject=item.id,
                scope=item.scope,
                manifest=manifest,
                audience=[a["client"] for a in audience],
            )
            # An agent's artifact waited staged for this (rest.md §4.4): its bytes move now, and
            # only a promotion that moved bytes says so (storage.md §4, [0.3 · 43]). One that moved
            # none goes on only where the promoted store holds them, which had their `blob.put`
            # when they arrived; else nothing was staged, and the raise undoes the act (§3.6).
            sha = item.content.get("sha256") if item.kind == "artifact" else None
            if isinstance(sha, str) and not self.promote_blob(sha):
                if not self.blob_exists(sha):
                    raise TrustError("nothing staged: the artifact's bytes are not stored")
            elif isinstance(sha, str):
                self.ledger.append(
                    "blob.put",
                    actor=actor,
                    principal=token.principal,
                    subject=sha,
                    scope=item.scope,
                    size=item.content.get("size"),
                    mime=item.content.get("mime"),
                )
        return item

    def quarantine(self, item: ContextItem, *, token: Token, actor: str, reason: str) -> list[str]:
        self._may_quarantine(item, token)
        # The item, every derived copy and the chain entry land together, or none of them.
        with self.backend.atomic():
            # Quarantined as it stands under the lock, checked again there: a write since the
            # caller read it is observed, never written over (storage.md §3.6;
            # GHSA-m955-fr24-frwq).
            item = self._fresh(item, refusal="already quarantined")
            self._may_quarantine(item, token)
            affected = [item.id]
            item.trust = {"status": "quarantined", "reason": reason, "at": now_iso()}
            item.lifecycle = mutated(item.lifecycle, now_iso())  # context-item.md §6
            self.backend.put(item)
            # propagates immediately to descendants via derived_from (v0.3 §5): every generation,
            # a generation at a time. One already quarantined keeps its own reason, a deleted one
            # is not written again, and both are walked through; a chain of sources that comes
            # back on itself is walked once.
            made_from: dict[str, list[ContextItem]] = {}
            places = [n.id for n in self.backend.list_nodes()]
            for other in self.backend.query(places, include_tombstoned=True):
                source = other.provenance.get("derived_from")
                if isinstance(source, str):
                    made_from.setdefault(source, []).append(other)
            reached, generation = {item.id}, [item.id]
            while generation:
                following: list[str] = []
                for source in generation:
                    for other in made_from.get(source, ()):
                        if other.id in reached:
                            continue
                        reached.add(other.id)
                        following.append(other.id)
                        if other.status == "quarantined" or other.lifecycle.get("tombstoned"):
                            continue
                        other.trust = {
                            "status": "quarantined",
                            "reason": f"derived from {item.id}",
                            "at": now_iso(),
                        }
                        other.lifecycle = mutated(other.lifecycle, now_iso())
                        self.backend.put(other)
                        affected.append(other.id)
                generation = following
            self.ledger.append(
                "trust.quarantine",
                actor=actor,
                principal=token.principal,
                subject=item.id,
                scope=item.scope,
                reason=reason,
                affected=affected,
            )
            # The caller learns only what it may see, read under the lock of the writes it is
            # told of; the chain keeps the whole propagation.
            told = [
                i
                for i in affected
                if (it := self.backend.get(i))
                and (n := self.backend.get_node(it.scope))
                and self.covers(token, n)
            ]
        return told

    def _may_quarantine(self, item: ContextItem, token: Token) -> None:
        """A quarantine's checks, before its lock and again under it: coverage, then `curate`."""
        node = self.backend.get_node(item.scope)
        if node is None or not self.covers(token, node):
            raise TrustError("not found")  # the same answer as an item that does not exist
        if not token.has("curate"):
            raise TrustError("quarantine needs `curate`")

    # -- the gate ------------------------------------------------------------------------------
    def gate(
        self, item: ContextItem, to: Node, *, token: Token, act: str = "move"
    ) -> tuple[Node, list[dict[str, Any]]]:
        """The gate's checks for a move or a copy, in `container.md` §6's order, and the audience
        delta they reach: coverage, then quarantine, then the floor (`organize`, and `remember`
        on the destination for a copy), and only then the delta, with `publish` needed to widen.
        Raises `TrustError` with the floor's text for every refusal past coverage, so a token that
        may not do the act never learns whether the destination's audience is wider."""
        frm = self.backend.get_node(item.scope)
        if frm is None or not self.covers(token, frm) or not self.covers(token, to):
            # Coverage lives here, not per surface: an item or target the token cannot see answers
            # exactly like one that does not exist (silence-not-errors).
            raise TrustError("not found")
        if act == "copy" and not token.has("fetch"):
            raise TrustError("not found")  # a copy reads its source: no `fetch`, no source
        if item.status == "quarantined":
            # A quarantined item does not move, silently or by proposal (step-up spec R5).
            raise TrustError("quarantined items do not move; lift the quarantine deliberately")
        # The floor is checked BEFORE the delta (container.md §6): a token that may not move the
        # item never learns from the refusal whether the destination's audience is wider.
        if not token.has("organize") or (act == "copy" and not token.has("remember")):
            raise TrustError(_MOVE_REFUSED)
        _before, _after, delta = self.delta(frm, to)
        if delta and not token.has("publish"):
            raise TrustError(_MOVE_REFUSED)  # the floor's text: the branch is not disclosed
        return frm, delta

    def move(self, item: ContextItem, to: Node, *, token: Token, actor: str,
             replace: str | None = None) -> dict[str, Any]:
        """cp/mv landing at a different audience halts at the gate (v0.3 §5). Inward = instant.
        A taken file name: `FileNameTaken` (`named_into`); `replace` counts on a silent move."""
        frm, delta = self.gate(item, to, token=token)
        outward = RING_RANK.get(to.type, -1) > RING_RANK.get(frm.type, -1)

        if not delta:
            # Zero audience delta (true solo — counting agents) → instant, silently logged.
            with self.backend.atomic():  # the move and its gate entry, together
                item = self._fresh(item)
                old, _ = self.named_into(item.id, to.id, token, replace=replace)
                reset = self._reset_if_agent_run(item, token.principal)
                self._do_move(item, to, actor, token, replaces=old)
                self.ledger.append(
                    "gate.pass.silent",
                    actor=actor,
                    principal=token.principal,
                    subject=item.id,
                    scope=to.id,
                    audience_delta="none",
                    from_=frm.id,
                    outward=outward,
                    reset=[item.id] if reset else [],
                )
            return {"moved": True, "gate": "silent", "audience_delta": []}

        # Nonzero delta: this is a publish. Park it — even for the interactive owner the gate
        # shows the RESOLVED audience; the confirm is a separate human act (`trust approve`
        # behind the presence tap, or the REST door's inline confirm, `move_confirmed`).
        return self._park(item, frm, to, token, actor, delta, reason="audience widens")

    def copy(self, item: ContextItem, to: Node, *, token: Token, actor: str,
             replace: str | None = None, name: str | None = None) -> dict[str, Any]:
        """A copy is a new item at the destination, derived from the source, through the same
        gate as a move (v0.7 §V): silent when nobody new would see it, parked when they would.
        Held to the name rule as a move is (`named_into`); a copied note gets a number."""
        frm, delta = self.gate(item, to, token=token, act="copy")
        if not delta:
            with self.backend.atomic():
                item = self._fresh(item)
                old, named = self.named_into(item.id, to.id, token, replace=replace, name=name,
                                             copy=True)
                new = self._do_copy(item, to, actor, token, named=named, replaces=old)
                self.ledger.append(
                    "gate.pass.silent",
                    actor=actor,
                    principal=token.principal,
                    subject=new.id,
                    scope=to.id,
                    audience_delta="none",
                    from_=frm.id,
                    copy_of=item.id,
                )
            return {"copied": True, "gate": "silent", "item": new, "audience_delta": []}
        return self._park(item, frm, to, token, actor, delta, reason="audience widens",
                          kind="copy")

    def confirmed(
        self,
        item: ContextItem,
        to: Node,
        *,
        token: Token,
        actor: str,
        act: str,
        delta: list[dict[str, Any]],
        step_up: int | None,
        replace: str | None = None,
        name: str | None = None,
    ) -> ContextItem:
        """A widening move or copy the person confirmed inline (rest.md §4.2): the gate's own
        entry, then the act's. The caller holds the transaction the confirm was spent in. Held
        to the name rule as a silent move or copy is (`named_into`, rest.md §4.4)."""
        self._human_only(token, "gate.confirm")
        item = self._fresh(item)
        old, named = self.named_into(item.id, to.id, token, replace=replace, name=name,
                                     copy=act == "copy")
        self.ledger.append(
            "gate.pass.confirmed",
            actor=actor,
            principal=token.principal,
            subject=item.id,
            scope=to.id,
            audience_delta=[d["token"] for d in delta],
            step_up=step_up,
            act=act,
        )
        if act == "copy":
            return self._do_copy(item, to, actor, token, named=named, replaces=old)
        self._do_move(item, to, actor, token, replaces=old)
        return item

    def named_into(self, item_id: str, to_id: str, token: Token, *, replace: str | None = None,
                   name: str | None = None, copy: bool = False, offer: bool = True,
                   taken: set[str] | None = None) -> tuple[ContextItem | None, dict[str, Any]]:
        """rest.md §4.4, v0.7 §AV: what a move or a copy of the item `item_id` into the place
        `to_id` meets there, under the caller's write lock, the place and the item read by their
        ids and the place's coverage read again (a place no longer covered: `TrustError`). For an
        artifact with a name: `FileNameTaken` where a file `token` is shown there has it, with
        that file's id where a person may replace it (never with `offer` False, never a copy's
        own source); else the file `replace` names, to remove once the act has landed, or None.
        A copied text item's title gets a save's number; a moved one keeps its own, and a move
        into the item's own place is not checked. The second value is what the copy writes in
        its content. `taken` holds the keys of names written beside it in the same act."""
        node = self.backend.get_node(to_id)
        if node is None:
            raise TrustError("not found")
        to = self._landing(node, token)
        item = self.backend.get(item_id)
        if item is None:
            raise TrustError("not found")
        if not copy and to.id == item.scope:
            return None, {}
        if item.kind == "artifact":
            fname = name if name is not None else item.content.get("filename")
            if not isinstance(fname, str) or self.held is None:
                return None, {}
            old = self.held(token, to, fname, replace, but=None if copy else item.id,
                            offer=offer and token.principal == "interactive",
                            never=item.id if copy else None, writer=False)
            if taken is not None:  # a file's key is kept apart from a title's in one set
                if (key := "\0" + name_key(fname)) in taken:
                    raise FileNameTaken(None)
                taken.add(key)
            return old, {"filename": name} if name is not None else {}
        if not copy:
            return None, {}  # a moved note keeps its title: nothing is renamed by a move
        title = name if name is not None else item.content.get("auto_title")
        if not isinstance(title, str) or self.numbered is None:
            return None, {}
        new = self.numbered(token, to, title, also=taken or ())
        if taken is not None:
            taken.add(name_key(new))
        if name is not None:
            return None, {"auto_title": new, "title_engine": "person"}
        return None, {"auto_title": new} if new != title else {}

    def _fresh(self, item: ContextItem, *, refusal: str = "") -> ContextItem:
        """The item as it stands now, read under the caller's write lock: what the gate checked
        before the lock is checked again, so a quarantine or a move that landed in between is
        observed rather than written over by a stale copy (a6 on #289)."""
        current = self.backend.get(item.id)
        if current is None or current.scope != item.scope:
            raise TrustError("not found")
        if current.status == "quarantined":
            raise TrustError(refusal or "quarantined items do not move; lift the quarantine "
                             "deliberately")
        return current

    def _park(
        self,
        item: ContextItem,
        frm: Node,
        to: Node,
        token: Token,
        actor: str,
        delta: list[dict[str, Any]],
        *,
        reason: str,
        kind: str = "move",
    ) -> dict[str, Any]:
        audience = self.audience(to)
        proposal = {
            "id": ulid(),
            "status": "open",
            "kind": kind,
            "items": [item.id],
            "from": frm.id,
            "to": to.id,
            "from_path": self.nodes.path(frm),
            "to_path": self.nodes.path(to),
            "audience": audience,
            "audience_delta": delta,
            "blast_radius": self.blast_radius(to),
            "manifest": self.manifest_hash([item.id], to.id, audience),
            "proposed_by": {"actor": actor, "principal": token.principal, "client": token.client},
            "reason": reason,
            "created_at": now_iso(),
        }
        with self.backend.atomic():  # the proposal and its entry, together (GHSA-2478-6jv5-83ff)
            # rest.md §4.4: no proposal is parked that would meet a taken name; a proposal
            # carries no replace, so none is offered here, to anyone.
            self.named_into(item.id, to.id, token, copy=kind == "copy", offer=False)
            self.backend.put_proposal(proposal)
            self.ledger.append(
                "gate.propose",
                actor=actor,
                principal=token.principal,
                subject=proposal["id"],
                scope=to.id,
                items=[item.id],
                audience_delta=[d["client"] for d in delta],
                reason=reason,
            )
        return {"moved": False, "gate": "pending", "proposal": proposal}

    def execute(self, proposal_id: str, *, token: Token, actor: str,
                bound: str | None = None, replace: str | None = None) -> dict[str, Any]:
        """Carry out an open proposal. `bound`, where a presence page gives it, is the
        `item_binding` of the proposal's items as the page that armed it read them (rest.md §4.2
        item 3): read otherwise under the lock, the act is refused before anything is written and
        the proposal stays open. `replace`, a file's id, counts only where the proposal names one
        item (rest.md §4.4): that file is removed once the item has landed, in the same step."""
        self._human_only(token, "gate.confirm")
        p = self.backend.get_proposal(proposal_id)
        if not p or p["status"] != "open" or not self.decides_over(token, p):
            raise TrustError("no open proposal with that id")
        # Everything the decision rests on is read under the write lock that the move takes, so
        # what is executed is exactly what was checked: the proposal still open (#118) and still
        # the decider's to decide, the target, no quarantined item, and the manifest and source
        # unchanged (approve-what-you-saw; a1r on #146 and #149). A racing decider waits on
        # BEGIN IMMEDIATE and then reads the outcome.
        stale_reason = None
        copies: list[str] = []
        with self.backend.atomic():
            self._still_open(p["id"], token)
            to = self.backend.get_node(p["to"])
            if not to:
                raise TrustError("target scope no longer exists")
            items = [self.backend.get(x) for x in p["items"]]
            if bound is not None and item_binding(p["items"], self.backend.get) != bound:
                raise TrustError("changed since it was armed")
            if any(i and i.status == "quarantined" for i in items):
                # Quarantined after it was parked: the manifest still matches, but a manifest
                # holding a quarantined item cannot be approved (step-up spec §11, R5). The
                # proposal stays open, because Deny still is. Which event the ENGINE writes for
                # this refusal is #125 (approval.stale means drift and a stale proposal); until
                # then the presence layer records it (step_up `closed`, reason `refused`).
                raise TrustError("Contains a quarantined item. It cannot move.")
            stale_reason = self._stale_reason(p, items, to)
            if stale_reason:
                p["status"] = "stale"
                self.backend.put_proposal(p)
                # A TOCTOU refusal is not a human "no": its own event (freeze item 39).
                self.ledger.append(
                    "approval.stale",
                    actor=actor,
                    principal=token.principal,
                    subject=p["id"],
                    reason=stale_reason,
                )
            else:
                proposer = (p.get("proposed_by") or {}).get("principal", "client")
                reset = []
                taken: set[str] = set()  # a second item meets the name the first one took
                one = replace if len(p["items"]) == 1 else None
                # Every move, the status and the chain entry land together: a failure on item k
                # rolls back items 1…k-1 too, so a failed approval has moved nothing.
                for item in items:
                    if not item:
                        continue
                    try:  # rest.md §4.4: each item's name, just before it lands
                        old, named = self.named_into(item.id, to.id, token, replace=one,
                                                     offer=one is not None,
                                                     copy=p.get("kind") == "copy", taken=taken)
                    except FileNameTaken as e:
                        raise ApproveNameTaken(e.replace) from e
                    if p.get("kind") == "copy":
                        # A copy is a new write: it lands unverified whoever proposed it.
                        copies.append(self._do_copy(item, to, actor, token, named=named,
                                                    replaces=old).id)
                        continue
                    if self._reset_if_agent_run(item, proposer):
                        reset.append(item.id)
                    self._do_move(item, to, actor, token, replaces=old)
                p["status"] = "executed"
                p["executed_at"] = now_iso()
                p["approved_by"] = actor
                self.backend.put_proposal(p)
                self.ledger.append(
                    "approval.execute",
                    actor=actor,
                    principal=token.principal,
                    subject=p["id"],
                    scope=to.id,
                    items=p["items"],
                    manifest=p["manifest"],
                    reset=reset,
                )
        if stale_reason:
            # Raised after the transaction commits, so the stale status and its event stay.
            raise TrustError("manifest changed since the proposal was made — re-propose")
        # A copy's caller learns the new items, which the stored proposal does not name.
        return {**p, "copies": copies} if copies else p

    def approve_names(self, proposal_id: str, token: Token,
                      replace: str | None = None) -> ContextItem | None:
        """rest.md §4.4: what an approve of the open proposal `proposal_id` by `token` meets in
        its target, read under the caller's write lock and writing nothing, before any confirm
        is concluded. The proposal, its target and its items are read again by their ids. One
        that is quarantined or stale meets nothing here: `execute` gives its own answer. Else
        each item is checked as `execute` checks it, a second item meeting the first:
        `ApproveNameTaken` for a taken name, with the file's id where the approver could replace
        it and the proposal names one item; the file `replace` names, where it counts; or None."""
        self._human_only(token, "gate.confirm")
        self._still_open(proposal_id, token)
        p = self.backend.get_proposal(proposal_id)
        to = self.backend.get_node(p["to"]) if p else None
        if p is None or to is None:
            raise TrustError("no open proposal with that id")
        items = [self.backend.get(x) for x in p["items"]]
        if any(i and i.status == "quarantined" for i in items) or self._stale_reason(p, items, to):
            return None
        one = len(p["items"]) == 1
        taken: set[str] = set()
        found = None
        for item in items:
            if not item:
                continue
            try:
                old, _named = self.named_into(item.id, to.id, token,
                                              replace=replace if one else None, offer=one,
                                              copy=p.get("kind") == "copy", taken=taken)
            except FileNameTaken as e:
                raise ApproveNameTaken(e.replace) from e
            found = old or found
        return found

    def _stale_reason(self, p: dict[str, Any], items: list[ContextItem | None],
                      to: Node) -> str | None:
        """Why an open proposal can no longer be approved as it was made, read under the caller's
        lock and writing nothing: its manifest, an item's source, or who would newly see it
        changed (approve-what-you-saw). None where it stands as it was proposed."""
        current = self.manifest_hash(p["items"], p["to"], self.audience(to))
        moved = [i for i in items if not i or i.scope != p["from"]]  # the source is bound too
        # The delta the decider is shown is bound as well: it is computed again from where
        # the source stands now, so a move of the source's place since the proposal (rest.md
        # §4.8) makes it stale rather than approvable against the old parent's audience.
        frm = self.backend.get_node(p["from"])
        shifted = not moved and (
            frm is None
            or {d["token"] for d in self.delta(frm, to)[2]}
            != {d["token"] for d in p.get("audience_delta") or []}
        )
        if moved:
            return "an item moved since the proposal (TOCTOU)"
        if current != p["manifest"]:
            return "manifest changed since proposal (TOCTOU)"
        return "who would newly see it changed since the proposal (TOCTOU)" if shifted else None

    def deny(self, proposal_id: str, *, token: Token, actor: str) -> dict[str, Any]:
        self._human_only(token, "gate.confirm")
        p = self.backend.get_proposal(proposal_id)
        if not p or p["status"] != "open" or not self.decides_over(token, p):
            raise TrustError("no open proposal with that id")
        p["status"] = "denied"
        with self.backend.atomic():
            self._still_open(p["id"], token)
            self.backend.put_proposal(p)
            self.ledger.append(
                "approval.deny", actor=actor, principal=token.principal, subject=p["id"]
            )
        return p

    def _still_open(self, proposal_id: str, token: Token) -> None:
        """Re-read the proposal under the write lock and refuse unless it is still open (#118)
        and still the decider's: the token re-read (a revoke since the pre-lock check counts) and
        its coverage of both ends re-checked against the tree as it now stands (a1r on #149).
        The checks above run before the lock, so two deciders (a lifeboat tab and a CLI `trust
        approve`) could both see it open; `atomic()` takes BEGIN IMMEDIATE, so whichever decides
        second waits here, then finds it decided and lands nothing. The answer is the one a
        missing id gets."""
        current = self.backend.get_proposal(proposal_id)
        fresh = self.refresh(token)
        if not current or current["status"] != "open" or not fresh:
            raise TrustError("no open proposal with that id")
        if not self.decides_over(fresh, current):
            raise TrustError("no open proposal with that id")

    def decides_over(self, token: Token, proposal: dict[str, Any]) -> bool:
        """Whether `token` may decide (or see) this proposal: it covers both ends of the move,
        as `move` requires of whoever proposes one (#131). A token that does not is answered as
        if the proposal did not exist."""
        frm, to = self.backend.get_node(proposal["from"]), self.backend.get_node(proposal["to"])
        return bool(frm and to and self.covers(token, frm) and self.covers(token, to))

    def proposal_now(self, proposal: dict[str, Any]) -> dict[str, Any]:
        """A proposal as every surface shows it: a copy whose `from_path` and `to_path` are
        rendered from its ids as they stand now, null for an end whose place is gone (rest.md
        §4.1's `<proposal>`, §4.5). What is stored, and what it is decided on, are its ids."""
        def now(node_id: str) -> str | None:
            node = self.backend.get_node(node_id)
            return self.nodes.path(node) if node else None
        return {**proposal, "from_path": now(proposal["from"]), "to_path": now(proposal["to"])}

    # -- internals -------------------------------------------------------------------------------
    @staticmethod
    def _reset_if_agent_run(item: ContextItem, principal: str) -> bool:
        """An agent-run move lands its item unverified, on every path (silent or approved): the
        landing is a write, and writes land unverified (step-up spec §11). Whether a human-run
        move keeps a verified status is the freeze's open trust-on-copy question (#121); until it
        is settled, human-run moves keep it. The reset is recorded on the chain by the caller."""
        if principal == "interactive" or item.status != "verified":
            return False
        item.trust = {"status": "unverified"}
        return True

    def _landing(self, to: Node, token: Token) -> Node:
        """The destination as it stands under the caller's write lock (rest.md §4.8, "Where a write
        lands"): a place that is gone, removed included, takes nothing, the same answer as one
        that never was; and one that `token`'s grant, read again there, does not cover as it
        stands there, its parents read under the lock too, takes nothing either, the answer an
        uncovered place gets."""
        current = self.backend.get_node(to.id)
        if current is None or not self.covers_now(token, current):
            raise TrustError("not found")
        return current

    def covers_now(self, token: Token, node: Node) -> bool:
        """Whether `token`'s grant, read again as it stands now (`refresh`: a minted token re-read,
        a grant re-derived), covers `node`: the check a write makes under its lock, so a revoke or
        a narrowing stored since the request's first check counts (rest.md §4.8). The request's
        own token must cover `node` too, and a grant that is gone covers nothing."""
        if not self.covers(token, node):
            return False
        fresh = self.refresh(token)
        return fresh is not None and self.covers(fresh, node)

    def _do_move(self, item: ContextItem, to: Node, actor: str, token: Token, *,
                 replaces: ContextItem | None = None) -> None:
        """The move, and where `replaces` is given the file of its name removed after it, in the
        caller's block, the two entries naming each other (rest.md §4.4)."""
        principal = token.principal
        to = self._landing(to, token)
        frm = item.scope
        item.scope = to.id
        item.visibility["ring"] = to.type
        item.lifecycle = mutated(item.lifecycle, now_iso())  # context-item.md §6
        self.backend.put(item)
        self.ledger.append(
            "item.move", actor=actor, principal=principal, subject=item.id, scope=to.id, from_=frm,
            **({} if replaces is None else {"replaces": replaces.id}),
        )
        if replaces is not None and self.replaced is not None:
            self.replaced(token, replaces, item)  # after the move: the item holds its bytes

    def _do_copy(self, item: ContextItem, to: Node, actor: str, token: Token, *,
                 named: dict[str, Any] | None = None,
                 replaces: ContextItem | None = None) -> ContextItem:
        """A new item at `to`: a fresh id, unverified (a copy is a new write), derived from the
        source, so quarantining the source reaches the copy too. An artifact's bytes are not
        duplicated: the copy names the same `content.sha256` ([0.3 · 41]'s dedup). `named` is
        what its name check writes in its content (`named_into`); `replaces`, the file of its
        name removed after it, in the caller's block (rest.md §4.4)."""
        from egzos.serving import without_lossy_inline  # a copy stores no lossy `inline` (#407)

        principal = token.principal
        to = self._landing(to, token)
        now = now_iso()
        new = ContextItem.from_dict(without_lossy_inline(item.to_dict()))
        new.id = ulid()
        new.scope = to.id
        new.trust = {"status": "unverified"}
        new.provenance = {k: v for k, v in item.provenance.items() if k != "approved_by"} | {
            "derived_from": item.id
        }
        new.lifecycle = {"created_at": now, "updated_at": now, "version": 1}
        new.visibility = {**item.visibility, "ring": to.type}
        new.content.update(named or {})
        self.backend.put(new)
        self.ledger.append(
            "item.copy", actor=actor, principal=principal, subject=new.id, scope=to.id,
            **{"from": item.id},
            **({} if replaces is None else {"replaces": replaces.id}),
            **{k: v for k, v in (named or {}).items() if k in ("auto_title", "filename")},
        )
        if replaces is not None and self.replaced is not None:
            self.replaced(token, replaces, new)  # after the copy: it holds the bytes
        return new

    @staticmethod
    def _human_only(token: Token, act: str) -> None:
        if token.principal != "interactive":
            raise HumanOnly(f"{act} is a human-only act; a client principal can only propose")


def _role_name(capabilities: list[str]) -> str:
    """The largest role bundle the capabilities hold, read from `ROLE_BUNDLES` — never a second
    mapping beside it."""
    caps = set(capabilities)
    held = [role for role, bundle in ROLE_BUNDLES.items() if bundle <= caps]
    return max(held, key=lambda role: len(ROLE_BUNDLES[role]), default="reader")
