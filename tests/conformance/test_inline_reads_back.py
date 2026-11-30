# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""context-item.md §3 and rest.md §6 item 1 (#407), held to the running container: a `text/*`
artifact under `blobs.inline_max_bytes` whose bytes are not valid UTF-8 is read back with the
bytes it was written with, and an `inline` served anywhere always hashes to `content.sha256`."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.container import OWNER, Container

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.mark.parametrize("data", [b"caf\xe9", "café".encode(), b""], ids=["cp1252", "utf8", "0"])
def test_a_small_text_file_reads_back_with_the_bytes_it_was_written_with(tmp_path, data):
    c = Container(tmp_path / "home")
    c.owner = c.init()
    (tmp_path / "t.txt").write_bytes(data)
    item = c.store.add(file=tmp_path / "t.txt", token=c.owner, **KW)
    door = TestClient(create_app(c))
    entry = door.get(f"/v1/items/{item.id}",
                     headers={"Authorization": f"Bearer {c.owner.secret}"}).json()
    content = entry["item"]["content"]
    assert content["mime"] == "text/plain" and content["size"] <= 64 * 1024
    if "inline" in content:
        got = content["inline"].encode("utf-8")
        assert hashlib.sha256(got).hexdigest() == content["sha256"]
    else:
        got = door.get(entry["grant_url"]).content
    assert got == data


@pytest.mark.parametrize("doc", ["context-item.md", "rest.md"])
def test_both_contracts_state_the_third_condition(doc):
    text = " ".join((Path(__file__).parents[2] / "spec" / "contracts" / doc).read_text().split())
    assert "the bytes are valid UTF-8, so that `inline` encoded as UTF-8 hashes" in text, doc
