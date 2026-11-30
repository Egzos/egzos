# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The two S3 calls the open-time sweep makes past OpenDAL (storage.md §4), with no network: the
signature against AWS's published Signature Version 4 examples, the listing read from canned
answers and its pages followed, and an answer that is not a listing, or none, giving nothing, with
no endpoint, bucket or key in any error or log line."""

from __future__ import annotations

import datetime
import logging
import urllib.error
from urllib.parse import parse_qs, urlsplit

import opendal
import pytest

from egzos._ids import ulid
from egzos.store import _multipart
from egzos.store._multipart import Calls, S3Place, Unanswered, sign
from egzos.store.objects import ObjectBlobStore

EXAMPLE = ("AKIAIOSFODNN7EXAMPLE", "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY")
SECRET_ENDPOINT = "http://endpoint-name.invalid:19961"
PLACE = S3Place(endpoint=SECRET_ENDPOINT, region="r", bucket="bucket-name", prefix="pre/fix",
                keys=lambda: ("key-id-value", "key-secret-value"))
NAME, OTHER = ulid(), ulid()


@pytest.mark.parametrize(("query", "signature"), [
    ({"lifecycle": ""}, "fea454ca298b7da1c68078a5d1bdbfbbe0d65c699e0f91ac7a200a0136783543"),
    ({"max-keys": "2", "prefix": "J"},
     "34b48302e7b5fa45bde8084f4b7868a86f0a534bc59db6670ed5711ef69dc6f7"),
])
def test_the_signature_matches_the_published_examples(query, signature):
    headers = sign("GET", "examplebucket.s3.amazonaws.com", "/", query, "us-east-1", EXAMPLE,
                   datetime.datetime(2013, 5, 24, tzinfo=datetime.UTC))
    assert headers["Authorization"].endswith(f"Signature={signature}")
    assert "Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request" in (
        headers["Authorization"])


def _page(uploads, truncated=False, after=None):
    items = "".join(f"<Upload><Key>{k}</Key><UploadId>{i}</UploadId></Upload>" for k, i in uploads)
    more = f"<NextKeyMarker>{after[0]}</NextKeyMarker><NextUploadIdMarker>{after[1]}" \
           "</NextUploadIdMarker>" if after else ""
    return (b'<?xml version="1.0"?><ListMultipartUploadsResult '
            b'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            + f"<IsTruncated>{'true' if truncated else 'false'}</IsTruncated>{more}{items}"
              "</ListMultipartUploadsResult>".encode())


def _store(answers, seen=None):
    """A memory store told it is on `PLACE`, whose requests get `answers` in turn."""
    store = ObjectBlobStore(opendal.Operator("memory"), s3=PLACE)

    def send(method, url, headers):
        if seen is not None:
            seen.append((method, url))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    store._calls.send = send
    return store


def test_the_listing_follows_its_pages_and_keeps_only_own_names_under_the_prefix():
    seen = []
    store = _store([(200, _page([(f"pre/fix/staging/{NAME}", "a"), ("pre/fix/staging/x", "b")],
                                truncated=True, after=(f"pre/fix/staging/{NAME}", "a"))),
                    (200, _page([(f"pre/fix/staging/{OTHER}", "c"), (f"elsewhere/{OTHER}", "d"),
                                 (f"pre/fix/staging/{OTHER}/deeper", "e")]))], seen)
    assert store._own_uploads() == sorted([(NAME, "a"), (OTHER, "c")])
    first, second = (parse_qs(urlsplit(url).query, keep_blank_values=True) for _, url in seen)
    assert first == {"prefix": ["pre/fix/staging/"], "uploads": [""]}
    assert second["key-marker"] == [f"pre/fix/staging/{NAME}"]
    assert second["upload-id-marker"] == ["a"]
    assert all(urlsplit(url).path == "/bucket-name/" for _, url in seen)  # path-style


def test_an_upload_is_ended_by_its_own_key_and_id():
    seen = []
    store = _store([(204, b"")], seen)
    assert store._end_upload(NAME, "id/with&parts")
    method, url = seen[0]
    assert method == "DELETE" and urlsplit(url).path == f"/bucket-name/pre/fix/staging/{NAME}"
    assert parse_qs(urlsplit(url).query) == {"uploadId": ["id/with&parts"]}
    with pytest.raises(ValueError):
        store._end_upload("pre/fix/other", "x")


@pytest.mark.parametrize("answers", [
    [(200, b"<Error><Code>AccessDenied</Code></Error>")],
    [(200, b"<ListMultipartUploadsResult><IsTruncated>tr")],
    [(403, _page([]))],
    [TimeoutError("timed out")],
    [OSError(f"{SECRET_ENDPOINT}/bucket-name refused key-id-value")],
    [(200, _page([(f"pre/fix/staging/{NAME}", "a")], truncated=True, after=("k", "a"))),
     (200, _page([], truncated=True, after=("k", "a")))],  # a marker that does not move
    [(200, _page([(f"pre/fix/staging/{NAME}", "a")], truncated=True))],  # no marker to go on
])
def test_any_answer_that_is_not_a_whole_listing_gives_nothing_and_names_no_place(answers, caplog):
    store = _store(answers)
    with caplog.at_level(logging.WARNING):
        assert store._own_uploads() == []
    assert len(caplog.records) == 1
    text = caplog.text + "".join(str(r.args) for r in caplog.records)
    for secret in ("endpoint-name", "bucket-name", "pre/fix", "key-id-value", "key-secret-value"):
        assert secret not in text


def test_a_failed_call_raises_nothing_that_names_the_place():
    calls = Calls(PLACE, send=lambda *a: (_ for _ in ()).throw(OSError(SECRET_ENDPOINT)))
    with pytest.raises(Unanswered) as raised:
        calls.end(f"pre/fix/staging/{NAME}", "a")
    assert "endpoint-name" not in str(raised.value) and raised.value.__cause__ is None
    assert raised.value.__context__ is None and "bucket-name" not in repr(PLACE)


def test_a_store_on_no_s3_service_lists_and_ends_nothing():
    store = ObjectBlobStore(opendal.Operator("memory"))
    assert store._own_uploads() == [] and store._end_upload(NAME, "a") is False


def test_an_upload_not_ended_is_logged_once_naming_nothing(caplog):
    store = _store([(403, b"<Error/>")])
    with caplog.at_level(logging.WARNING):
        assert store._end_upload(NAME, "a") is False
    assert len(caplog.records) == 1
    assert "bucket-name" not in caplog.text and "endpoint-name" not in caplog.text


def test_with_no_prefix_staging_is_at_the_buckets_root():
    seen = []
    store = ObjectBlobStore(opendal.Operator("memory"), s3=S3Place(
        endpoint="endpoint-name.invalid", region="r", bucket="b", prefix="", keys=PLACE.keys))
    store._calls.send = lambda m, url, h: seen.append(url) or (
        200, _page([(f"staging/{NAME}", "a"), (f"x/staging/{OTHER}", "b")]))
    assert store._own_uploads() == [(NAME, "a")]
    assert urlsplit(seen[0]).scheme == "https" and urlsplit(seen[0]).path == "/b/"


def test_a_request_has_a_short_timeout_follows_no_redirect_and_reads_at_most_a_mebibyte(
        monkeypatch):
    asked = {}

    class Answer:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, most):
            asked["most"] = most
            return b""

    def open_(request, timeout):
        asked["timeout"] = timeout
        return Answer()

    monkeypatch.setattr(_multipart._OPENER, "open", open_)
    assert _multipart._send("GET", "http://h.invalid/", {}) == (200, b"")
    assert asked == {"timeout": 10, "most": 1 << 20}
    assert _multipart._NoRedirect().redirect_request() is None


def test_an_answer_that_is_no_2xx_is_its_status_alone_with_its_connection_closed(monkeypatch):
    closed = []

    class Refused(urllib.error.HTTPError):
        def close(self):
            closed.append(True)

    def open_(request, timeout):
        raise Refused("http://h.invalid/", 403, "no", None, None)

    monkeypatch.setattr(_multipart._OPENER, "open", open_)
    assert _multipart._send("GET", "http://h.invalid/", {}) == (403, b"")
    assert closed == [True]
