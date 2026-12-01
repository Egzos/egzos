# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The two S3 calls the open-time sweep makes past OpenDAL (storage.md §4), with no network: the
signature against AWS's published Signature Version 4 examples, the listing read from canned
answers and its pages followed, an answer that is not a listing, or none, raising `Unanswered`
that names no endpoint, bucket or key, and one time to end by shared by a listing and its ends."""

from __future__ import annotations

import contextlib
import datetime
import types
import urllib.error
from urllib.parse import parse_qs, urlsplit

import pytest

from egzos._ids import ulid
from egzos.store import _multipart
from egzos.store._multipart import Calls, S3Place, Unanswered, sign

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


def _calls(answers, seen=None, place=PLACE):
    """Calls on `place` whose requests get `answers` in turn; `seen` gets (method, url, until)."""

    def send(method, url, headers, until=None):
        if seen is not None:
            seen.append((method, url, until))
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    return Calls(place, send=send)


def test_the_listing_follows_its_pages_path_style_under_the_prefix():
    seen = []
    calls = _calls([(200, _page([(f"pre/fix/staging/{NAME}", "a"), ("pre/fix/staging/x", "b")],
                                truncated=True, after=(f"pre/fix/staging/{NAME}", "a"))),
                    (200, _page([(f"pre/fix/staging/{OTHER}", "c")]))], seen)
    assert calls.uploads("pre/fix/staging/") == [
        (f"pre/fix/staging/{NAME}", "a"), ("pre/fix/staging/x", "b"),
        (f"pre/fix/staging/{OTHER}", "c")]
    first, second = (parse_qs(urlsplit(url).query, keep_blank_values=True) for _, url, _ in seen)
    assert first == {"prefix": ["pre/fix/staging/"], "uploads": [""], "max-uploads": ["200"]}
    assert second["key-marker"] == [f"pre/fix/staging/{NAME}"]
    assert second["upload-id-marker"] == ["a"]
    assert all(m == "GET" and urlsplit(url).path == "/bucket-name/" for m, url, _ in seen)
    assert all(urlsplit(url).netloc == "endpoint-name.invalid:19961" for _, url, _ in seen)


def test_an_upload_is_ended_by_its_key_and_id():
    seen = []
    _calls([(204, b"")], seen).end(f"pre/fix/staging/{NAME}", "id/with&parts")
    method, url, _ = seen[0]
    assert method == "DELETE" and urlsplit(url).path == f"/bucket-name/pre/fix/staging/{NAME}"
    assert parse_qs(urlsplit(url).query) == {"uploadId": ["id/with&parts"]}


SECRETS = ("endpoint-name", "bucket-name", "pre/fix", "key-id-value", "key-secret-value")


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
def test_any_answer_that_is_not_a_whole_listing_is_unanswered_naming_no_place(answers):
    with pytest.raises(Unanswered) as raised:
        _calls(answers).uploads("pre/fix/staging/")
    assert raised.value.__cause__ is None and raised.value.__context__ is None
    assert not any(secret in str(raised.value) for secret in SECRETS)


def test_a_failed_call_raises_nothing_that_names_the_place():
    calls = Calls(PLACE, send=lambda *a: (_ for _ in ()).throw(OSError(SECRET_ENDPOINT)))
    with pytest.raises(Unanswered) as raised:
        calls.end(f"pre/fix/staging/{NAME}", "a")
    assert "endpoint-name" not in str(raised.value) and raised.value.__cause__ is None
    assert raised.value.__context__ is None and "bucket-name" not in repr(PLACE)


def test_an_end_the_service_refuses_is_unanswered():
    with pytest.raises(Unanswered):
        _calls([(403, b"<Error/>")]).end(f"pre/fix/staging/{NAME}", "a")


def test_with_no_prefix_and_no_scheme_the_listing_goes_to_the_buckets_root_over_https():
    seen = []
    place = S3Place(endpoint="endpoint-name.invalid", region="r", bucket="b", prefix="",
                    keys=PLACE.keys)
    _calls([(200, _page([("staging/x", "a")]))], seen, place).uploads("staging/")
    assert urlsplit(seen[0][1]).scheme == "https" and urlsplit(seen[0][1]).path == "/b/"


def _answering(monkeypatch, read1, asked=None):
    """The opener answers 200 with a body that `read1` gives a piece at a time."""

    def open_(request, timeout):
        if asked is not None:
            asked["timeout"] = timeout
        return contextlib.nullcontext(types.SimpleNamespace(status=200, read1=read1))

    monkeypatch.setattr(_multipart._OPENER, "open", open_)


def test_a_request_has_a_short_timeout_follows_no_redirect_and_reads_a_bounded_answer(
        monkeypatch):
    asked = {"reads": []}

    def read1(most):
        asked["reads"].append(most)
        return b"x" * most  # an answer that never ends

    _answering(monkeypatch, read1, asked)
    status, body = _multipart._send("GET", "http://h.invalid/", {})
    assert status == 200 and len(body) == _multipart.MOST == 1 << 19
    assert asked["timeout"] == 10 and max(asked["reads"]) == _multipart.PIECE
    assert _multipart._NoRedirect().redirect_request() is None


@pytest.mark.parametrize("step, until, reads", [(7, 120.0, 3), (0.5, 103.0, 7)])
def test_a_request_reads_nothing_past_its_time_however_its_answer_comes(monkeypatch, step, until,
                                                                         reads):
    now, seen = [100.0], []

    def read1(most):
        seen.append(most)
        now[0] += step  # each piece takes this long to come, well inside the socket's own wait
        return b"x"

    monkeypatch.setattr(_multipart.time, "monotonic", lambda: now[0])
    _answering(monkeypatch, read1)
    with pytest.raises(TimeoutError):
        _multipart._send("GET", "http://h.invalid/", {}, until=until)
    assert now[0] <= until + step and len(seen) == reads


DECLARES = [
    b'<?xml version="1.0"?><!DOCTYPE l [<!ENTITY a "aaaa">]><ListMultipartUploadsResult>'
    b"<IsTruncated>false</IsTruncated><Upload><Key>&a;</Key><UploadId>i</UploadId></Upload>"
    b"</ListMultipartUploadsResult>",
    ('<?xml version="1.0" encoding="UTF-16"?><!DOCTYPE l [<!ENTITY a "aaaa">]>'
     "<ListMultipartUploadsResult><IsTruncated>false</IsTruncated></ListMultipartUploadsResult>"
     ).encode("utf-16"),
    b"<ListMultipartUploadsResult><!-- a comment --><IsTruncated>false</IsTruncated>"
    b"</ListMultipartUploadsResult>",
    b"<ListMultipartUploadsResult><IsTruncated><![CDATA[false]]></IsTruncated>"
    b"</ListMultipartUploadsResult>",
    b"<ListMultipartUploadsResult><IsTruncated>false</IsTruncated>\xff</ListMultipartUploadsResult>",
]


@pytest.mark.parametrize("body", DECLARES)
def test_an_answer_that_declares_anything_or_is_not_utf8_is_no_listing(body):
    with pytest.raises(Unanswered):
        Calls(PLACE, send=lambda *a: (200, body)).uploads("pre/fix/staging/")


def test_a_listing_is_read_with_the_declaration_a_service_sends():
    body = (b'<?xml version="1.0" encoding="UTF-8"?>' + _page([("pre/fix/staging/a", "i")])[
        len(b'<?xml version="1.0"?>'):])
    assert Calls(PLACE, send=lambda *a: (200, body)).uploads("pre/fix/staging/") == [
        ("pre/fix/staging/a", "i")]


def test_a_listing_gives_back_only_keys_that_start_with_what_it_asked():
    body = _page([("pre/fix/staging/a", "i"), ("pre/fix/other/b", "j"), ("elsewhere/c", "k"),
                  ("pre/fix/stagingx", "l"), ("pre/fix/staging/", "m"),
                  ("pre/fix/staging/../../other/x", "n"), ("pre/fix/staging//x", "o")])
    assert Calls(PLACE, send=lambda *a: (200, body)).uploads("pre/fix/staging/") == [
        ("pre/fix/staging/a", "i")]


@pytest.mark.parametrize("key", ["", "x", "staging/", "pre/fi/x", "pre/fix", "pre/fixture/x",
                                 "/pre/fix/x", "other/pre/fix/x", "pre/fix/../other/x",
                                 "pre/fix/a/../../../x", "pre/fix/./x", "pre/fix//x"])
def test_neither_request_is_sent_for_a_key_outside_the_places_prefix(key):
    seen = []
    for ask in (lambda calls: calls.uploads(key), lambda calls: calls.end(key, "a")):
        with pytest.raises(Unanswered) as e:
            ask(_calls([(200, _page([]))], seen))
        assert seen == [] and "pre" not in str(e.value) and e.value.__cause__ is None


def test_a_listing_keeps_what_it_is_told_to_a_page_at_a_time_and_stops_at_its_bound():
    pages = [(200, _page([(f"pre/fix/k{n}{i}", "i") for i in range(3)], truncated=True,
                         after=(f"pre/fix/k{n}", "i"))) for n in range(5)]
    calls = Calls(PLACE, send=lambda *a: pages.pop(0))
    assert calls.uploads("pre/fix/k", keep=lambda key: not key.endswith("0"), kept=4) == [
        ("pre/fix/k01", "i"), ("pre/fix/k02", "i"), ("pre/fix/k11", "i"), ("pre/fix/k12", "i")]
    assert len(pages) == 3  # the two pages that filled the bound were read, and no more


def test_a_page_of_more_uploads_than_a_service_sends_is_no_listing():
    body = _page([(f"pre/fix/k{i}", "i") for i in range(_multipart.PAGE_MOST + 1)])
    with pytest.raises(Unanswered):
        Calls(PLACE, send=lambda *a: (200, body)).uploads("pre/fix/k")


def test_the_whole_listing_takes_no_longer_than_its_time(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(_multipart.time, "monotonic", lambda: now[0])

    def send(method, url, headers, until):
        now[0] += 15  # each page takes fifteen seconds
        return 200, _page([("k", "i")], truncated=True, after=(f"k{now[0]}", "i"))

    with pytest.raises(Unanswered):
        Calls(PLACE, send=send).uploads("pre/fix/k", until=120.0)
    assert now[0] == 130.0  # two pages were asked, the third never was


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


def test_with_no_time_given_a_listing_has_its_own(monkeypatch):
    monkeypatch.setattr(_multipart.time, "monotonic", lambda: 100.0)
    seen = []
    _calls([(200, _page([]))], seen).uploads("pre/fix/k")
    assert seen[0][2] == 100.0 + _multipart.LISTING_SECONDS


def test_an_end_is_bounded_by_the_time_its_caller_gives_and_by_its_own(monkeypatch):
    monkeypatch.setattr(_multipart.time, "monotonic", lambda: 100.0)
    seen = []
    calls = _calls([(204, b""), (204, b"")], seen)
    calls.end("pre/fix/k", "a", until=103.0)
    calls.end("pre/fix/k", "b", until=500.0)
    assert [until for _, _, until in seen] == [103.0, 100.0 + _multipart.TIMEOUT]


def test_a_listing_and_its_ends_share_one_time_and_nothing_starts_past_it(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(_multipart.time, "monotonic", lambda: now[0])
    seen = []

    def send(method, url, headers, until):
        seen.append(method)
        now[0] += 15  # each request takes fifteen seconds
        return (200, _page([("pre/fix/k", "i")])) if method == "GET" else (204, b"")

    calls, until = Calls(PLACE, send=send), 120.0
    assert calls.uploads("pre/fix/k", until=until) == [("pre/fix/k", "i")]
    calls.end("pre/fix/k", "i", until=until)  # started at 115, within the time
    with pytest.raises(Unanswered):
        calls.end("pre/fix/k", "i", until=until)  # 130: past it, so never asked
    assert seen == ["GET", "DELETE"]
