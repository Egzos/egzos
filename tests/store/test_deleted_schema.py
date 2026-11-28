# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The place for deleted bytes (storage.md §4, v0.7 §AN), what every backend holds once its objects
are there: the expression indexes over the documents never fail a write, and `agent_kept` is the one
reading of an agent's kept upload."""

from __future__ import annotations

import pytest

from egzos.identity import principal_id
from egzos.ledger import Ledger
from egzos.model import ContextItem
from egzos.store.deleted import agent_kept, kept_by_agent_id
from egzos.store.uploads import person_of

#: A document holding U+0000, one no JSON parser but Python's reads (`NaN`), and a lone surrogate.
ODD = {"nul": "a\u0000b", "nan": float("nan"), "surrogate": "\ud800"}


def _upload(uid, principal, promoted, **extra):
    return {"id": uid, "principal": principal, "actor": "self", "scope": "n", "name": "a.txt",
            "mime": "text/plain", "size": 3, "sha256": "0" * 64,
            "opened_at": "2026-10-23T00:00:00Z", "expires_at": "2026-10-23T01:00:00Z",
            "staged": True, "item": f"i-{uid}", "promoted": promoted, "discarded": False, **extra}


@pytest.mark.parametrize("field", sorted(ODD))
def test_an_odd_document_is_written_and_read_back_on_every_table_the_place_indexes(backend, field):
    value = ODD[field]
    item = ContextItem(id=f"i-{field}", kind="artifact", scope="n",
                       content={"sha256": "a" * 64, "odd": value})
    backend.put(item)
    backend.put_upload(_upload(field, "t1", False, name=f"x{value}" if field != "nan" else "x"))
    odd = {} if field == "surrogate" else {"odd": value}  # an entry is hashed as UTF-8
    entry = Ledger(backend).append("context.fetch", actor="self", principal="interactive",
                                   subject=item.id, **odd)
    got = backend.get(item.id)
    assert got is not None and repr(got.content["odd"]) == repr(value)
    assert backend.get_upload(field)["item"] == f"i-{field}"
    assert repr(list(backend.audit_iter())) == repr([entry])


AGENTS = {principal_id("c", "s"), principal_id("c:x", "s%")}


@pytest.mark.parametrize(("principal", "actor", "promoted", "kept"), [
    (principal_id("c", "s"), "agent:c", True, True),  # an agent's, kept
    (principal_id("c:x", "s%"), "agent:c:x", True, True),  # an agent's, in the escaped spelling
    (principal_id("c", "s"), "agent:c", False, False),  # an agent's, still waiting for a person
    (principal_id(None, "s"), "user:s", True, False),  # a person's
    (principal_id("c", "s", "terminal"), "user:s", True, False),  # a person's, at a terminal
    ("01JD7Q5RZ0000000000000000", "agent:c", True, False),  # a container `Token`'s ULID
    ("agent:x", "agent:x", True, False),  # a free-text owner, which no `principal_id` writes
    *[(principal_id("c", "s"), "agent:c", p, False) for p in ("true", 1)],  # not exactly true
    (None, "agent:c", True, False),  # a record naming no opener
    *[(principal_id("c", "s"), a, True, False)  # an agent's id beside another's owner, or none
      for a in ("agent:d", "user:s", "self", None)],
])
def test_an_upload_was_kept_from_an_agent_only_where_it_was_kept_and_that_agent_opened_it(
        principal, actor, promoted, kept):
    record = _upload("u", principal, promoted, actor=actor)
    assert agent_kept(record) is kept
    # One reading of the opener with the uploads' own (`person_of`); the undo's wider reading
    # leaves out the recorded actor alone, so it refuses on every record kept here and more.
    assert kept is (kept_by_agent_id(record) and person_of(principal, actor) is not None)
    assert kept_by_agent_id(record) is (promoted is True and principal in AGENTS)
