# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""`BlobStore` (storage.md §4) on every blob store: content-addressed, staged apart, and staging
unaddressable until `promote`. `staged` is the harness's test-only probe (`conftest.py`): no
`BlobStore` reader may see staging, so the suite looks there from outside the Protocol."""

from __future__ import annotations

import hashlib

import pytest

from egzos._ids import ulid, ulid_ms

DATA, OTHER = b"some bytes", b"other bytes"
SHA, OTHER_SHA = (hashlib.sha256(b).hexdigest() for b in (DATA, OTHER))


def test_put_is_idempotent_and_addresses_by_sha256(blobs):
    assert blobs.put(DATA) == SHA
    assert blobs.put(DATA) == SHA
    assert blobs.get(SHA) == DATA and blobs.exists(SHA) is True


def test_staged_bytes_are_unaddressable_until_promoted(blobs, staged):
    assert blobs.stage(DATA) == SHA
    assert staged(blobs, SHA) == DATA
    assert blobs.get(SHA) is None and blobs.exists(SHA) is False
    assert blobs.promote(SHA) is True
    assert blobs.get(SHA) == DATA and blobs.exists(SHA) is True
    assert staged(blobs, SHA) is None


def test_stage_never_dedups_against_promoted_bytes(blobs, staged):
    """[0.3 · 41]: staging bytes that are already promoted writes them to staging like any other."""
    blobs.put(DATA)
    assert blobs.stage(DATA) == SHA
    assert staged(blobs, SHA) == DATA
    assert blobs.promote(SHA) is True and staged(blobs, SHA) is None  # [0.3 · 43]: it was staged


def test_promote_is_false_for_missing_and_for_already_promoted_bytes(blobs):
    """[0.3 · 43]: an approval that promoted nothing does not look like one that did."""
    assert blobs.promote(SHA) is False
    blobs.put(DATA)
    assert blobs.promote(SHA) is False
    assert blobs.get(SHA) == DATA
    blobs.stage(OTHER)
    assert blobs.promote(OTHER_SHA) is True
    assert blobs.promote(OTHER_SHA) is False


def test_discard_deletes_staged_bytes_only(blobs, staged):
    """[0.3 · 44]: `discard` never touches promoted bytes."""
    blobs.put(DATA)
    blobs.stage(DATA)
    assert blobs.discard(SHA) is True
    assert staged(blobs, SHA) is None and blobs.get(SHA) == DATA
    assert blobs.discard(SHA) is False
    assert blobs.discard(OTHER_SHA) is False


@pytest.mark.parametrize("name", ["", SHA[:-1], SHA + "0", SHA.upper(), "g" * 64, SHA + "\n",
                                  "sha256/" + SHA, "../staging/" + SHA, "../sha256/" + SHA])
def test_a_name_that_is_not_a_digest_is_refused(blobs, staged, name):
    """`get` and `exists` answer it as absent (§5); the internal writers refuse it outright."""
    blobs.put(DATA)
    blobs.stage(DATA)
    assert blobs.get(name) is None and blobs.exists(name) is False
    for write in (blobs.promote, blobs.discard, blobs.set_aside, blobs.purge):
        with pytest.raises(ValueError):
            write(name)
    assert blobs.get(SHA) == DATA and staged(blobs, SHA) == DATA


def test_promote_copies_and_its_staged_delete_waits_like_discards(blobs, staged):
    """storage.md §3.6: the staged delete is handed to `defer`, which the container gives its
    backend's after-commit work. Until it runs the staged copy stays, so a block that rolled back
    promotes again and says so; an answer of False queues nothing."""
    queued: list[str] = []
    blobs.defer = queued.append
    blobs.stage(DATA)
    assert blobs.promote(SHA) is True and queued == [SHA]
    assert blobs.get(SHA) == DATA and staged(blobs, SHA) == DATA
    assert blobs.promote(SHA) is True
    assert blobs.discard(SHA) is True and staged(blobs, SHA) == DATA
    assert queued == [SHA, SHA, SHA]
    assert blobs.promote(OTHER_SHA) is False and blobs.discard(OTHER_SHA) is False
    assert queued == [SHA, SHA, SHA]


def test_the_store_lists_its_staged_addresses_for_the_sweep_alone(blobs):
    """§4: the open-time sweep's listing is the store's own, beside the Protocol, never in it."""
    assert blobs._staged_names() == []
    blobs.put(b"promoted")
    blobs.stage(DATA)
    blobs.stage(OTHER)
    assert blobs._staged_names() == sorted([SHA, OTHER_SHA])


def test_a_transfers_own_name_is_never_an_address_and_settles_to_one_whole(blobs, staged):
    """rest.md §4.4 item 2a: bytes staged before the lock sit under a name no address takes, and
    reach their address whole in the step that records them, or are dropped where it holds them."""
    name, other = ulid(), ulid()
    for bad in (SHA, name.lower(), "../" + name, name + "0", name[:25], "8" + name[1:]):
        with pytest.raises(ValueError):
            blobs.stage_as(bad, DATA)
    with pytest.raises(ValueError):
        blobs.settle(SHA, SHA)
    with pytest.raises(FileNotFoundError):  # nothing under that name: the step records nothing
        blobs.settle(name, SHA)
    blobs.stage_as(name, bytearray(DATA))
    assert staged(blobs, SHA) is None and blobs._staged_names() == [] and blobs.get(SHA) is None
    root = getattr(blobs, "root", None)  # a directory: the address gets that very file, renamed
    inode = root and (root / "staging" / name).stat().st_ino
    blobs.settle(name, SHA)
    assert root is None or (root / "staging" / SHA).stat().st_ino == inode
    blobs.stage_as(other, DATA)
    blobs.settle(other, SHA)  # bytes already staged there: this copy is dropped
    assert staged(blobs, SHA) == DATA and blobs._own_names() == [] and blobs.get(SHA) is None
    with pytest.raises(ValueError):  # a transfer's delete never reaches an address
        blobs._drop(SHA)
    assert staged(blobs, SHA) == DATA


def test_a_transfers_own_name_gives_back_the_millisecond_it_was_made_in(blobs):
    for ms in (0, 1, 1_764_000_000_123, 2**48 - 1):  # the last a first character of 7
        blobs.stage_as(name := ulid(ms), DATA)  # a ULID of any time is a transfer's own name
        assert ulid_ms(name) == ms
    assert len(blobs._own_names()) == 4


def test_a_transfers_copy_replaces_bytes_of_another_size_staged_at_its_address(
        blobs, staged, plant):
    for planted in (DATA[:-1], DATA + b"!"):  # cut short, or grown: no copy of these bytes
        plant(blobs, f"staging/{SHA}", planted)
        name = ulid()
        blobs.stage_as(name, DATA)
        blobs.settle(name, SHA)
        assert staged(blobs, SHA) == DATA and blobs._own_names() == []

