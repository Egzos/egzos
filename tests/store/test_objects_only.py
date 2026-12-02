# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""What only the object store (`egzos.store.objects`) does, past the harness on purpose: how
`promote` moves bytes on each service, the address checked on `get`, `put`'s dedup without a
create-only write, and no part-written blob when a write fails. `test_blob_store.py` runs the
contract itself on it. An `fs` operator with rename turned off stands in for s3, which has none."""

from __future__ import annotations

import hashlib
import subprocess
import sys
from functools import reduce
from pathlib import Path

import opendal
import pytest
from opendal.layers import CapabilityOverrideLayer

from egzos._ids import ulid
from egzos.store.objects import ObjectBlobStore, fs_operator

DATA = b"some bytes"
SHA = hashlib.sha256(DATA).hexdigest()


def _without(op: opendal.Operator, capability: str) -> opendal.Operator:
    return op.layer(CapabilityOverrideLayer(f"{capability}=false"))


@pytest.fixture
def root(tmp_path: Path) -> Path:
    return tmp_path / "blobs"


@pytest.mark.parametrize(("make", "by"), [
    (lambda root: opendal.Operator("memory"), "read+write+delete"),
    (fs_operator, "copy+rename+delete"),
    (lambda root: _without(fs_operator(root), "rename"), "copy+delete"),
    (lambda root: _without(fs_operator(root), "copy"), "read+write+delete"),
])
def test_promote_moves_bytes_the_way_the_service_can(root, make, by):
    blobs = ObjectBlobStore(make(root))
    assert blobs.promotes_by == by
    blobs.put(DATA)
    blobs.stage(DATA)
    assert blobs.promote(SHA) is True  # decided by the staged bytes, promoted ones there or not
    assert blobs.promote(SHA) is False and blobs.discard(SHA) is False
    assert blobs.get(SHA) == DATA


@pytest.mark.parametrize(("make", "by"), [
    (lambda root: opendal.Operator("memory"), "read+write+delete"),
    (fs_operator, "copy+rename+delete"),
    (lambda root: _without(fs_operator(root), "rename"), "copy+delete"),
    (lambda root: _without(fs_operator(root), "copy"), "read+write+delete"),
])
def test_set_aside_copies_promoted_bytes_whole_the_way_the_service_can(root, make, by):
    """storage.md §4: the place's copy takes `promote`'s way; nothing promoted is `False`."""
    blobs = ObjectBlobStore(make(root))
    assert blobs.promotes_by == by
    assert blobs.set_aside(SHA) is False and blobs._deleted_names() == []
    blobs.put(DATA)
    assert blobs.set_aside(SHA) is True and blobs.op.read(f"deleted/{SHA}") == DATA
    assert blobs.get(SHA) == DATA and blobs._own_names() == []


class _GoneBeforeCopy:
    """An operator whose source is deleted the moment a copy of it starts."""

    def __init__(self, op: opendal.Operator) -> None:
        self.op = op

    def __getattr__(self, name: str):
        return getattr(self.op, name)

    def copy(self, src: str, dst: str) -> None:
        self.op.delete(src)
        self.op.copy(src, dst)


@pytest.mark.parametrize("by", ["copy+rename+delete", "copy+delete"])
def test_set_aside_of_bytes_gone_before_the_copy_is_false(root, by):
    blobs = ObjectBlobStore(fs_operator(root))
    blobs.put(DATA)
    blobs.promotes_by = by
    blobs.op = _GoneBeforeCopy(blobs.op)
    assert blobs.set_aside(SHA) is False and blobs._deleted_names() == []


@pytest.mark.parametrize("off", [None, "rename"])
def test_on_a_directory_promote_copies_whether_or_not_the_service_renames(root, off):
    """storage.md §3.6: never a rename, so a block that rolls back keeps the staged file."""
    op = fs_operator(root)
    blobs = ObjectBlobStore(op if off is None else _without(op, off))
    blobs.defer = lambda sha: None  # its delete waits for a COMMIT that never comes
    blobs.stage(DATA)
    staged = (root / "staging" / SHA).stat().st_ino
    assert blobs.promote(SHA) is True
    assert (root / "sha256" / SHA).stat().st_ino != staged
    assert (root / "staging" / SHA).stat().st_ino == staged


def test_a_promote_cut_short_after_its_copy_is_finished_by_a_retry(root):
    """§4: a crash between the copy and the delete leaves a staged copy; promote copies again."""
    op = _without(fs_operator(root), "rename")
    blobs = ObjectBlobStore(op)
    blobs.stage(DATA)
    op.copy(f"staging/{SHA}", f"sha256/{SHA}")  # copied, then the crash
    assert blobs.promote(SHA) is True and blobs.discard(SHA) is False
    assert blobs.get(SHA) == DATA


@pytest.mark.parametrize("make", [lambda root: opendal.Operator("memory"), fs_operator])
def test_get_answers_none_for_bytes_that_do_not_hash_to_their_address(root, make):
    op = make(root)
    op.write(f"sha256/{SHA}", b"substituted")
    assert ObjectBlobStore(op).get(SHA) is None


@pytest.mark.parametrize(("off", "create_only"), [(None, True),
                                                  ("write_with_if_not_exists", False)])
def test_put_dedups_with_or_without_a_create_only_write(root, off, create_only):
    """Supabase's S3 lists no If-None-Match, so its operator is to report no create-only write,
    and `put` then asks whether the key is there first."""
    op = fs_operator(root)
    blobs = ObjectBlobStore(op if off is None else _without(op, off))
    assert blobs.create_only is create_only
    op.write(f"sha256/{SHA}", b"already here")
    assert blobs.put(DATA) == SHA and op.read(f"sha256/{SHA}") == b"already here"
    other = blobs.put(b"other bytes")
    assert blobs.get(other) == b"other bytes"


#: A write of 2 MiB under a 1 MiB file-size limit, in a process of its own: the limit is the
#: process's, so set here it would hold for every test running beside this one. Exits 0 where the
#: write failed as too large, 3 where it failed otherwise, 4 where it went through.
_FAILS_PART_WAY = """
import resource, signal, sys
import opendal
from egzos.store.objects import ObjectBlobStore, fs_operator

assert signal.getsignal(signal.SIGXFSZ) is signal.SIG_IGN  # EFBIG, not a killed process
blobs = ObjectBlobStore(fs_operator(sys.argv[1]))
_, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
resource.setrlimit(resource.RLIMIT_FSIZE, (1 << 20, hard))
try:
    getattr(blobs, sys.argv[2])(b"z" * (2 << 20))
except opendal.exceptions.Unexpected as e:
    sys.exit(0 if "too large" in str(e) else 3)
sys.exit(4)
"""


@pytest.mark.parametrize("write", ["put", "stage"])
def test_a_write_that_fails_part_way_leaves_no_object(root, write):
    """Past a 1 MiB file-size limit a write of 2 MiB fails half-done, and nothing is left at its
    key; a plain `fs` operator, without `fs_operator`'s temporary names, leaves the first 1 MiB.
    The limit is set in a child process, so no other test runs under it (#340)."""
    resource = pytest.importorskip("resource")
    limit = resource.getrlimit(resource.RLIMIT_FSIZE)
    done = subprocess.run([sys.executable, "-c", _FAILS_PART_WAY, str(root), write], check=False)
    assert done.returncode == 0
    assert resource.getrlimit(resource.RLIMIT_FSIZE) == limit  # the child's limit was its own
    blobs, sha = ObjectBlobStore(fs_operator(root)), hashlib.sha256(b"z" * (2 << 20)).hexdigest()
    assert not blobs.op.exists(f"sha256/{sha}") and not blobs.op.exists(f"staging/{sha}")


def test_only_a_synchronous_operator_is_taken():
    with pytest.raises(TypeError):
        ObjectBlobStore(opendal.AsyncOperator("memory"))


def test_it_imports_without_opendal_and_names_the_extra_when_used(monkeypatch, root):
    code = "import sys; sys.modules['opendal'] = None; import egzos.store.objects"
    subprocess.run([sys.executable, "-c", code], check=True)
    monkeypatch.setitem(sys.modules, "opendal", None)
    with pytest.raises(ImportError, match=r"egzoscore\[objects\]"):
        fs_operator(root)


@pytest.mark.parametrize(("off", "by"), [((), "rename"), (("rename",), "copy+delete"),
                                         (("rename", "copy"), "read+write+delete")])
def test_settle_moves_a_transfers_copy_the_way_the_service_can(root, off, by):
    blobs, name = ObjectBlobStore(reduce(_without, off, fs_operator(root))), ulid()
    assert blobs.settles_by == by
    blobs.stage_as(name, DATA)
    blobs.settle(name, SHA)
    assert blobs._own_names() == [] and blobs.op.read(f"staging/{SHA}") == DATA


class _Reader:
    """An operator whose reads of one key fail the way named, the key there or not."""

    def __init__(self, op: opendal.Operator, error: Exception, there: bool) -> None:
        self._op, self._error, self._there = op, error, there

    def open(self, *_a: object, **_k: object) -> object:
        raise self._error

    read = open

    def exists(self, _key: str) -> bool:
        return self._there

    def stat(self, key: str) -> object:
        if not self._there:
            raise opendal.exceptions.NotFound("gone")
        return self._op.stat(key)

    def __getattr__(self, name: str) -> object:
        return getattr(self._op, name)


@pytest.mark.parametrize(("error", "there", "answer"), [
    (opendal.exceptions.NotFound("gone"), False, False),
    (OSError("no such key"), False, False),  # the reader's own word for a key that is gone
    (OSError("the read failed"), True, OSError),
    (RuntimeError("the operator failed"), True, RuntimeError),
], ids=["not found", "gone as a file is", "a read that fails", "an operator that fails"])
def test_intact_answers_a_key_that_is_gone_as_missing_and_raises_on_a_read_that_fails(
        root, error, there, answer):
    store = ObjectBlobStore(fs_operator(root))
    store.put(DATA)
    assert store._intact(SHA) is True
    store.op = _Reader(store.op, error, there)
    if answer is False:
        assert store._intact(SHA) is False
        if isinstance(error, opendal.exceptions.NotFound):
            assert store.get(SHA) is None  # as `get` answers the same reader
    else:
        with pytest.raises(answer):
            store._intact(SHA)


class _Unanswered:
    """An operator whose `stat` of every key fails the way named, as a service's answer to a HEAD
    of an empty object can (#473), and whose reads are counted."""

    def __init__(self, op: opendal.Operator, error: Exception) -> None:
        self._op, self._error, self.reads = op, error, []

    def stat(self, _key: str) -> object:
        raise self._error

    def exists(self, key: str) -> bool:
        return bool(self.stat(key))

    def read(self, *args: object, **kwargs: object) -> bytes:
        self.reads.append(kwargs)
        return self._op.read(*args, **kwargs)

    def __getattr__(self, name: str) -> object:
        return getattr(self._op, name)


@pytest.mark.parametrize("data", [b"", None], ids=["empty", "not there"])
def test_a_stat_without_a_length_is_answered_by_a_read_of_at_most_one_byte(root, data):
    store = ObjectBlobStore(fs_operator(root))
    if data is not None:
        store.put(data)
    store.op = _Unanswered(store.op, opendal.exceptions.Unexpected("no content length"))
    assert store.exists(hashlib.sha256(b"").hexdigest()) is (data is not None)
    assert store.op.reads == [{"offset": 0, "size": 1}]


def test_a_stat_without_a_length_of_a_key_with_bytes_raises_its_own_error(root):
    store, error = ObjectBlobStore(fs_operator(root)), opendal.exceptions.Unexpected("no length")
    store.put(DATA)
    store.op = _Unanswered(store.op, error)
    with pytest.raises(opendal.exceptions.Unexpected) as raised:
        store.exists(SHA)
    assert raised.value is error


def test_any_other_stat_error_is_raised_as_it_was_and_nothing_is_read(root):
    store, error = ObjectBlobStore(fs_operator(root)), opendal.exceptions.PermissionDenied("no")
    store.put(b"")
    store.op = _Unanswered(store.op, error)
    with pytest.raises(opendal.exceptions.PermissionDenied) as raised:
        store.exists(hashlib.sha256(b"").hexdigest())
    assert raised.value is error and store.op.reads == []


class _Answering(_Unanswered):
    """An `_Unanswered` operator whose one-byte read answers as named: bytes returned, or an
    error raised."""

    def __init__(self, op: opendal.Operator, error: Exception, answer: bytes | Exception) -> None:
        super().__init__(op, error)
        self._answer = answer

    def read(self, *args: object, **kwargs: object) -> bytes:
        self.reads.append(kwargs)
        if isinstance(self._answer, Exception):
            raise self._answer
        return self._answer


def test_a_stat_without_a_length_whose_read_answers_no_bytes_is_a_key_of_0_bytes(root):
    store = ObjectBlobStore(fs_operator(root))
    store.op = _Answering(store.op, opendal.exceptions.Unexpected("no length"), b"")
    assert store._length(f"sha256/{hashlib.sha256(b'').hexdigest()}") == 0
    assert store.op.reads == [{"offset": 0, "size": 1}]


def test_a_stat_without_a_length_whose_read_fails_otherwise_raises_the_stats_error(root):
    store, error = ObjectBlobStore(fs_operator(root)), opendal.exceptions.Unexpected("no length")
    store.put(b"")
    store.op = _Answering(store.op, error, opendal.exceptions.PermissionDenied("no"))
    with pytest.raises(opendal.exceptions.Unexpected) as raised:
        store.exists(hashlib.sha256(b"").hexdigest())
    assert raised.value is error and store.op.reads == [{"offset": 0, "size": 1}]
