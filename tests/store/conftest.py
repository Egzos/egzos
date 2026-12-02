# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The backend conformance harness, and the one place under `tests/store/` that names a substrate,
but for the modules `test_backend_agnostic.py` exempts. Each `make_backend()` is a new connection
to one per-test store, so two calls are two connections and a later call is a restart; it and
`blobs` run over `BACKENDS` and `BLOB_STORES`, so a new substrate is one entry. postgres is one
when `EGZOS_TEST_POSTGRES` names a database as a role that may create roles: each test gets a fresh
schema, applied as that owner, and a role of its own holding only the container's grants, as which
every backend connects. An object store is one when `EGZOS_TEST_S3` is set beside the six
`EGZOS_BLOBS_S3_*` variables (storage.md §3.7), built as the binding builds it, each test under a
prefix of its own, emptied after it. `opendal-unsized` stands for an object service whose answer
to a HEAD of an empty object carries no length (#473), where no object store is named. The six
are taken out of the environment when this module is imported, at collection and so before any
test runs, so that no test's container is named a store it did not ask for; a run that collects
nothing under `tests/store/` keeps them. The probes are
test-only and join no Protocol: `refuses` tries an update or a delete of an audit entry (events.md
§4 item 1), `staged` and `raw` read what no `BlobStore` reader may (storage.md §4), `plant` leaves
bytes at a key as a fault would, `killed` runs a write in a process killed before its rename, and
`fail_commit` makes a backend's next COMMIT fail as a disk or connection fault would (§3.6), and
`in_child` runs Python in a fresh process on the store `blobs` keeps, `fail_close` makes a
copy's close fail, and `fresh` opens one more home of the test's kinds."""

from __future__ import annotations

import contextlib
import functools
import inspect
import json
import os
import secrets
import signal
import sqlite3
import subprocess
import sys
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import pytest

from egzos.backends.sqlite import SqliteBackend
from egzos.binding import BLOBS_S3, object_store
from egzos.store.blobs import BlobStore
from egzos.store.objects import ObjectBlobStore, fs_operator

#: An owner DSN. Set, the postgres case runs, and a missing psycopg fails the run (v0.7 §AF).
POSTGRES = os.environ.get("EGZOS_TEST_POSTGRES")
#: The object store the six name, kept here for the `opendal-s3` case and nowhere else.
_NAMED = {name: os.environ.pop(name) for name in BLOBS_S3 if name in os.environ}
S3 = _NAMED if os.environ.get("EGZOS_TEST_S3") else {}
if os.environ.get("EGZOS_TEST_S3") and len(S3) < len(BLOBS_S3):
    raise RuntimeError("EGZOS_TEST_S3 is set, and the six EGZOS_BLOBS_S3_* variables are not")


@dataclass(frozen=True)
class BackendKind:
    cls: type
    open: Callable[[Any], Any]  # a new connection to the store kept at this per-test place
    refuses: Callable[[Any, str, int], bool]  # True if the store refuses that act on that entry
    brief: tuple[str, Any]  # the write lock's bound, and a twentieth of a second for it
    place: Callable[[Path], contextlib.AbstractContextManager[Any]] = contextlib.nullcontext


@dataclass(frozen=True)
class BlobStoreKind:
    open: Callable[[Any], Any]  # the store kept at this per-test place
    staged: Callable[[Any, str], bytes | None]  # the bytes staged at this address, if any
    raw: Callable[[Any, str], bytes | None]  # the bytes at this key under the blob root, if any
    plant: Callable[[Any, str, bytes], object]  # bytes left at this key, as a fault leaves them
    place: Callable[[Path], contextlib.AbstractContextManager[Any]] = contextlib.nullcontext
    #: The exit of a process that opened the store kept at this place and made this write of
    #: these bytes, killed between its temporary copy and the rename; None where no seam is there.
    killed: Callable[[Any, str, bytes], int | None] = lambda where, write, data: None
    #: Python binding `store` to the store kept at `sys.argv[1]` in a fresh process; None where
    #: no other process reaches it.
    reopen: str | None = None
    #: How far a fresh process may rise while `_receive` takes a copy of any size: a few pieces,
    #: and on an object store the parts its writer keeps in flight.
    receive_bound: int = 16 << 20


def _sqlite_refuses(backend: SqliteBackend, act: str, seq: int) -> bool:
    sql = {"update": "UPDATE audit SET doc='{}' WHERE seq=?",
           "delete": "DELETE FROM audit WHERE seq=?"}[act]
    try:
        backend.db.execute(sql, (seq,))
    except sqlite3.IntegrityError:  # the trigger's RAISE(ABORT)
        return True
    finally:
        backend.db.rollback()  # whatever happened, the connection is left as it was found
    return False


def _fs_staged(store: BlobStore, sha: str) -> bytes | None:
    path = store.root / "staging" / sha
    return path.read_bytes() if path.exists() else None


def _fs_raw(store: BlobStore, key: str) -> bytes | None:
    try:
        return (store.root / key).read_bytes()
    except FileNotFoundError:
        return None


def _object_raw(store: ObjectBlobStore, key: str) -> bytes | None:
    import opendal

    try:
        return store.op.read(key)
    except opendal.exceptions.NotFound:
        return None


_KILLED = """
import os, signal, sys
from pathlib import Path
from egzos.store.blobs import BlobStore
from egzos.store.objects import ObjectBlobStore, fs_operator
class Killing:
    def __init__(self, op): self.op = op
    def __getattr__(self, name): return getattr(self.op, name)
    def rename(self, *args): os.kill(os.getpid(), signal.SIGKILL)
where, write, kind = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
data = sys.stdin.buffer.read()
if kind == "fs":
    store = BlobStore(where / "blobs")
    os.replace = Killing.rename
else:
    store = ObjectBlobStore(fs_operator(where / "objects"))
    store.op = Killing(store.op)
getattr(store, write)(BlobStore.digest(data) if write in ("promote", "set_aside") else data)
"""


def _killed(kind: str) -> Callable[[Path, str, bytes], int | None]:
    def run(where: Path, write: str, data: bytes) -> int | None:
        if kind != "fs" and write not in ("promote", "set_aside"):
            return None  # OpenDAL's temporary write and its rename have no seam between them
        done = subprocess.run([sys.executable, "-c", _KILLED, str(where), write, kind],
                              input=data, check=False)
        assert done.returncode == -signal.SIGKILL, "the write ended before the rename"
        return done.returncode
    return run


def _objects_in_memory(_: Path) -> ObjectBlobStore:
    import opendal  # the dev extra's; imported here, so a missing one fails only these cases

    return ObjectBlobStore(opendal.Operator("memory"))


def _object_staged(store: ObjectBlobStore, sha: str) -> bytes | None:
    return _object_raw(store, f"staging/{sha}")  # a read, which every service answers for 0 bytes


class _Unsized:
    """An operator that answers as an object service whose answer to a HEAD of an empty object
    carries no length (#473): its `stat` and `exists` of an object of 0 bytes raise the library's
    `Unexpected` error, and so does its `copy` of one, copying nothing, while a read answers the 0
    bytes and a write succeeds. Its copy is whole at every instant, as a service's is: through
    `whole`, a directory that renames, to a name no listing reaches, then renamed into place. Set
    on a store once it is built, so `ObjectBlobStore`'s check of its operator stays as every
    caller meets it."""

    def __init__(self, op: Any, whole: Any) -> None:
        self._op, self._whole = op, whole

    def __getattr__(self, name: str) -> Any:
        return getattr(self._op, name)

    def stat(self, key: str) -> Any:
        import opendal

        meta = self._op.stat(key)
        if meta.content_length == 0 and not meta.is_dir:
            raise opendal.exceptions.Unexpected("the answer carries no content length")
        return meta

    def exists(self, key: str) -> bool:
        import opendal

        try:
            self.stat(key)
        except opendal.exceptions.NotFound:
            return False
        return True

    def copy(self, src: str, dst: str) -> None:
        self.stat(src)  # the service asks its length first
        tmp = f"copying/{os.urandom(8).hex()}"
        self._whole.copy(src, tmp)
        self._whole.rename(tmp, dst)


def _unsized_open(where: Path) -> ObjectBlobStore:
    """A directory standing for such a service, which has neither a rename nor, as the binding's
    store, a create-only write: each step takes the way it takes there."""
    from opendal.layers import CapabilityOverrideLayer

    whole = fs_operator(where / "objects")
    store = ObjectBlobStore(whole.layer(CapabilityOverrideLayer("rename=false")).layer(
        CapabilityOverrideLayer("write_with_if_not_exists=false")))
    store.op = _Unsized(store.op, whole)
    return store


_REOPEN = """from pathlib import Path
from egzos.store.{} import *
where = Path(sys.argv[1])
store = {}"""

BACKENDS: dict[str, BackendKind] = {
    "sqlite": BackendKind(cls=SqliteBackend, refuses=_sqlite_refuses,
                          brief=("egzos.backends.sqlite.LOCK_TIMEOUT", 0.05),
                          open=lambda where: SqliteBackend(where / "container.db")),
}
BLOB_STORES: dict[str, BlobStoreKind] = {
    "fs": BlobStoreKind(open=lambda where: BlobStore(where / "blobs"), staged=_fs_staged,
                        raw=_fs_raw, plant=lambda store, key, data: (store.root / key).write_bytes(
                            data), killed=_killed("fs"),
                        reopen=_REOPEN.format("blobs", "BlobStore(where / 'blobs')")),
    "opendal-fs": BlobStoreKind(open=lambda where: ObjectBlobStore(fs_operator(where / "objects")),
                                staged=_object_staged, raw=_object_raw,
                                plant=lambda store, key, data: store.op.write(key, data),
                                killed=_killed("opendal-fs"), receive_bound=32 << 20,
                                reopen=_REOPEN.format(
                                    "objects", "ObjectBlobStore(fs_operator(where / 'objects'))")),
    "opendal-memory": BlobStoreKind(open=_objects_in_memory, staged=_object_staged,
                                    raw=_object_raw,
                                    plant=lambda store, key, data: store.op.write(key, data)),
    "opendal-unsized": BlobStoreKind(
        open=_unsized_open, staged=_object_staged, raw=_object_raw,
        plant=lambda store, key, data: store.op.write(key, data), receive_bound=32 << 20,
        reopen="import os\nfrom pathlib import Path\nfrom typing import Any\n"
        "from egzos.store.objects import ObjectBlobStore, fs_operator\n"
        + inspect.getsource(_Unsized) + inspect.getsource(_unsized_open)
        + "store = _unsized_open(Path(sys.argv[1]))"),
}

if S3:
    def _s3_open(root: dict[str, str]) -> ObjectBlobStore:
        """The store the binding builds at `root`, its keys in the environment only meanwhile."""
        with pytest.MonkeyPatch.context() as env:
            for name, value in S3.items():
                env.setenv(name, value)
            return object_store(root)

    @contextlib.contextmanager
    def _s3_place(_: Path) -> Iterator[dict[str, str]]:
        """A prefix of its own under the one named, emptied after the test, whatever it left."""
        base = S3["EGZOS_BLOBS_S3_PREFIX"].strip("/")
        root = {"endpoint": S3["EGZOS_BLOBS_S3_ENDPOINT"].rstrip("/"),
                "bucket": S3["EGZOS_BLOBS_S3_BUCKET"],
                "prefix": f"{base}/t-{secrets.token_hex(8)}".strip("/")}
        try:
            yield root
        finally:
            op = _s3_open(root).op
            for entry in op.list("", recursive=True):
                op.delete(entry.path)

    BLOB_STORES["opendal-s3"] = BlobStoreKind(
        open=_s3_open, staged=_object_staged, place=_s3_place, raw=_object_raw,
        plant=lambda store, key, data: store.op.write(key, data), receive_bound=32 << 20,
        reopen="import json\nfrom egzos.binding import object_store\n"
               "store = object_store(json.loads(sys.argv[1]))")

if POSTGRES:
    from psycopg import connect, errors
    from psycopg.conninfo import make_conninfo
    from psycopg.sql import SQL, Identifier, Literal

    from egzos.backends.postgres import PostgresBackend, apply_schema

    @dataclass
    class PostgresPlace:
        """One test's schema, the role it grants to (one name), and the owner's connection."""

        schema: str
        conninfo: str = field(repr=False)  # as that role, its password made for this test alone
        owner: Any
        opened: list[Any] = field(default_factory=list)

    @contextlib.contextmanager
    def _postgres_place(_: Path) -> Iterator[PostgresPlace]:
        name, password = f"egzos_t_{secrets.token_hex(6)}", secrets.token_urlsafe(18)
        owner = connect(POSTGRES, autocommit=True)
        place = PostgresPlace(name, make_conninfo(POSTGRES, user=name, password=password), owner)
        try:
            owner.execute(SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                Identifier(name), Literal(password)))
            apply_schema(owner, name, name)
            owner.execute(SQL("SET search_path TO {}").format(Identifier(name)))
            yield place
        finally:
            for backend in place.opened:  # a thread's too: no connection outlives its test
                backend.db.close()
            owner.execute(SQL("DROP SCHEMA IF EXISTS {0} CASCADE; DROP ROLE IF EXISTS {0}").format(
                Identifier(name)))
            owner.close()

    def _postgres_open(place: PostgresPlace) -> PostgresBackend:
        place.opened.append(backend := PostgresBackend(place.conninfo, place.schema))
        return backend

    def _postgres_refuses(backend: PostgresBackend, act: str, seq: int) -> bool:
        sql = {"update": "UPDATE audit SET doc = '{{}}' WHERE seq = {}",
               "delete": "DELETE FROM audit WHERE seq = {}"}[act].format(int(seq))
        try:
            with backend.db.transaction(force_rollback=True):  # whatever happens, nothing is kept
                backend.db.execute(sql)
        except (errors.InsufficientPrivilege, errors.RaiseException):  # its grants, the trigger
            return True
        return False

    BACKENDS["postgres"] = BackendKind(cls=PostgresBackend, open=_postgres_open,
                                       refuses=_postgres_refuses, place=_postgres_place,
                                       brief=("egzos.backends.postgres.LOCK_TIMEOUT", "50ms"))


@pytest.fixture(params=sorted(BACKENDS))
def backend_name(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def backend_class(backend_name: str) -> type:
    return BACKENDS[backend_name].cls


@pytest.fixture
def where(backend_name: str, tmp_path: Path) -> Iterator[Any]:
    """Where this test's store is kept: its tmp_path, or a schema of its own."""
    with BACKENDS[backend_name].place(tmp_path) as place:
        yield place


@pytest.fixture
def make_backend(backend_name: str, where: Any) -> Callable[[], Any]:
    return functools.partial(BACKENDS[backend_name].open, where)


@pytest.fixture
def backend(make_backend: Callable[[], Any]) -> Any:
    return make_backend()


@pytest.fixture
def brief_lock(backend_name: str, monkeypatch: pytest.MonkeyPatch) -> None:
    """A backend opened after this waits a twentieth of a second for the write lock, not ten."""
    monkeypatch.setattr(*BACKENDS[backend_name].brief)


@pytest.fixture
def refuses(backend_name: str) -> Callable[[Any, str, int], bool]:
    return BACKENDS[backend_name].refuses


@pytest.fixture(params=sorted(BLOB_STORES))
def blob_store_name(request: pytest.FixtureRequest) -> str:
    return request.param


@pytest.fixture
def blob_place(blob_store_name: str, tmp_path: Path) -> Iterator[Any]:
    with BLOB_STORES[blob_store_name].place(tmp_path) as where:
        yield where


@pytest.fixture
def blobs(blob_store_name: str, blob_place: Any) -> Any:
    return BLOB_STORES[blob_store_name].open(blob_place)


@pytest.fixture
def fresh(backend_name: str, blob_store_name: str, tmp_path: Path
          ) -> Iterator[Callable[[], tuple[Any, Any]]]:
    """Opens one more home beside this test's: a backend and a blob store of this test's kinds at
    a place of their own, each emptied with the test."""
    with contextlib.ExitStack() as stack:
        def one() -> tuple[Any, Any]:
            where = tmp_path / secrets.token_hex(4)
            where.mkdir()
            backend, blobs = BACKENDS[backend_name], BLOB_STORES[blob_store_name]
            return (backend.open(stack.enter_context(backend.place(where))),
                    blobs.open(stack.enter_context(blobs.place(where))))
        yield one


@pytest.fixture
def in_child(blob_store_name: str, blob_place: Any) -> Callable[[str], str] | None:
    """Runs Python in a fresh process with `store` bound to the store `blobs` keeps, and answers
    what it prints; None where no other process reaches that store. An object store's keys reach
    the process through its environment alone."""
    reopen = BLOB_STORES[blob_store_name].reopen
    if reopen is None:
        return None
    named = isinstance(blob_place, dict)
    where = json.dumps(blob_place) if named else str(blob_place)
    env = {**os.environ, **S3} if named else None

    def run(code: str) -> str:  # -I: the installed package, whatever PYTHONPATH says
        done = subprocess.run([sys.executable, "-I", "-c", f"import sys\n{reopen}\n{code}", where],
                              env=env, capture_output=True, text=True, check=False)
        assert done.returncode == 0, done.stderr[-2000:]
        return done.stdout
    return run


@pytest.fixture
def s3_root(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[dict[str, str]]:
    """A prefix of its own on the object store the run names, emptied after the test, with the
    six variables set for the test, so that `object_store` builds stores on it."""
    if not S3:
        pytest.skip("no object store is named (EGZOS_TEST_S3)")
    for name, value in S3.items():
        monkeypatch.setenv(name, value)
    with _s3_place(tmp_path) as root:
        yield root


@pytest.fixture
def receive_bound(blob_store_name: str) -> int:
    return BLOB_STORES[blob_store_name].receive_bound


class _FailsAfterClose:
    """A writer whose close sends what it holds, then fails, as a send whose answer is lost."""

    def __init__(self, f: Any) -> None:
        self._f = f

    def __getattr__(self, name: str) -> Any:
        return getattr(self._f, name)

    def close(self) -> None:
        self._f.close()
        raise OSError("the answer to the send was lost")


class _ClosingFails:
    """An operator whose writers each fail at their close (`_FailsAfterClose`)."""

    def __init__(self, op: Any) -> None:
        self._op = op

    def __getattr__(self, name: str) -> Any:
        return getattr(self._op, name)

    def open(self, key: str, mode: str, **options: Any) -> Any:
        f = self._op.open(key, mode, **options)
        return _FailsAfterClose(f) if "w" in mode else f


@pytest.fixture
def fail_close(monkeypatch: pytest.MonkeyPatch) -> Callable[[Any], None]:
    """Makes each copy a store's `_receive` gives fail at its close, its bytes already at its
    name: an object store's send loses its answer, a directory's flush to the disk fails."""
    def arm(store: Any) -> None:
        if isinstance(store, ObjectBlobStore):
            monkeypatch.setattr(store, "op", _ClosingFails(store.op))
        else:
            def fsync(fd: int) -> None:
                raise OSError("the disk refused the flush")
            monkeypatch.setattr(os, "fsync", fsync)
    return arm


@pytest.fixture
def deleted_row(backend_name: str) -> Callable[..., tuple[bool, bool, str]]:
    """A record's row in the place for deleted bytes, read past its methods: its two marks and
    its document's text, as the table holds them. Given a `text`, the document is first replaced
    by it, committed, with the marks left as they were."""
    mark = "%s" if backend_name == "postgres" else "?"

    def row(backend: Any, sha: str, text: str | None = None) -> tuple[bool, bool, str]:
        if text is not None:
            with backend.atomic():  # committed, so no later block's rollback takes it back
                backend.db.execute(
                    f"UPDATE deleted_blobs SET doc = {mark} WHERE sha256 = {mark}", (text, sha))
        settled, purged, doc = backend.db.execute(
            f"SELECT settled, purged, doc FROM deleted_blobs WHERE sha256 = {mark}",
            (sha,)).fetchone()
        return bool(settled), bool(purged), doc

    return row


@pytest.fixture
def staged(blob_store_name: str) -> Callable[[Any, str], bytes | None]:
    return BLOB_STORES[blob_store_name].staged


@pytest.fixture
def raw(blob_store_name: str) -> Callable[[Any, str], bytes | None]:
    return BLOB_STORES[blob_store_name].raw


@pytest.fixture
def plant(blob_store_name: str) -> Callable[[Any, str, bytes], object]:
    return BLOB_STORES[blob_store_name].plant


@pytest.fixture
def killed(blob_store_name: str, tmp_path: Path) -> Callable[[str, bytes], int | None]:
    """`killed` on the store the `blobs` fixture keeps at this test's tmp_path."""
    return functools.partial(BLOB_STORES[blob_store_name].killed, tmp_path)


class CommitFailed(ConnectionError):
    """The fault `fail_commit` stands in for; a test names it `ConnectionError`, "COMMIT"."""


@pytest.fixture
def fail_commit() -> Callable[[Any], None]:
    """Arms a backend's next COMMIT to fail: its transaction is rolled back, not committed, and
    `CommitFailed` raised in the COMMIT's place, as a fault that loses the transaction raises."""
    def arm(backend: Any) -> None:
        real = backend.db

        class Failing:
            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

            def commit(self) -> None:
                backend.db = real
                real.rollback()
                raise CommitFailed("the COMMIT did not go through")

        backend.db = Failing()
    return arm


@pytest.fixture
def refuse_commit(backend_name: str) -> Callable[[Any, str], None]:
    """Arms a backend's next COMMIT to be refused by the store itself, its connection still up
    (§3.6), as each store reports it. `busy` and `busy, its other kind`: one the same act may be
    sent again after. On sqlite the file is still locked past the bound (the plain code, then an
    extended one) and the block is left open; on postgres the server reports a serialization
    failure, then a deadlock, and has rolled the block back. `for good`: a refusal the same act
    would meet again: on sqlite a full disk, the block left open as sqlite may leave it; on
    postgres a check that failed at the COMMIT, its block rolled back. With `rollback_fails`,
    the rollback the backend then sends fails too, as a second fault of the store's would, and
    rolls nothing back."""
    def arm(backend: Any, how: str, rollback_fails: bool = False) -> None:
        real = backend.db

        class Refusing:
            def __getattr__(self, name: str) -> Any:
                return getattr(real, name)

            def rollback(self) -> None:
                backend.db = real
                if backend_name == "postgres":
                    import psycopg
                    raise psycopg.OperationalError("the connection is lost")
                e = sqlite3.OperationalError("disk I/O error")
                e.sqlite_errorcode = sqlite3.SQLITE_IOERR
                raise e

            def commit(self) -> None:
                if not rollback_fails:
                    backend.db = real
                if backend_name == "postgres":
                    from psycopg import errors
                    real.rollback()
                    if how == "busy":
                        raise errors.SerializationFailure("could not serialize access")
                    if how == "busy, its other kind":
                        raise errors.DeadlockDetected("deadlock detected")
                    raise errors.ForeignKeyViolation("a check failed at the COMMIT")
                if how != "for good":
                    e = sqlite3.OperationalError("database is locked")
                    e.sqlite_errorcode = (sqlite3.SQLITE_BUSY if how == "busy"
                                          else sqlite3.SQLITE_BUSY_SNAPSHOT)
                    raise e  # sqlite leaves the block open on this one
                e = sqlite3.OperationalError("database or disk is full")
                e.sqlite_errorcode = sqlite3.SQLITE_FULL
                raise e  # and may on this one

        backend.db = Refusing()
    return arm
