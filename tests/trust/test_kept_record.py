# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""Trust's reading of an artifact's upload record (rest.md §6 item 2): a list walks each chain of
sources once however long it is, and a record that cannot be read is judged as before keep."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from egzos.api.app import create_app
from egzos.container import OWNER, Container
from egzos.model import ContextItem

KW = {"actor": OWNER, "principal": "interactive"}


@pytest.fixture
def c(tmp_path):
    box = Container(tmp_path)
    box.owner = box.init()
    box.place = box.nodes.create("project", "p", box.nodes.user_root(), token=box.owner, **KW)
    box.agent = box.auth.mint(principal="client", owner="agent:a", client="a", role="contributor",
                              scopes=["*"], actor=OWNER, by_principal="interactive")
    return box


def _kept(c, data=b"\x89PNG kept"):
    return c.uploads.add_file(c.agent, scope=c.place, name="k.png", mime="image/png", data=data,
                              key=None, tags=[])


def _listed(c, monkeypatch, at, copies, *names):
    """The fetch list of `at` and `copies` copies chained below it, counting `names`' reads."""
    with c.backend.atomic():
        for n in range(copies):
            at = ContextItem.from_dict({**at.to_dict(), "id": f"copy{n:05}", "provenance": {
                **at.provenance, "derived_from": at.id}})
            c.backend.put(at)
    reads = dict.fromkeys(names, 0)
    for name in names:
        read = getattr(c.backend, name)
        monkeypatch.setattr(c.backend, name, lambda *v, name=name, read=read: (
            reads.__setitem__(name, reads[name] + 1), read(*v))[1])
    listed = TestClient(create_app(c)).get(f"/v1/fetch?scope={c.place.id}", headers={
        "Authorization": f"Bearer {c.owner.secret}"}).json()["items"]
    assert len(listed) == copies + 1
    return listed, reads


@pytest.mark.parametrize("copies", [2, 2000])
def test_a_list_walks_each_chain_of_copies_once_however_long(c, monkeypatch, copies):
    listed, reads = _listed(c, monkeypatch, _kept(c), copies, "upload_of", "items_naming")
    assert all("grant" in e for e in listed)
    assert reads == {"upload_of": copies + 1, "items_naming": 1}  # one read of each item


def test_before_the_step_a_list_walks_each_chain_of_copies_once(c, monkeypatch, older_agent_file):
    older = older_agent_file(c.uploads, c.agent, c.place, b"older")
    c.backend.db.execute("DROP INDEX items_sha256")  # the place for deleted bytes taken away
    c.uploads.place = None
    assert c.backend.deleted_ready() is False
    listed, reads = _listed(c, monkeypatch, older, 500, "get")
    assert not any("grant" in e for e in listed)
    assert reads["get"] <= 2 * 501  # each source read once, not once per copy below it


def test_a_record_that_cannot_be_read_is_judged_as_before_and_serves_no_more(c, monkeypatch,
                                                                             older_agent_file):
    kept, older = _kept(c), older_agent_file(c.uploads, c.agent, c.place, b"older")
    persons = c.uploads.add_file(c.owner, scope=c.place, name="p.png", mime="image/png",
                                 data=b"a person's", key=None, tags=[])
    assert [c.trust._staged(i) for i in (kept, older, persons)] == [False, True, False]
    monkeypatch.setattr(c.backend, "upload_of", lambda _: (_ for _ in ()).throw(OSError()))
    assert [c.trust._staged(i) for i in (kept, older, persons)] == [True, True, False]
