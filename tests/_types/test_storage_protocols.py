# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
The F3 partition, pinned.

`spec/contracts/storage.md` splits the walking skeleton's one wide `Backend` Protocol into
`ItemStore` (pluggable, delegable) and `ContainerState` (never delegated), leaving `BlobStore` as
the third seam. The split's whole value is *where the line falls* — a method that drifts across it
silently un-decides F3. These tests fail if it moves.

The method names below are transcribed from `chief/walking-skeleton`
(`src/egzos/backends/base.py`, `src/egzos/store/blobs.py`), which is the source the contract was
frozen from. They are deliberately written out rather than derived from the Protocols they check:
a test that asks the code what it contains cannot notice the code changing.
"""

from __future__ import annotations

import inspect
import typing
from contextlib import AbstractContextManager

import egzos._types as t

# The skeleton's `Backend` union, verbatim — the 18 methods F3 partitions.
SKELETON_BACKEND = frozenset(
    {
        "put_node", "get_node", "list_nodes", "find_root",
        "put", "get", "query", "tombstone",
        "audit_append", "audit_last", "audit_iter", "audit_tail",
        "put_token", "get_token", "list_tokens",
        "put_proposal", "get_proposal", "list_proposals",
    }
)

ITEM_STORE = frozenset({"put", "get", "query", "tombstone"})
#: storage.md §4: the lookup of every item naming an address enters `ItemStore` with its code.
ITEM_STORE_PLACE = frozenset({"items_naming", "items_naming_any"})
#: storage.md §2, §3: the writes of several records at once, each its single write's, one by one.
ITEM_STORE_SEVERAL = frozenset({"put_items"})
CONTAINER_STATE_SEVERAL = frozenset({"put_nodes", "audit_append_all"})
#: storage.md §3: the read of the newest entry that has given values, one answer a description.
CONTAINER_STATE_NEWEST = frozenset({"audit_newest_each"})
#: storage.md §3: the read of one entry by its `seq` (#337).
CONTAINER_STATE_AT = frozenset({"audit_at"})

CONTAINER_STATE = frozenset(
    {
        "put_node", "get_node", "list_nodes", "find_root",
        "put_token", "get_token", "list_tokens",
        "put_proposal", "get_proposal", "list_proposals",
        "audit_append", "audit_last", "audit_iter", "audit_tail",
    }
)

BLOB_STORE = frozenset({"put", "stage", "stage_as", "settle", "promote", "get", "pieces",
                        "exists", "discard", "set_aside", "purge"})


def _methods(protocol: type) -> frozenset[str]:
    """The methods a Protocol declares in its own body."""
    return frozenset(
        name for name, value in vars(protocol).items()
        if not name.startswith("_") and callable(value)
    )


def test_item_store_method_set():
    assert _methods(t.ItemStore) == ITEM_STORE | ITEM_STORE_PLACE | ITEM_STORE_SEVERAL


def test_container_state_method_set():
    assert _methods(t.ContainerState) == (
        CONTAINER_STATE | CONTAINER_STATE_SEVERAL | CONTAINER_STATE_NEWEST | CONTAINER_STATE_AT)


def test_blob_store_method_set():
    assert _methods(t.BlobStore) == BLOB_STORE


def test_split_is_a_partition_of_the_skeleton_union():
    """F3 introduces no method, removes none and renames none."""
    assert ITEM_STORE | CONTAINER_STATE == SKELETON_BACKEND
    assert not (ITEM_STORE & CONTAINER_STATE)
    assert not (ITEM_STORE_PLACE & SKELETON_BACKEND)
    assert not ((ITEM_STORE_SEVERAL | CONTAINER_STATE_SEVERAL) & SKELETON_BACKEND)
    assert not ((CONTAINER_STATE_NEWEST | CONTAINER_STATE_AT) & SKELETON_BACKEND)


def test_the_audit_chain_is_never_in_the_pluggable_contract():
    """The one clause F3 exists for: the ledger's integrity must not ride a delegated backend.

    Amends v0.4 §11, which had `audit_append` in the single pluggable backend contract.
    """
    audit = {"audit_append", "audit_last", "audit_at", "audit_iter", "audit_tail",
             "audit_newest_each"}
    assert audit <= _methods(t.ContainerState)
    assert not (audit & _methods(t.ItemStore))


def test_blob_store_exposes_no_read_path_into_staging():
    """A staged blob is unaddressable until `promote` (storage.md §4).

    `get` and `exists` address `sha256/<hash>` only; the guard here is that no *additional* reader
    appears alongside them, since a `get_staged`/`list_staging` would make staging resolvable.
    """
    writers = {"put", "stage", "stage_as", "settle", "promote", "discard", "set_aside", "purge"}
    readers = {name for name in _methods(t.BlobStore) if name not in writers}
    assert readers == {"get", "pieces", "exists"}  # `pieces` reads what `get` reads, no more


def test_the_place_for_deleted_bytes_has_a_copy_in_and_a_delete_and_no_reader():
    """storage.md §4: `deleted/<hash>` is a location, as staging is; the move's copy and the pass's
    delete report to their internal caller, and nothing in the Protocol reads or lists it."""
    hints = typing.get_type_hints
    assert hints(t.BlobStore.set_aside)["return"] is bool
    assert hints(t.BlobStore.purge)["return"] is bool
    assert not {name for name in _methods(t.BlobStore) if "deleted" in name or "list" in name}


def test_promote_reports_to_its_internal_caller():
    """[0.3 · 43]: an approval that promoted nothing must not look like one that did."""
    assert typing.get_type_hints(t.BlobStore.promote)["return"] is bool


def test_storage_contracts_names_resolve_and_are_exported():
    assert t.STORAGE_CONTRACTS == ("ItemStore", "ContainerState", "BlobStore")
    for name in t.STORAGE_CONTRACTS:
        assert name in t.__all__
        assert getattr(t, name) is not None


# --- storage.md §3.6 · one writer per container (v0.7 §AF) -------------------------------------
TRANSACTIONAL = frozenset({"atomic", "close"})


def test_transactional_declares_atomic_beside_container_state_never_in_it():
    assert _methods(t.Transactional) == TRANSACTIONAL
    assert not (TRANSACTIONAL & (_methods(t.ContainerState) | _methods(t.ItemStore)))


def test_close_takes_nothing_and_is_the_one_the_skeleton_backend_runs():
    """§3.6 (#337): a caller closes a backend through the Protocol, never through its connection."""
    from egzos.backends.base import Backend

    assert list(inspect.signature(t.Transactional.close).parameters) == ["self"]
    assert typing.get_type_hints(t.Transactional.close)["return"] is type(None)
    assert inspect.signature(t.Transactional.close) == inspect.signature(Backend.close)


def test_atomic_takes_nothing_and_returns_a_context_manager():
    assert list(inspect.signature(t.Transactional.atomic).parameters) == ["self"]
    hints = typing.get_type_hints(t.Transactional.atomic)
    assert hints["return"] == AbstractContextManager[None]


def test_atomic_is_the_one_the_skeleton_backend_runs():
    """§3.6 types what the skeleton's `Backend` already runs; it adds no method and renames none."""
    from egzos.backends.base import Backend

    assert inspect.signature(t.Transactional.atomic) == inspect.signature(Backend.atomic)


def test_chain_conflict_is_the_shared_type_wherever_it_is_imported_from():
    """Declared in `_types.py`; `backends.base` still exports it, and the class the sqlite backend
    raises is the one the ledger's retry catches."""
    from egzos import ledger
    from egzos.backends import base, sqlite

    assert issubclass(t.ChainConflict, Exception)
    assert base.ChainConflict is t.ChainConflict
    assert sqlite.ChainConflict is t.ChainConflict
    assert ledger.ChainConflict is t.ChainConflict


def test_storage_busy_is_declared_beside_chain_conflict():
    """§3.6: what a writer raises once it has waited its bound, on every backend (#331)."""
    assert issubclass(t.StorageBusy, Exception)
    assert t.StorageBusy is not t.ChainConflict
    assert not issubclass(t.StorageBusy, t.ChainConflict)


# --- storage.md §3.8 · the place for deleted bytes (v0.7 §AN) ----------------------------------
def test_deleted_state_declares_its_check_beside_container_state_and_out_of_the_door_contracts():
    assert _methods(t.DeletedState) == {"deleted_ready", "get_deleted", "put_deleted",
                                        "put_deleted_all",
                                        "deleted_due", "deleted_unsettled", "copy_entry",
                                        "copy_entries", "removed_files", "tombstone_entries"}
    assert "DeletedState" not in t.DOOR_STATE_CONTRACTS + t.STORAGE_CONTRACTS
    signature = "(self, role: 'str | None' = None) -> 'bool'"
    assert str(inspect.signature(t.DeletedState.deleted_ready)) == signature


def test_the_indexed_lookups_answer_items_and_one_upload_and_raise_their_own_type():
    hints = typing.get_type_hints
    assert hints(t.ItemStore.items_naming)["return"] == list[t.ContextItem]
    assert hints(t.UploadState.upload_of)["return"] == t.UploadRecord | None
    assert issubclass(t.NotIndexed, Exception) and not issubclass(t.NotIndexed, t.StorageBusy)
