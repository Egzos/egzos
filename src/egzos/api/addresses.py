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
later checks decide. Checks 5 to 7 and the transfer are not served yet, so an address past check 4
is spent and answered with §3's refusal, and appends nothing.
"""

from __future__ import annotations

from typing import Any

from egzos._ids import is_ulid
from egzos._types import UploadAddress
from egzos.api.blobs import _SIG, _TOKEN
from egzos.api.throttle import Throttle
from egzos.container import Container
from egzos.ledger import attributed
from egzos.store.blobs import ADDRESS_QUERY, _is_digest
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


def refuse(c: Container, throttle: Throttle, source: str | None, upload_id: str,
           params: Any) -> None:
    """Checks 1 to 4 on an address, with the trace and the bucket each refusal takes. The caller
    answers §3's refusal in every case."""
    address = descriptor(upload_id, params)                                 # 1
    if address is None or not c.trust.verify_address(address):              # 2
        throttle.count(source, refused=False, forged=True)
        return
    opener = address["opener"]
    if throttle.token_holds(opener):
        # §2 item 7: counted and not evaluated, so neither spent nor traced; its release is.
        throttle.count_token(opener, refused=True)
        return
    if (grant_expiry(address["expires_at"]) or 0.0) <= c.trust.clock():    # 3
        failed = 3
    elif not c.trust.spend_address(address):                                # 4
        failed = 4
    else:
        return  # spent; checks 5 to 7 and the transfer are not served yet
    # The opener as it stands now: never None, as an id no record holds is a revoked stand-in.
    token = c.trust.named(opener)
    throttle.count_token(opener, refused=False)
    with attributed(token):
        c.ledger.append("context.fetch", actor=token.owner, principal=token.principal,
                        client=token.client, ref=upload_id, token=opener, check=failed,
                        items=[], layers=[], withheld=0)
