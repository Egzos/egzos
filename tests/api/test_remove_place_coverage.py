# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A removal (rest.md §4.8) by a person whose access names some places, not every place, reads
the same number of times whatever the number of its notes; and the coverage the removal works out
for many places at once (`TrustEngine.covered`) is `covers`' answer for each of them."""

from __future__ import annotations

import dataclasses

import test_remove_place as base
import test_remove_place_holds as holds
import test_remove_place_size as size

c, door, sign, KW = base.c, base.door, base.sign, base.KW


def _person(c, sub):
    return next(t for t in c.trust.principals()
                if t.owner == f"user:{sub}" and t.principal == "interactive")


def _reads(c, door, sign, n, monkeypatch):
    root = c.nodes.user_root()
    one = c.nodes.create("project", f"one{n}", root, token=c.owner, **KW)
    two = c.nodes.create("project", f"two{n}", root, token=c.owner, **KW)
    c.identity.grant_user("bob", name="bob", scopes=[one.id, two.id],
                          capabilities=["fetch", "remember", "organize"], **KW)
    bob = {"token": _person(c, "bob"), "actor": "user:bob", "principal": "interactive"}
    thread = c.nodes.create("thread", "t", one, **bob)
    with c.backend.atomic():
        for i in range(n):
            c.store.add(body=f"note {i}", scope=thread, **bob)
    with monkeypatch.context() as m:
        seen = size._calls(c, m)
        first = base._rm(door, sign("bob"), thread.id).json()
        asked = seen[0]
    assert first["removes"]["items"] == n
    with monkeypatch.context() as m:
        seen = size._calls(c, m)
        assert holds._yes(door, sign("bob"), thread.id, first).json() == {"result": "removed"}
    return asked, seen[0]


def test_a_narrow_grants_removal_reads_the_same_whatever_the_number_of_notes(
        c, door, sign, monkeypatch):
    few, many = (_reads(c, door, sign, n, monkeypatch) for n in (5, 40))
    assert few == many, (few, many)


def test_coverage_of_many_places_is_covers_answer_for_each(c):
    root = c.nodes.user_root()
    top = c.nodes.create("project", "top", root, token=c.owner, **KW)
    under = c.nodes.create("thread", "under", top, token=c.owner, **KW)
    aside = c.nodes.create("project", "aside", root, token=c.owner, **KW)
    places = [root, top, under, aside]

    def path_up(token, p):  # the place itself, then each parent: one of them named
        return "*" in token.scopes or bool(
            set(token.scopes) & {a.id for a in c.nodes.ancestors(p)})

    for scopes in ([top.id], [under.id], [root.id], ["nothing"], ["*"], []):
        token = dataclasses.replace(c.owner, scopes=scopes)
        for some in (places, [under, top], [under]):
            want = {p.id for p in some if path_up(token, p)}
            assert c.trust.covered(token, some) == want, scopes
            assert {p.id for p in some if c.trust.covers(token, p)} == want, scopes
    assert c.trust.covered(dataclasses.replace(c.owner, revoked=True), places) == set()


def test_the_places_within_some_ids_are_the_ones_ancestors_finds_and_a_shared_parent_is_read_once(
        c, monkeypatch):
    root = c.nodes.user_root()
    top = c.nodes.create("project", "top", root, token=c.owner, **KW)
    threads = [c.nodes.create("thread", f"t{i}", top, token=c.owner, **KW) for i in range(4)]
    # Stored by hand: a place whose parent is not there, and two that are each other's parent.
    lost = dataclasses.replace(threads[0], id="01HZZZZZZZZZZZZZZZZZZZZZZA",
                               parent="01HNOSUCHPARENT")
    a = dataclasses.replace(threads[1], id="01HZZZZZZZZZZZZZZZZZZZZZZB",
                            parent="01HZZZZZZZZZZZZZZZZZZZZZZC")
    b = dataclasses.replace(threads[2], id="01HZZZZZZZZZZZZZZZZZZZZZZC", parent=a.id)
    for odd in (lost, a, b):
        c.backend.put_node(odd)
    for some in (threads, [*threads, top], [lost, *threads], [a, b, *threads], [a]):
        for ids in ([top.id], [root.id], [threads[0].id], [b.id], ["01HNOSUCHPARENT"], []):
            want = {n.id for n in some if set(ids) & {x.id for x in c.nodes.ancestors(n)}}
            assert c.nodes.within(ids, some) == want, (ids, [n.name for n in some])
    with monkeypatch.context() as m:
        seen = size._calls(c, m)
        assert c.nodes.within([root.id], threads) == {t.id for t in threads}
        assert seen[0] == 2  # the project and the root, once for the four threads
    known = {t.id: t for t in threads}
    assert c.nodes.path(threads[0], known) == c.nodes.path(threads[0])
    assert {top.id, root.id} <= set(known)  # the parents read are kept for the next path

