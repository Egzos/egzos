# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The two S3 calls the open-time sweep makes past OpenDAL, which offers neither (storage.md §4):
ListMultipartUploads under the staging prefix, and AbortMultipartUpload of one upload, each signed
with AWS Signature Version 4, path-style against the configured endpoint, from the standard library
alone: built rather than bought on the Chief's recorded yes (decisions v0.7 §AR), it makes those
two requests and no other, and only for keys under the place's own prefix with no empty, `.` or
`..` step past it: a listing is asked under it and gives back only such keys that start with what
was asked, and an upload is ended only where its key is one. Every request has a timeout of
`TIMEOUT` seconds, follows no redirect and reads at most `MOST` bytes of an answer; a listing whose
pages do not all answer as expected is no listing. A caller gives the calls one time to end by,
which the listing and the ends it leads to share (`LISTING_SECONDS` where none is given): no
request starts past it and no piece of an answer is asked for past it; each piece is one read from
the socket, which waits at most what was left of that time when the request started. An answer is
read as UTF-8 text that declares nothing: one that carries a document type, an entity, a comment or
a CDATA section is no listing, whatever XML library is underneath. No error raised here carries the
endpoint, the bucket, a key or an answer's body."""

from __future__ import annotations

import datetime
import hashlib
import hmac
import time
import urllib.error
import urllib.parse
import urllib.request
import xml.etree.ElementTree as ET
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

#: Seconds a request's socket may wait.
TIMEOUT = 10
#: The most of an answer read, in pieces of `PIECE`; a longer one does not parse, and so is no
#: answer.
MOST = 1 << 19
PIECE = 1 << 16
#: The most pages one listing follows; the uploads it asks for on a page, and the most it takes
#: from one; the most it keeps; and the seconds it may take where its caller gives no time.
PAGES = 100
PAGE = 200
PAGE_MOST = 1000
KEPT = 1000
LISTING_SECONDS = 20
EMPTY = hashlib.sha256(b"").hexdigest()


class Unanswered(Exception):
    """A request that did not answer as expected, or was not made because its key is not under
    the place's prefix; its text names no endpoint, bucket or key."""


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


def _send(method: str, url: str, headers: dict[str, str],
          until: float | None = None) -> tuple[int, bytes]:
    """One request: its status and at most `MOST` bytes of its body, read a piece at a time, each
    piece one read from the socket, and none asked for past `until`, a `time.monotonic` value. An
    answer that is no 2xx is its status alone, its connection closed."""
    wait = TIMEOUT if until is None else max(0.05, min(TIMEOUT, until - time.monotonic()))
    request = urllib.request.Request(url, method=method, headers=headers)
    try:
        with _OPENER.open(request, timeout=wait) as answer:
            body = bytearray()
            while len(body) < MOST:
                if until is not None and time.monotonic() > until:
                    raise TimeoutError
                piece = answer.read1(min(PIECE, MOST - len(body)))
                if not piece:
                    break
                body += piece
            return answer.status, bytes(body)
    except urllib.error.HTTPError as refused:
        status = refused.code
        refused.close()
        return status, b""


class Calls:
    """The two calls on `place`. `send` is the transport, a seam for tests; any error it raises,
    and any answer but a 2xx, is `Unanswered`, raised from nothing."""

    def __init__(self, place: S3Place,
                 send: Callable[..., tuple[int, bytes]] = _send,
                 clock: Callable[[], datetime.datetime] = lambda: datetime.datetime.now(
                     datetime.UTC)):
        self.place, self.send, self.clock = place, send, clock

    def _clean(self, key: str, under: bool = False) -> bool:
        """Whether `key` is under the place's own prefix with no empty, `.` or `..` step past it
        (`under`: a prefix to list, which may end in a slash). No prefix: the whole bucket."""
        root = self.place.prefix.strip("/")
        steps = key[len(root) + 1 if root else 0:].split("/")
        return (not root or key.startswith(f"{root}/")) and not any(
            step in ("", ".", "..") for step in (steps[:-1] if under and not steps[-1] else steps))

    def _call(self, method: str, key: str, query: dict[str, str], until: float) -> bytes:
        failed = time.monotonic() > until
        try:
            body = b"" if failed else self._request(method, key, query, until)
        except Exception:  # noqa: BLE001 — a transport's text can carry the URL
            failed = True
        if failed:  # raised past the except block, so nothing is chained
            raise Unanswered("the object store did not answer as expected")
        return body

    def _request(self, method: str, key: str, query: dict[str, str], until: float) -> bytes:
        spelled = self.place.endpoint  # without a scheme, https, as OpenDAL reads it
        endpoint = urllib.parse.urlsplit(spelled if "://" in spelled else f"https://{spelled}")
        if endpoint.scheme not in ("http", "https") or not endpoint.netloc:
            raise ValueError("not an http endpoint")
        path = f"{endpoint.path.rstrip('/')}/{_q(self.place.bucket)}/{_q(key, '-_.~/')}"
        headers = sign(method, endpoint.netloc, path, query, self.place.region,
                       self.place.keys(), self.clock())
        query_text = "&".join(f"{_q(k)}={_q(v)}" for k, v in sorted(query.items()))
        status, body = self.send(method, f"{endpoint.scheme}://{endpoint.netloc}{path}"
                                 + (f"?{query_text}" if query_text else ""), headers, until)
        if not 200 <= status < 300:
            raise ValueError("not a 2xx")
        return body

    def uploads(self, under: str, keep: Callable[[str], bool] = lambda key: True,
                kept: int = KEPT, until: float | None = None) -> list[tuple[str, str]]:
        """The unfinished uploads whose key starts with `under` and that `keep` takes, as (key,
        upload id), a page at a time, at most `kept` of them: the rest wait for the next listing.
        A key a page lists that does not start with `under`, or is not `_clean`, is left out,
        whatever the service answered. `Unanswered` where `under` is not `_clean` (nothing is sent),
        any page is not a listing, the pages do not end, or the whole is not done by `until`, a
        `time.monotonic` value (`LISTING_SECONDS` from now where none)."""
        if not self._clean(under, under=True):
            raise Unanswered("the place does not hold that key")
        if until is None:
            until = time.monotonic() + LISTING_SECONDS
        found: list[tuple[str, str]] = []
        markers: dict[str, str] = {}
        for _ in range(PAGES):
            body = self._call("GET", "", {"uploads": "", "prefix": under,
                                          "max-uploads": str(PAGE), **markers}, until)
            try:
                page, truncated, after = _page(body)
            except Exception:  # noqa: BLE001 — not a listing
                page = None
            if page is None:
                raise Unanswered("the object store did not answer with a listing")
            found += [upload for upload in page if upload[0].startswith(under)
                      and self._clean(upload[0]) and keep(upload[0])]
            if len(found) >= kept:
                return found[:kept]
            if not truncated:
                return found
            if not after or after == tuple(markers.values()):
                break
            markers = {"key-marker": after[0], "upload-id-marker": after[1]}
        raise Unanswered("the object store's listing did not end")

    def end(self, key: str, upload_id: str, until: float | None = None) -> None:
        """Abort the upload `upload_id` of `key`, within `TIMEOUT` seconds and by `until`, a
        `time.monotonic` value, where one is given; `Unanswered` where it is past already, or
        where `key` is not `_clean` (nothing is sent)."""
        if not self._clean(key):
            raise Unanswered("the place does not hold that key")
        deadline = time.monotonic() + TIMEOUT
        self._call("DELETE", key, {"uploadId": upload_id},
                   deadline if until is None else min(deadline, until))


def _page(body: bytes) -> tuple[list[tuple[str, str]], bool, tuple[str, str] | None]:
    """One ListMultipartUploads answer: its uploads, whether more follow, and the markers after it.
    Raises where it is not one: text that is not UTF-8, that declares anything (a listing carries
    no document type, entity, comment or CDATA section), or that holds more than `PAGE_MOST`
    uploads. The text is parsed as text, so an encoding it names for itself is not followed."""
    text = body.decode("utf-8")
    if "<!" in text:
        raise ValueError("not a listing")
    root = ET.fromstring(text)
    ns = root.tag[:root.tag.index("}") + 1] if root.tag.startswith("{") else ""
    if root.tag != f"{ns}ListMultipartUploadsResult":
        raise ValueError("not a listing")
    page = []
    for upload in root.iter(f"{ns}Upload"):
        key, upload_id = upload.findtext(f"{ns}Key"), upload.findtext(f"{ns}UploadId")
        if not key or not upload_id:
            raise ValueError("an upload without a key or an id")
        page.append((key, upload_id))
        if len(page) > PAGE_MOST:
            raise ValueError("not a listing")
    truncated = (root.findtext(f"{ns}IsTruncated") or "false").strip().lower()
    if truncated not in ("true", "false"):
        raise ValueError("not a listing")
    key_marker = root.findtext(f"{ns}NextKeyMarker") or ""
    id_marker = root.findtext(f"{ns}NextUploadIdMarker") or ""
    return page, truncated == "true", (key_marker, id_marker) if key_marker else None
