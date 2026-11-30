# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""rest.md §4.5, "A proposal is shown as its ids now stand": a parked proposal keeps the paths it
was parked with, and every surface shows the two places as their ids stand when it is served,
through `TrustEngine.proposal_now`. What is stored, its manifest, and the decision on ids do not
change."""

from __future__ import annotations

import copy

import pytest

from egzos.api.app import pending_body
from egzos.authz.presence import build_act
from egzos.container import OWNER, Container
from egzos.trust import GONE_PLACE, said

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def parked(tmp_path, monkeypatch):
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    c = Container(tmp_path / "home")
    owner = c.init()
    org = c.nodes.create("org", "acme", c.nodes.user_root(), token=owner, **KW)
    src = c.nodes.create("project", "p", org, token=owner, **KW)
    dst = c.nodes.create("project", "q", org, token=owner, **KW)
    c.auth.mint(principal="client", owner=OWNER, client="watcher", role="reader",
                scopes=[dst.id], actor=OWNER, by_principal="interactive")
    item = c.store.add(body="draft", scope=src, token=owner, **KW)
    pid = c.trust.move(item, dst, token=owner, actor=OWNER)["proposal"]["id"]
    return c, owner, org, src, dst, item, pid


def _rename(c, node, name):
    current = c.backend.get_node(node.id)
    current.name = name
    c.backend.put_node(current)


def test_every_surface_shows_the_names_the_places_bear_now(parked):
    c, owner, org, src, dst, item, pid = parked
    stored = copy.deepcopy(c.backend.get_proposal(pid))
    assert stored["to_path"].endswith("project:q")
    _rename(c, dst, "renamed")
    _rename(c, org, "acme2")  # an ancestor's rename shows in both ends
    to_now, from_now = (c.nodes.path(c.backend.get_node(n.id)) for n in (dst, src))
    assert "org:acme2" in to_now and to_now.endswith("project:renamed")

    [wire] = pending_body(c, owner)["proposals"]
    assert (wire["from_path"], wire["to_path"]) == (from_now, to_now)
    assert (wire["from"], wire["to"]) == (src.id, dst.id)

    act = build_act(c, pid, token=owner)
    assert (act["from"], act["to"], act["dest"]) == (from_now, to_now, to_now)
    assert to_now in act["title"] and to_now in act["consequence"]
    assert "acme/" not in act["title"] and "project:q" not in str(act)

    # What is stored, its manifest included, is as it was parked; the decision is on ids.
    assert c.backend.get_proposal(pid) == stored
    done = c.trust.execute(pid, token=owner, actor=OWNER)
    assert done["manifest"] == stored["manifest"] and done["to_path"] == stored["to_path"]
    assert c.backend.get(item.id).scope == dst.id
    assert c.trust.proposal_now(done)["to_path"] == to_now


def test_a_place_that_is_gone_shows_no_stored_name(parked):
    c, owner, _org, src, dst, _item, pid = parked
    stored = copy.deepcopy(c.backend.get_proposal(pid))
    gone = c.backend.get_node(dst.id).to_dict()
    c.backend.put_node(type(dst).from_dict({**gone, "removed_at": "2026-11-30T00:00:00Z"}))
    shown = c.trust.proposal_now(stored)
    assert shown["to_path"] is None and shown["from_path"] == c.nodes.path(src)
    assert said(shown["to_path"]) == GONE_PLACE
    # A proposal one of whose places is gone is decided by no token, so no surface lists it.
    assert pending_body(c, owner)["proposals"] == []
    assert build_act(c, pid, token=owner) is None
    assert c.backend.get_proposal(pid) == stored
