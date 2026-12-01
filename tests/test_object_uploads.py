# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The object store's unfinished uploads for the open-time sweep (storage.md §3.6), on canned
answers with no network: only a key that is the staging prefix followed by a transfer's own name
is listed, an upload is ended by that key alone, a store on no S3 service lists and ends nothing,
and a listing or an end that fails gives nothing and is logged once, naming no endpoint, bucket,
prefix or key."""

from __future__ import annotations

import logging
import time
from urllib.parse import parse_qs, urlsplit

import opendal
import pytest

from egzos._ids import ulid
from egzos.store._multipart import S3Place
from egzos.store.objects import ObjectBlobStore

SECRET_ENDPOINT = "http://endpoint-name.invalid:19961"
PLACE = S3Place(endpoint=SECRET_ENDPOINT, region="r", bucket="bucket-name", prefix="pre/fix",
                keys=lambda: ("key-id-value", "key-secret-value"))
SECRETS = ("endpoint-name", "bucket-name", "pre/fix", "key-id-value", "key-secret-value")
NAME, OTHER = ulid(), ulid()


def _page(uploads, truncated=False, after=None):
    items = "".join(f"<Upload><Key>{k}</Key><UploadId>{i}</UploadId></Upload>" for k, i in uploads)
    more = f"<NextKeyMarker>{after[0]}</NextKeyMarker><NextUploadIdMarker>{after[1]}" \
           "</NextUploadIdMarker>" if after else ""
    return ('<?xml version="1.0"?><ListMultipartUploadsResult '
            'xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
            f"<IsTruncated>{'true' if truncated else 'false'}</IsTruncated>{more}{items}"
            "</ListMultipartUploadsResult>").encode()


def _store(answers, seen=None, place=PLACE):
    """A memory store told it is on `place`, whose requests get `answers` in turn."""
    store = ObjectBlobStore(opendal.Operator("memory"), s3=place)

    def send(method, url, headers, until=None):
        if seen is not None:
            seen.append((method, url, until))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    store._calls.send = send
    return store


def test_only_own_names_under_the_staging_prefix_are_listed_every_page_followed():
    seen = []
    store = _store([(200, _page([(f"pre/fix/staging/{NAME}", "a"), ("pre/fix/staging/x", "b")],
                                truncated=True, after=(f"pre/fix/staging/{NAME}", "a"))),
                    (200, _page([(f"pre/fix/staging/{OTHER}", "c"), (f"elsewhere/{OTHER}", "d"),
                                 (f"pre/fix/staging/{OTHER}/deeper", "e")]))], seen)
    until = time.monotonic() + 60
    assert store._own_uploads(until=until) == sorted([(NAME, "a"), (OTHER, "c")])
    assert [given for _, _, given in seen] == [until, until]
    assert parse_qs(urlsplit(seen[0][1]).query, keep_blank_values=True)["prefix"] == [
        "pre/fix/staging/"]


def test_an_upload_is_ended_by_the_key_its_own_name_makes_and_by_the_time_given(monkeypatch):
    seen = []
    store = _store([(204, b"")], seen)
    monkeypatch.setattr("egzos.store._multipart.time.monotonic", lambda: 100.0)
    assert store._end_upload(NAME, "id/with&parts", until=105.0)
    method, url, until = seen[0]
    assert method == "DELETE" and urlsplit(url).path == f"/bucket-name/pre/fix/staging/{NAME}"
    assert parse_qs(urlsplit(url).query) == {"uploadId": ["id/with&parts"]} and until == 105.0
    with pytest.raises(ValueError):
        store._end_upload("pre/fix/other", "x")


@pytest.mark.parametrize("answers", [
    [(200, b"<Error><Code>AccessDenied</Code></Error>")],
    [(403, _page([]))],
    [TimeoutError("timed out")],
    [OSError(f"{SECRET_ENDPOINT}/bucket-name refused key-id-value")],
])
def test_a_listing_that_fails_gives_nothing_and_is_logged_once_naming_no_place(answers, caplog):
    store = _store(answers)
    with caplog.at_level(logging.WARNING):
        assert store._own_uploads() == []
    assert len(caplog.records) == 1
    text = caplog.text + "".join(str(r.args) for r in caplog.records)
    assert not any(secret in text for secret in SECRETS)


def test_an_upload_not_ended_is_logged_once_naming_nothing(caplog):
    store = _store([(403, b"<Error/>")])
    with caplog.at_level(logging.WARNING):
        assert store._end_upload(NAME, "a") is False
    assert len(caplog.records) == 1
    assert not any(secret in caplog.text for secret in SECRETS)


def test_a_store_on_no_s3_service_lists_and_ends_nothing():
    store = ObjectBlobStore(opendal.Operator("memory"))
    assert store._own_uploads() == [] and store._end_upload(NAME, "a") is False


def test_with_no_prefix_staging_is_at_the_buckets_root():
    seen = []
    store = _store([(200, _page([(f"staging/{NAME}", "a"), (f"x/staging/{OTHER}", "b")]))], seen,
                   S3Place(endpoint="endpoint-name.invalid", region="r", bucket="b", prefix="",
                           keys=PLACE.keys))
    assert store._own_uploads() == [(NAME, "a")]
    assert urlsplit(seen[0][1]).scheme == "https" and urlsplit(seen[0][1]).path == "/b/"
