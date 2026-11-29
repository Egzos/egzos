# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
An upload's address at the REST door (rest.md §4.4 item 2a): `PUT /v1/uploads/<id>?opener=&size=
&sha256=&expires_at=&sig=`, a `PUT` that carries no `Authorization` header.

The descriptor is the whole credential, so no bearer is read. Its checks run in the contract's
order, each on arrival and before a byte of the body is read, and every refusal is §3's one
refusal, whichever check it was. A descriptor that does not verify names no caller: the throttle
counts it, and the window's `rest.tally` tallies it under `forged`. One that verifies is its
opener's: that token's bucket is read before check 3, and a refusal at check 3 or 4 counts in it
and appends `context.fetch` with the check, its `ref` the upload's id, attributed to the opener.
No entry carries the address's `sig` or `expires_at`. Check 4 spends the address, whatever the
later checks decide. Check 5 marks the opener's upload as receiving until the address's cut-off,
and check 6 reads the opener once; a refusal at either is traced and counted as one at check 3
is, its mark cleared. The door then admits the transfer and reads its bytes as item 2 does.
"""

from __future__ import annotations

from typing import Any

from egzos._ids import is_ulid
from egzos._term import traced
from egzos._types import UPLOAD_ADDRESS_LIFETIME_SECONDS, UploadAddress
from egzos.api.blobs import _SIG, _TOKEN
from egzos.api.throttle import Throttle
from egzos.container import Container
from egzos.ledger import attributed
from egzos.model import Token
from egzos.store.blobs import ADDRESS_QUERY, _is_digest
from egzos.store.uploads import ADDRESS_CUTOFF_SECONDS, Admission
from egzos.trust import _SIZE, grant_expiry


def descriptor(upload_id: str, params: Any) -> UploadAddress | None:
    """Check 1: the path's id, and the five parameters, each once and well-formed; `size` in its
    one decimal form."""
    if set(params.keys()) != set(ADDRESS_QUERY) or len(params.multi_items()) != len(ADDRESS_QUERY):
        return None
    address: UploadAddress = {"upload": upload_id, "opener": params["opener"],
                              "size": params["size"], "sha256": params["sha256"],
                              "expires_at": params["expires_at"], "sig": params["sig"]}
    if (is_ulid(upload_id) and _TOKEN.fullmatch(address["opener"])
            and _SIZE.fullmatch(address["size"]) and _is_digest(address["sha256"])
            and _SIG.fullmatch(address["sig"]) and grant_expiry(address["expires_at"]) is not None):
        return address
    return None


def checked(c: Container, throttle: Throttle, source: str | None, upload_id: str,
            params: Any) -> tuple[str, Token, Admission] | None:
    """Checks 1 to 6 on an address, with the trace and the bucket each refusal takes: None for
    §3's refusal, or the opener's id, its token as it stands now, and check 5's mark. A store
    that waits past the bounded wait at check 4, 5 or a refusal's entry raises `StorageBusy`."""
    address = descriptor(upload_id, params)                                 # 1
    if address is None or not c.trust.verify_address(address):              # 2
        throttle.count(source, refused=False, forged=True)
        return None
    opener = address["opener"]
    if throttle.token_holds(opener):
        # §2 item 7: counted and not evaluated, so neither spent nor traced; its release is.
        throttle.count_token(opener, refused=True)
        return None
    expires = grant_expiry(address["expires_at"]) or 0.0
    if expires <= c.trust.clock():                                          # 3
        failed = 3
    elif not c.trust.spend_address(address):                                # 4
        failed = 4
    else:
        # The opener as it stands now: never None, as an id no record holds is a revoked stand-in.
        token = c.trust.named(opener)
        # A busy store here appends nothing: the entry would need the very lock that did not
        # come free (a1p). The address stays spent.
        taken = c.uploads.mark(token, upload_id, int(address["size"]), address["sha256"],
                               expires + ADDRESS_CUTOFF_SECONDS)            # 5
        if taken is None:
            failed = 5
        else:
            held = False
            try:
                held = c.trust.remembers(token, taken.record,
                                         expires - UPLOAD_ADDRESS_LIFETIME_SECONDS)  # 6
            finally:
                if not held:  # refused, or failed: its mark is cleared either way
                    c.uploads.unmark(upload_id, taken.name)
            if held:
                return opener, token, taken
            failed = 6
    refused(c, throttle, opener, upload_id, failed)
    return None


def refused(c: Container, throttle: Throttle, opener: str, upload_id: str, failed: int) -> None:
    """A refusal at check 3 or later, of an address whose `sig` verified: counted in the opener's
    bucket, then `context.fetch` with the check, attributed to the opener as it stands now."""
    token = c.trust.named(opener)
    throttle.count_token(opener, refused=False)
    with attributed(token):
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, ref=traced(upload_id), token=opener, check=failed,
                        items=[], layers=[], withheld=0)
