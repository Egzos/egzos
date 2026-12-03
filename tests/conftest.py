# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Test fixtures for the egzos test suite — owned by a1p-planner.

Shared fixtures and configuration for pytest. Individual module fixture
files live under tests/<module>/conftest.py and are owned by the agent
responsible for that module.
"""

from __future__ import annotations

import hashlib
import itertools
from collections.abc import Callable

import pytest

from egzos.ledger import attributed
from egzos.model import ContextItem, Node, Token
from egzos.store.uploads import Uploads

_NAMES = itertools.count()


def _older_agent_file(uploads: Uploads, token: Token, scope: Node, data: bytes, *,
                      name: str | None = None, mime: str = "text/plain") -> ContextItem:
    """An agent's file as written before agents' files were kept (rest.md §4.4 item 3): the
    upload opened and its bytes staged by the store's own steps, then its item written with
    the bytes left staged and the record's `promoted` false, in one block, as `Uploads.item`
    wrote it then. Such a file stays as it was written, so the tests of a staged agent file
    make it this way and not through the door."""
    # rest.md §4.4: two files in one place do not have the same name, so each has its own.
    name = f"older{next(_NAMES)}.txt" if name is None else name
    with attributed(token):  # each entry stamped as the door stamps a request's
        record = uploads.open(token, scope=scope, name=name, mime=mime, size=len(data),
                              sha256=hashlib.sha256(data).hexdigest())
        assert uploads.put(token, record["id"], data) == "staged"
        with uploads.backend.atomic():
            record = uploads.backend.get_upload(record["id"])
            assert uploads.backend.spend_upload(record["id"], "item")
            written = uploads.store.add(upload=record, promote=False, kind="artifact",
                                        scope=scope, key=None, tags=[], token=token,
                                        actor=token.owner, principal=token.principal)
            uploads.backend.put_upload({**record, "item": written.id, "promoted": False})
    return written


@pytest.fixture
def older_agent_file() -> Callable[..., ContextItem]:
    """`_older_agent_file`, for the tests of every folder."""
    return _older_agent_file
