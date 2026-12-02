# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""`audit_newest_each` (storage.md §3) on every backend: for each description, the entry a walk
of the whole chain ends on, read from the chain's newest end; a row that only holds the same text
is passed over, and where the store cannot tell from the text, the walk answers."""

from __future__ import annotations

import hashlib
import json

import pytest

from egzos._types import GENESIS_HASH
from egzos.backends.base import NEWEST_DEEP, NEWEST_ROWS, NEWEST_WINDOW, newest_each

AGENT = {"actor": "agent:cl-1", "details": {"for": "user:ann"}}
ENDED = {"event": "identity.revoke", "subject": "term-1",
         "details": {"kind": "terminal", "outcome": "revoked", "for": "user:ann"}}


def _body(backend, n=0, **fields):
    last = backend.audit_last()
    body = {"ts": f"2026-12-01T00:00:00.{(last['seq'] if last else 0) + n:06d}Z",
            "event": "context.fetch", "actor": "user:ann", "principal": "interactive",
            "subject": None, "scope": None, "details": {},
            "prev_hash": last["hash"] if last else GENESIS_HASH, **fields}
    return {**body, "hash": hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()}


def _append(backend, **fields):
    return backend.audit_append(_body(backend, **fields))


def _walked(backend, want):
    """The entry a walk of the whole chain ends on, written out here and not asked of the code."""
    newest, named = None, [name for name in ("event", "actor", "subject") if name in want]
    for entry in backend.audit_iter():
        details = all(entry["details"].get(k) == v for k, v in want.get("details", {}).items())
        if details and all(entry[name] == want[name] for name in named):
            newest = entry
    return newest


def _walks(backend, monkeypatch) -> list[int]:
    """Counts this backend's walks of the whole chain from here on."""
    walks, real = [], backend.audit_iter
    monkeypatch.setattr(backend, "audit_iter", lambda: walks.append(1) or real())
    return walks


def test_audit_at_answers_the_entry_at_a_seq_by_its_key(backend, monkeypatch):
    """storage.md §3 (#337): the entry the store gave that `seq`, None where the chain holds none
    there, and never by a walk."""
    assert backend.audit_at(1) is None  # an empty chain
    made = [_append(backend, details={"n": n}) for n in range(5)]
    walks = _walks(backend, monkeypatch)
    assert [backend.audit_at(entry["seq"]) for entry in made] == made
    assert backend.audit_at(made[-1]["seq"]) == backend.audit_last()
    assert backend.audit_at(made[-1]["seq"] + 1) is None and backend.audit_at(0) is None
    assert walks == []


def test_each_description_is_answered_by_the_entry_a_walk_ends_on(backend, monkeypatch):
    first = _append(backend, actor="agent:cl-1", details={"for": "user:ann", "query": "a"})
    _append(backend, details={"terminal": "term-1"})
    newest = _append(backend, actor="agent:cl-1", event="item.add", subject="i1",
                     details={"for": "user:ann"})
    _append(backend, actor="agent:cl-1", details={"for": "user:bob"})  # another person's
    _append(backend, actor="agent:cl-2", details={"for": "user:ann"})  # another agent's
    ended = _append(backend, event="identity.revoke", subject="term-1",
                    details={"kind": "terminal", "outcome": "revoked", "for": "user:ann"})
    _append(backend, event="identity.revoke", subject="term-1",
            details={"kind": "terminal", "outcome": "absent", "for": "user:ann"})
    wants = [AGENT, {"actor": "user:ann", "details": {"terminal": "term-1"}}, ENDED,
             {"actor": "agent:cl-9", "details": {"for": "user:ann"}}, AGENT, {"subject": "i1"}]
    walks = _walks(backend, monkeypatch)
    found = backend.audit_newest_each(wants)
    assert walks == [] and found[0] == newest == found[4] and found[2] == ended
    assert found[0]["seq"] > first["seq"] and found[3] is None and found[5] == newest
    assert found == [_walked(backend, want) for want in wants]
    assert backend.audit_newest_each([]) == [] and walks == [1] * len(wants)  # `_walked`'s own


def test_a_row_that_only_holds_the_same_text_is_passed_over(backend, monkeypatch):
    seen = _append(backend, actor="agent:cl-1", details={"for": "user:ann"})
    _append(backend, actor="user:ann", subject="agent:cl-1", details={"note": "user:ann"})
    _append(backend, actor="self", details={"who": "agent:cl-1", "nested": {"for": "user:ann"}})
    _append(backend, actor="self", details={"q": '"agent:cl-1" "user:ann"', "for": "user:ann"})
    _append(backend, actor="agent:cl-1", details={"for": ["user:ann"]})  # a list is not the value
    walks = _walks(backend, monkeypatch)
    assert backend.audit_newest_each([AGENT]) == [seen] and walks == []


def test_past_what_one_read_takes_the_next_read_answers_and_then_the_walk(backend, monkeypatch):
    monkeypatch.setattr("egzos.backends.base.NEWEST_CANDIDATES", 2)
    monkeypatch.setattr("egzos.backends.base.NEWEST_ROUNDS", 2)
    seen = _append(backend, actor="agent:cl-1", details={"for": "user:ann"})
    walks = _walks(backend, monkeypatch)
    for others in (3, 2):  # three other entries above it, then five
        for _ in range(others):
            _append(backend, actor="self", details={"who": "agent:cl-1", "for": "user:ann"})
        assert backend.audit_newest_each([AGENT, ENDED]) == [seen, None]
    assert walks == [1]  # the second read found it under three; under five, the walk did


def test_a_value_no_writer_spells_one_way_is_answered_by_the_walk(backend, monkeypatch):
    odd = [{"actor": "agent:café", "details": {"for": "user:ann"}},
           {"actor": 'agent:"q"', "details": {"for": "user:ann"}},
           {"actor": "agent:back\\slash", "details": {"for": "user:ann"}},
           {"actor": "agent:a/b<c>&d", "details": {"for": "user:ann"}},
           {"actor": "agent:cl-1", "details": {"for": ["user:ann"]}}, {}]
    made = [_append(backend, actor=want["actor"], details=want["details"]) for want in odd[:5]]
    _append(backend, actor="agent:cl-1", details={"for": {"user": "ann"}})  # no value asked for
    last = _append(backend, actor="agent:cl-1", details={"for": "user:ann"})
    walks = _walks(backend, monkeypatch)
    assert backend.audit_newest_each([*odd, AGENT, odd[0]]) == [*made, last, last, made[0]]
    assert walks == [1]  # one walk answers every description that needs it


def test_an_entry_older_than_the_newest_rows_is_read_for_and_not_walked_for(backend, monkeypatch):
    monkeypatch.setattr("egzos.backends.base.NEWEST_WINDOW", 3)
    seen = _append(backend, actor="agent:cl-1", details={"for": "user:ann"})
    ended = _append(backend, **ENDED)
    for _ in range(5):
        _append(backend)
    newer = _append(backend, actor="agent:cl-2", details={"for": "user:ann"})
    walks = _walks(backend, monkeypatch)
    wants = [AGENT, ENDED, {"actor": "agent:cl-2", "details": {"for": "user:ann"}},
             {"actor": "agent:cl-9", "details": {"for": "user:ann"}}]
    assert backend.audit_newest_each(wants) == [seen, ended, newer, None] and walks == []


def test_the_first_read_stops_at_the_newest_rows_on_every_store(backend, monkeypatch):
    """With the newest three rows read first and one description more than are read to the end,
    entries older than those rows are left to the one walk: a store whose first read went past
    the newest rows would answer them itself, and no walk would be made."""
    monkeypatch.setattr("egzos.backends.base.NEWEST_WINDOW", 3)
    wants = [{"actor": f"agent:cl-{n}", "details": {"for": "user:ann"}}
             for n in range(NEWEST_DEEP + 1)]
    old = [_append(backend, actor=want["actor"], details={"for": "user:ann"}) for want in wants]
    for _ in range(3):
        _append(backend)
    walks = _walks(backend, monkeypatch)
    assert backend.audit_newest_each(wants) == old and walks == [1]
    newer = _append(backend, actor="agent:cl-0", details={"for": "user:ann"})
    assert backend.audit_newest_each(wants) == [newer, *old[1:]] and walks == [1]  # four left


def test_more_descriptions_left_than_are_read_to_the_end_cost_one_walk(backend, monkeypatch):
    """Past `NEWEST_DEEP` descriptions that the newest rows do not answer, one walk answers them
    all, as one walk answered every list before: at most four passes on the store's side and
    one walk, whatever a call is asked."""
    seen = _append(backend, actor="agent:cl-1", details={"for": "user:ann"})
    never = [{"actor": f"agent:no-{n}", "details": {"for": "user:ann"}} for n in range(12)]
    walks = _walks(backend, monkeypatch)
    assert backend.audit_newest_each([*never[:NEWEST_DEEP], AGENT]) == [*[None] * NEWEST_DEEP, seen]
    assert walks == []
    assert backend.audit_newest_each([*never, AGENT]) == [*[None] * 12, seen] and walks == [1]


@pytest.mark.parametrize("unanswered", [0, NEWEST_DEEP, NEWEST_DEEP + 1, 40, 500])
def test_the_reads_one_call_makes_are_bounded_whatever_it_is_asked(unanswered, monkeypatch):
    """`newest_each` alone, over a store that answers the first description near the head and
    holds nothing for the others: one read of the newest rows for all of them, then one more for
    those left where they are few, or one walk where they are many. Never a read for each."""
    hit = {"seq": 9, "actor": "agent:cl-1", "details": {"for": "user:ann"}}
    wants = [AGENT] + [{"actor": f"agent:no-{n}"} for n in range(unanswered)]
    reads: list[tuple] = []

    def first(texts, n, window):
        reads.append(("first", sorted(texts), window))
        return {0: [hit]} if 0 in texts else {}

    def walk():
        reads.append(("walk",))
        return iter([hit])

    assert newest_each(wants, first, lambda *a: reads.append(("more",)) or [], walk) == [
        hit, *[None] * unanswered]
    kinds = [read[0] for read in reads]
    few = 0 < unanswered <= NEWEST_DEEP
    assert kinds == ["first"] + ["first"] * few + ["walk"] * (unanswered > NEWEST_DEEP)
    assert reads[0][2] == min(NEWEST_WINDOW, NEWEST_ROWS // len(wants))  # fewer each, as more
    assert not few or reads[1][1:] == (list(range(1, unanswered + 1)), None)
    monkeypatch.setattr("egzos.backends.base.NEWEST_ROWS", len(wants) - 1)  # more than its rows
    monkeypatch.setattr("egzos.backends.base.NEWEST_DEEP", 0)
    reads.clear()
    assert newest_each(wants, first, lambda *a: [], walk) == [hit, *[None] * unanswered]
    assert [read[0] for read in reads] == ["walk"]  # no first read at all: the walk alone


def test_entries_appended_as_a_run_are_found_as_any_other(backend):
    head = _append(backend)
    run, prev = [], head["hash"]
    for n, actor in enumerate(("agent:cl-1", "self", "agent:cl-1"), 1):
        body = _body(backend, n, actor=actor, details={"for": "user:ann"}, prev_hash=prev)
        run.append(body)
        prev = body["hash"]
    stored = backend.audit_append_all(run)
    assert backend.audit_newest_each([AGENT]) == [stored[2]] == [_walked(backend, AGENT)]
