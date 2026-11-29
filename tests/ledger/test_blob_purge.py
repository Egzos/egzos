# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""events.md §2 (v0.7 §AN): `blob.purge` names the remover of the `blob.delete` it finishes, never
`principal: none`, and never a request's `for` or `terminal`, since the pass is no one's act."""

from __future__ import annotations

import hashlib
from types import SimpleNamespace

import pytest

from egzos.container import Container
from egzos.ledger import attributed
from egzos.store.deleted import move, purge_after, run, settle

DATA = b"an agent's kept file\n"
SHA = hashlib.sha256(DATA).hexdigest()


def test_blob_purge_is_never_unattributed(tmp_path):
    c = Container(tmp_path / "home")
    with pytest.raises(ValueError, match="cannot be unattributed"):
        c.ledger.append("blob.purge", actor="deleted", principal="none", subject=SHA, delete=1)


def test_a_pass_run_inside_a_requests_block_stamps_no_for_and_no_terminal_on_blob_purge(tmp_path):
    c, item = Container(tmp_path / "home"), SimpleNamespace(id="i-kept", scope="n-a")
    c.blobs.put(DATA)
    with c.backend.atomic():
        entry = c.ledger.append("item.tombstone", actor="user:alice", principal="interactive",
                                subject=item.id, scope=item.scope)
        move(c.backend, c.blobs, c.ledger, item=item, sha=SHA, tombstone=entry)
    settle(c.backend, c.blobs, SHA)
    with attributed(SimpleNamespace(acting_for="user:bob", terminal="t1")):
        run(c.backend, c.blobs, c.ledger, now=lambda: purge_after(entry["ts"]))
    [purge] = [e for e in c.backend.audit_iter() if e["event"] == "blob.purge"]
    assert (purge["actor"], purge["principal"], purge["details"]) == (
        "user:alice", "interactive", {"delete": entry["seq"] + 1})
