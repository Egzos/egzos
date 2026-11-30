# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The two S3 calls the open-time sweep makes past OpenDAL, which offers neither (storage.md §4):
ListMultipartUploads under the staging prefix, and AbortMultipartUpload of one upload, each signed
with AWS Signature Version 4, path-style against the configured endpoint, from the standard
library alone. Every request has a timeout of `TIMEOUT` seconds, follows no redirect and reads at
most `MOST` bytes of an answer; a listing whose pages do not all answer as expected is no listing.
No error raised here carries the endpoint, the bucket, a key or an answer's body."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

#: Seconds a request may take.
TIMEOUT = 10
#: The most of an answer read; a longer one does not parse, and so is no answer.
MOST = 1 << 20
#: The most pages one listing follows.
PAGES = 100
EMPTY = hashlib.sha256(b"").hexdigest()


class Unanswered(Exception):
    """A request that did not answer as expected; its text names no endpoint, bucket or key."""


@dataclass(frozen=True, repr=False)
class S3Place:
    """Where the blob root is on an S3 service, and how to read its keys: `keys` reads them where
    they are kept each time a request is signed, so no attribute holds them."""

    endpoint: str
    region: str
    bucket: str
    prefix: str
    keys: Callable[[], tuple[str, str]]

    def __repr__(self) -> str:
        return "S3Place(...)"


def _q(text: str, safe: str = "-_.~") -> str:
    return urllib.parse.quote(text, safe=safe)


def sign(method: str, host: str, path: str, query: dict[str, str], region: str,
         keys: tuple[str, str], now: datetime.datetime) -> dict[str, str]:
    """The headers that sign a request with no body: `path` is already encoded, `query` is not."""
    key_id, secret = keys
    canonical_query = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(query.items()))
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    headers = {"host": host, "x-amz-content-sha256": EMPTY, "x-amz-date": stamp}
    signed = ";".join(sorted(headers))
    request = "\n".join([method, path, canonical_query,
                         "".join(f"{k}:{headers[k]}\n" for k in sorted(headers)), signed, EMPTY])
    scope = f"{day}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope,
                         hashlib.sha256(request.encode()).hexdigest()])
    k = ("AWS4" + secret).encode()
    for part in (day, region, "s3", "aws4_request"):
        k = hmac.new(k, part.encode(), hashlib.sha256).digest()
    signature = hmac.new(k, to_sign.encode(), hashlib.sha256).hexdigest()
    return {"x-amz-content-sha256": EMPTY, "x-amz-date": stamp,
            "Authorization": f"AWS4-HMAC-SHA256 Credential={key_id}/{scope}, "
                             f"SignedHeaders={signed}, Signature={signature}"}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_OPENER = urllib.request.build_opener(_NoRedirect)


def _send(method: str, url: str, headers: dict[str, str]) -> tuple[int, bytes]:
    """One request: its status and at most `MOST` bytes of its body. An answer that is no 2xx is
    its status alone, its connection closed."""
    request = urllib.request.Request(url, method=method, headers=headers)
    try:
        with _OPENER.open(request, timeout=TIMEOUT) as answer:
            return answer.status, answer.read(MOST)
    except urllib.error.HTTPError as refused:
        status = refused.code
        refused.close()
        return status, b""


class Calls:
    """The two calls on `place`. `send` is the transport, a seam for tests; any error it raises,
    and any answer but a 2xx, is `Unanswered`, raised from nothing."""

    def __init__(self, place: S3Place,
                 send: Callable[[str, str, dict[str, str]], tuple[int, bytes]] = _send,
                 clock: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(
                     datetime.UTC)):
        self.place, self.send, self.clock = place, send, clock

    def _call(self, method: str, key: str, query: dict[str, str]) -> bytes:
        failed = False
        try:
            body = self._request(method, key, query)
        except Exception:  # noqa: BLE001 — a transport's text can carry the URL
            failed = True
        if failed:  # raised past the except block, so nothing is chained
            raise Unanswered("the object store did not answer as expected")
        return body

    def _request(self, method: str, key: str, query: dict[str, str]) -> bytes:
        spelled = self.place.endpoint  # without a scheme, https, as OpenDAL reads it
        endpoint = urllib.parse.urlsplit(spelled if "://" in spelled else f"https://{spelled}")
        if endpoint.scheme not in ("http", "https") or not endpoint.netloc:
            raise ValueError("not an http endpoint")
        path = f"{endpoint.path.rstrip('/')}/{_q(self.place.bucket)}/{_q(key, '-_.~/')}"
        headers = sign(method, endpoint.netloc, path, query, self.place.region,
                       self.place.keys(), self.clock())
        query_text = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(query.items()))
        status, body = self.send(method, f"{endpoint.scheme}://{endpoint.netloc}{path}"
                                 + (f"?{query_text}" if query_text else ""), headers)
        if not 200 <= status < 300:
            raise ValueError("not a 2xx")
        return body

    def uploads(self, under: str) -> list[tuple[str, str]]:
        """Every unfinished upload whose key starts with `under`, as (key, upload id), every page
        followed; `Unanswered` where any page is not a listing, or the pages do not end."""
        found: list[tuple[str, str]] = []
        markers: dict[str, str] = {}
        for _ in range(PAGES):
            body = self._call("GET", "", {"uploads": "", "prefix": under, **markers})
            try:
                page, truncated, after = _page(body)
            except Exception:  # noqa: BLE001 — not a listing
                page = None
            if page is None:
                raise Unanswered("the object store did not answer with a listing")
            found += page
            if not truncated:
                return found
            if not after or after == tuple(markers.values()):
                break
            markers = {"key-marker": after[0], "upload-id-marker": after[1]}
        raise Unanswered("the object store's listing did not end")

    def end(self, key: str, upload_id: str) -> None:
        """Abort the upload `upload_id` of `key`."""
        self._call("DELETE", key, {"uploadId": upload_id})


def _page(body: bytes) -> tuple[list[tuple[str, str]], bool, tuple[str, str] | None]:
    """One ListMultipartUploads answer: its uploads, whether more follow, and the markers after it.
    Raises where it is not one."""
    root = ET.fromstring(body)
    ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
    if root.tag != f"{ns}ListMultipartUploadsResult":
        raise ValueError("not a listing")
    page = []
    for upload in root.iter(f"{ns}Upload"):
        key, upload_id = upload.findtext(f"{ns}Key"), upload.findtext(f"{ns}UploadId")
        if not key or not upload_id:
            raise ValueError("an upload without a key or an id")
        page.append((key, upload_id))
    truncated = (root.findtext(f"{ns}IsTruncated") or "false").strip().lower()
    if truncated not in ("true", "false"):
        raise ValueError("not a listing")
    key_marker = root.findtext(f"{ns}NextKeyMarker") or ""
    id_marker = root.findtext(f"{ns}NextUploadIdMarker") or ""
    return page, truncated == "true", (key_marker, id_marker) if key_marker else None
