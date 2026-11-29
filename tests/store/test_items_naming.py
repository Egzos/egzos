# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The indexed lookups of the place for deleted bytes (storage.md §2, §3.4, §3.8, §4) on every
backend, each found whatever else its document holds."""

from __future__ import annotations

import inspect

import pytest

from egzos._types import DeletedState, ItemStore
from egzos.model import ContextItem

SHA = "a" * 64


def _item(item_id, sha=SHA, **content):
    return ContextItem(id=item_id, kind="artifact", scope="n", content={"sha256": sha, **content})


def _upload(uid, item):
    return {"id": uid, "principal": "t1", "actor": "self", "scope": "n", "name": "a.txt",
            "mime": "text/plain", "size": 3, "sha256": SHA,
            "opened_at": "2026-10-23T00:00:00Z", "expires_at": "2026-10-23T01:00:00Z",
            "staged": True, "item": item, "promoted": False, "discarded": False}


def test_each_backend_answers_the_lookups_and_the_check_as_the_protocols_declare(backend_class):
    for protocol, name in [(ItemStore, "items_naming"), (ItemStore, "items_naming_any"),
                           (DeletedState, "deleted_ready")]:
        assert (inspect.signature(getattr(backend_class, name))
                == inspect.signature(getattr(protocol, name))), name


def test_every_item_naming_an_address_is_found_tombstoned_ones_included_and_no_other(backend):
    backend.put(_item("i2"))
    backend.put(ContextItem(id="i1", kind="text", scope="m", content={"sha256": SHA}))
    backend.put(_item("i3"))
    backend.tombstone("i3")
    backend.put(_item("i4", "b" * 64))
    backend.put(ContextItem(id="i5", kind="artifact", scope="n", content={"text": SHA}))
    found = backend.items_naming(SHA)
    assert [i.id for i in found] == ["i1", "i2", "i3"]
    assert found[2].lifecycle["tombstoned"] is True
    assert backend.items_naming("c" * 64) == []


@pytest.mark.parametrize("odd", ["a\u0000b", float("nan"), "\ud800", "x" * 300],
                         ids=["nul", "nan", "surrogate", "long"])
def test_an_item_is_found_whatever_else_its_document_holds(backend, odd):
    backend.put(_item("i1", odd=odd))
    backend.put(_item("i2", "b" * 64, odd=odd))
    backend.put(_item("i3", "c" * 64))
    assert [i.id for i in backend.items_naming(SHA)] == ["i1"]
    assert [i.id for i in backend.items_naming_any([SHA, "b" * 64, "d" * 64])] == ["i1", "i2"]


@pytest.mark.parametrize("sha", ["\\u0000" + SHA, "x" * 300, "é" + SHA])
def test_an_address_spelled_as_no_digest_is_still_found_exactly(backend, sha):
    """An escaped U+0000 written out, a value longer than an index entry holds, a non-ASCII one."""
    backend.put(_item("i1", sha))
    backend.put(_item("i2", sha[:-1] + "b"))
    backend.put(_item("i3", "\\u0001" + SHA))
    assert [i.id for i in backend.items_naming(sha)] == ["i1"]


def test_upload_of_answers_the_one_record_an_item_was_written_from(backend):
    backend.put_upload(_upload("u1", "i1"))
    backend.put_upload({**_upload("u2", None), "discarded": True})
    backend.put_upload({**_upload("u3", "i3"), "discarded": True})
    for uid, item in [("u4", "x" * 300), ("u5", "x" * 299 + "z")]:  # its index reads these as ?
        backend.put_upload({**_upload(uid, item), "odd": float("nan")})
    assert backend.upload_of("x" * 300)["id"] == "u4"
    assert backend.upload_of("i1")["id"] == "u1"
    assert backend.upload_of("i3")["id"] == "u3"
    assert backend.upload_of("i2") is None


def test_a_lookup_value_holding_u0000_is_refused_before_any_read(backend):
    for lookup in (backend.items_naming, backend.upload_of):
        with pytest.raises(ValueError, match="U\\+0000"):
            lookup("a\u0000")


def test_the_check_and_the_lookups_inside_a_block_leave_its_writes_as_they_were(make_backend):
    backend = make_backend()
    with backend.atomic():
        assert backend.deleted_ready() is True
        backend.put(_item("i1"))
        assert [i.id for i in backend.items_naming(SHA)] == ["i1"]
        backend.put(_item("i2"))
    assert [i.id for i in make_backend().items_naming(SHA)] == ["i1", "i2"]
