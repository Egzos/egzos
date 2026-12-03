# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""context-item.md §3 (#407): a small `text/*` file's bytes ride as `inline` only when they are
valid UTF-8, so `inline` encoded as UTF-8 always hashes to `content.sha256`; otherwise `inline`
is absent and nothing else about the item changes. Both places a write sets it: a file by path,
and an upload promoted with its item."""

from __future__ import annotations

import hashlib

import pytest

from egzos._ids import ulid
from egzos.ledger import Ledger
from egzos.model import Node, Token
from egzos.serving import exact_inline
from egzos.store.items import Store
from egzos.store.nodes import NodeService

OWNER = "user:alice"
KW = {"actor": OWNER, "principal": "interactive"}
ALICE = Token(id=ulid(), principal="interactive", owner=OWNER, client="box",
              capabilities=["remember"], scopes=["*"])
PLACE = Node(id=ulid(), type="project", name="p", parent=None)
#: Not UTF-8: Windows-1252 text, UTF-16 with its byte-order mark, a cut four-byte sequence (whose
#: replacement, one U+FFFD, is three bytes long too: only the digest tells it apart).
LOSSY = {"cp1252": b"caf\xe9", "utf16-bom": "café".encode("utf-16"), "cut": b"\xf0\x9f\x98"}
GOOD = "café ✓\n".encode()


@pytest.fixture
def store(make_backend, blobs):
    backend = make_backend()
    ledger = Ledger(backend)
    backend.put_node(PLACE)
    store = Store(backend, ledger, NodeService(backend, ledger), blobs)
    # this fixture stands in for the trust engine: every caller covers every place
    store.covers = lambda token, node: True
    return store


def _by_path(store, tmp_path, data):
    (tmp_path / "t.txt").write_bytes(data)
    return store.add(file=tmp_path / "t.txt", scope=PLACE, token=ALICE, **KW)


def _by_upload(store, tmp_path, data):
    sha = store.blobs.stage(data)
    upload = {"sha256": sha, "mime": "text/plain", "size": len(data), "name": "t.txt"}
    return store.add(upload=upload, promote=True, scope=PLACE, token=ALICE, **KW)


@pytest.mark.parametrize("write", [_by_path, _by_upload], ids=["file", "upload"])
@pytest.mark.parametrize("data", LOSSY.values(), ids=LOSSY.keys())
def test_bytes_that_are_not_utf8_are_written_with_no_inline(store, tmp_path, write, data):
    item = write(store, tmp_path, data)
    stored = store.backend.get(item.id).content
    assert "inline" not in stored and "inline" not in item.content
    assert stored["sha256"] == hashlib.sha256(data).hexdigest() and stored["size"] == len(data)
    assert stored["mime"] == "text/plain" and store.blobs.get(stored["sha256"]) == data


@pytest.mark.parametrize("write", [_by_path, _by_upload], ids=["file", "upload"])
def test_valid_utf8_keeps_its_inline_and_it_is_the_blob(store, tmp_path, write):
    stored = store.backend.get(write(store, tmp_path, GOOD).id).content
    assert stored["inline"] == GOOD.decode()
    assert hashlib.sha256(stored["inline"].encode()).hexdigest() == stored["sha256"]
    assert exact_inline(stored) == GOOD.decode()


def test_exact_is_decided_from_the_bytes_never_the_stored_text():
    sha = hashlib.sha256(b"\xf0\x9f\x98").hexdigest()
    assert exact_inline({"inline": "�", "sha256": sha, "size": 3}) is None  # same length
    assert exact_inline({"inline": "caf�", "sha256": sha, "size": 3}) is None
    assert exact_inline({"inline": "\ud800", "sha256": sha, "size": 3}) is None  # no bytes at all
    assert exact_inline({"inline": 5, "sha256": sha}) is None
    empty = hashlib.sha256(b"").hexdigest()
    assert exact_inline({"inline": "", "sha256": empty, "size": 0}) == ""  # an empty file's text
