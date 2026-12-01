# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""The lifeboat (spec/design/lifeboat.md) through its real ASGI app: the session guard, every
region's states that apply to this container, the copy, the uniform not-found page, the two-step
promote with its step-up, the pending pages (tap spec L column) and the scheme switch."""

from __future__ import annotations

import html
import re
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from egzos.container import OWNER, Container
from egzos.web.app import Lifeboat, create_app, return_target
from egzos.web.strings import S

ORIGIN = "http://testserver"


@pytest.fixture
def lb(tmp_path, monkeypatch):
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    # Policy zero unless a test opens windows itself: every act taps (the tap spec's "policy zero").
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "0")
    c = Container(tmp_path / "home")
    token = c.init()
    item = c.store.add(body="Prefer imperative commit messages", kind="preference",
                       key="commit.style", tags=["style"], token=token, actor=OWNER,
                       principal="interactive")
    boat = Lifeboat(c, key="k" * 32, host="testserver")
    client = TestClient(create_app(boat, ORIGIN), base_url=ORIGIN)
    assert client.get(f"/?k={boat.key}", follow_redirects=False).status_code == 303
    return boat, client, item


def post(client, boat, url, data=None, origin=ORIGIN, csrf=True, headers=None, **kw):
    form = dict(data or {})
    if csrf:
        form["csrf"] = boat.form_key
    headers = {**({"Origin": origin} if origin else {}), **(headers or {})}
    return client.post(url, data=form, headers=headers, follow_redirects=False, **kw)


def unclocked(page: str) -> str:
    """A page without its print footer, which carries the wall clock to the second: two renders a
    second apart differ there and nowhere else."""
    return re.sub(r'<p class="print-footer">[^<]*</p>', "", page)


def fetches(boat):
    return [e for e in boat.c.ledger.tail(500) if e["event"] == "context.fetch"]


# --- the session guard and §18's headers ---
def test_session_guard_and_headers(lb, tmp_path):
    boat, client, _ = lb
    fresh = TestClient(create_app(boat, ORIGIN), base_url=ORIGIN)
    assert fresh.get("/").status_code == 403
    assert fresh.get("/?k=wrong", follow_redirects=False).status_code == 403
    r = client.get("/")
    assert r.status_code == 200
    # same-origin, not no-referrer: under no-referrer a browser sends a form POST's Origin as
    # `null`, which the guard refuses, so no act would ever land from a real browser.
    for header, value in (("referrer-policy", "same-origin"), ("cache-control", "no-store"),
                          ("x-content-type-options", "nosniff")):
        assert r.headers[header] == value
    csp = r.headers["content-security-policy"]
    assert "script-src 'self'" in csp and "connect-src 'self'" in csp  # htmx's own requests


def test_the_session_lives_on_a_per_launch_label_host(tmp_path, monkeypatch):
    from egzos.web import lifeboat_for
    from egzos.web.app import COOKIE

    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    c = Container(tmp_path / "home")
    c.init()
    boat, app, url = lifeboat_for(c, 7425)
    assert re.fullmatch(r"[0-9a-f]{20}\.localhost:7425", boat.host)
    assert url.startswith("http://127.0.0.1:7425/?k=") and boat.host not in url  # not in argv
    launch = TestClient(app, base_url="http://127.0.0.1:7425")
    r = launch.get(url, follow_redirects=False)
    assert r.status_code == 303 and "set-cookie" not in r.headers  # nothing set on 127.0.0.1
    to = r.headers["location"]
    assert to.startswith(f"http://{boat.host}/?h=")
    assert launch.get(url, follow_redirects=False).status_code == 403  # the key works once
    home = TestClient(app, base_url=f"http://{boat.host}")
    r = home.get(to, follow_redirects=False)
    # A page that moves on by itself, never a redirect: a `SameSite=Strict` cookie set on a
    # redirect that follows one from another site is left out of the next request by WebKit.
    assert r.status_code == 200 and "location" not in r.headers
    assert '<meta http-equiv=refresh content="0;url=/">' in r.text and boat.session not in r.text
    assert "<a href=/>search</a>" in r.text  # lifeboat.md §13's own name for the page at `/`
    cookie = r.headers["set-cookie"].lower()
    assert "domain=" not in cookie and "samesite=strict" in cookie and "httponly" in cookie
    home.cookies.set(COOKIE, boat.session)
    assert home.get("/").status_code == 200
    assert TestClient(app, base_url=f"http://{boat.host}").get(to).status_code == 403  # once
    back = home.get(to, follow_redirects=False)  # the session's own browser, back on that address
    assert (back.status_code, back.headers["location"]) == (303, "/")
    assert "set-cookie" not in back.headers
    wrong = TestClient(app, base_url=f"http://{boat.host}")
    wrong.cookies.set(COOKIE, "x" * len(boat.session))  # a cookie of that name is not the session
    r = wrong.get(to, follow_redirects=False)
    assert r.status_code == 403 and "location" not in r.headers
    launch.cookies.set(COOKIE, boat.session)
    assert launch.get("/").status_code == 403  # the session opens nothing on 127.0.0.1
    other = TestClient(app, base_url="http://other.localhost:7425")
    other.cookies.set(COOKIE, boat.session)
    assert other.get("/").status_code == 403  # nor on any other name


def test_in_flight_reads_promoting_and_the_acts_block_swaps_through_htmx(lb):
    # R9 in-flight: the primary act carries its in-flight word (§13), shown only while htmx has
    # the request out; every act is disabled and the block is aria-busy (lifeboat.js).
    boat, client, item = lb
    page = client.get(f"/items/{item.id}").text
    assert f'<span class="busy">{S["act.promote.inflight"]}</span>' in page
    assert 'hx-post="/items/' in page and 'hx-target="#acts"' in page
    assert 'hx-swap="outerHTML"' in page
    assert 'hx-disabled-elt="#acts button"' in page and "data-acts" in page
    script = client.get("/static/lifeboat.js").text
    assert 'setAttribute("aria-busy", "true")' in script
    assert 'removeAttribute("aria-busy")' in script
    hx = {"HX-Request": "true"}
    armed = post(client, boat, f"/items/{item.id}/promote", {"version": 1}, headers=hx)
    assert armed.status_code == 200 and S["act.promote.confirm"] in armed.text
    assert 'hx-trigger="load delay:10s"' in armed.text  # the armed block lapses back in place
    token = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    step = post(client, boat, f"/items/{item.id}/promote", {"version": 1, "arm": token}, headers=hx)
    # A redirect is a whole-page navigation under htmx (here the step-up's tap), never a swap.
    assert step.status_code == 200 and step.headers["HX-Redirect"].startswith("/tap/")
    refused = post(client, boat, f"/items/{item.id}/promote", {"version": 1}, csrf=False,
                   headers=hx)
    assert refused.status_code == 403 and refused.headers["HX-Refresh"] == "true"


def test_the_pending_acts_read_signing_in_flight(lb):
    boat, client, item = lb
    pid, _ = _proposal(boat, item, agent=True, verified=True)
    page = client.get(f"/pending/{pid}").text
    assert f'<span class="busy">{S["act.inflight"]}</span>' in page
    assert 'hx-target="#presence"' in page and 'hx-disabled-elt="#presence button"' in page
    denied = post(client, boat, f"/pending/{pid}", {"step": "deny"}, headers={"HX-Request": "true"})
    assert denied.headers["HX-Redirect"] == f"/pending/{pid}"


def test_vendored_htmx_is_the_published_2_0_11_build():
    """`static/htmx.min.js` is byte-identical to `package/dist/htmx.min.js` in the npm tarball of
    htmx.org@2.0.11, whose registry integrity is sha512-Thx/WtpeOQqSrqBCw/A1cwGJGg4UrVa3+sW0Gm
    rM3p4gJgO89ecH4qtbnyzDDWFvBTqjnIMCgELTNt636dtamA== (verified when vendored). Any edit to the
    file, or a version bump that does not update this digest, fails here."""
    import hashlib
    from importlib import resources

    data = resources.files("egzos.web").joinpath("static/htmx.min.js").read_bytes()
    assert hashlib.sha256(data).hexdigest() == (
        "d6fdc75f204e6bdefa99b69bf1e6d4ac69b8a364f77929f45c13476b4000f717")


def test_a_post_needs_the_origin_and_the_form_key(lb):
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    assert post(client, boat, url, {"version": 1}, origin=None).status_code == 403
    assert post(client, boat, url, {"version": 1}, origin="http://evil.test").status_code == 403
    assert post(client, boat, url, {"version": 1}, csrf=False).status_code == 403


# --- home / search (R2–R5) ---
def test_home_lists_recent_with_row_anatomy_and_hints(lb):
    boat, client, item = lb
    page = client.get("/").text
    assert "<title>egzos · search</title>" in page
    assert '<h1 tabindex="-1" autofocus><label for="q">Search</label></h1>' in page
    assert S["search.hints"] in page
    assert "Recent · 1 items" in page
    assert f'<a href="/items/{item.id}">' in page and "stamp--unverified" in page
    assert "you · v1 · <code>#style</code>" in page  # the owner's own write is theirs
    assert "just now" in page
    bot = boat.c.auth.mint(principal="client", owner=OWNER, client="claude-code",
                           role="contributor", scopes=[boat.c.nodes.inbox().id], actor=OWNER,
                           by_principal="interactive")
    boat.c.store.add(body="from the agent", token=bot, actor="claude-code", principal="client")
    assert "agent:claude-code · v1" in client.get("/").text


def test_search_counts_no_results_and_invalid_grammar(lb):
    boat, client, item = lb
    assert "Results · 1" in client.get("/?q=imperative").text
    assert "Results · 1" in client.get("/?q=kind:preference").text
    none = client.get("/?q=zzz-nothing").text
    assert "No results." in none and "<h2>Results</h2>" in none
    bad = html.unescape(client.get("/?q=colour:red").text)
    assert "That query isn't valid. Check the prefixes below." in bad and "<h2>" not in bad
    # a scope that does not exist answers exactly like one the viewer cannot see: no results
    assert "No results." in client.get("/?q=scope:project:nowhere").text


def test_pagination_is_fifty_with_an_opaque_cursor(lb):
    boat, client, _ = lb
    t = boat.c.require_token()
    for i in range(51):
        boat.c.store.add(body=f"note {i}", token=t, actor=OWNER, principal="interactive")
    first = client.get("/?q=note").text
    assert first.count("<li>") == 50 and "Next 50" in first
    nxt = re.search(r'href="(/\?q=note&amp;cursor=[^"]+)"', first).group(1).replace("&amp;", "&")
    cursor = nxt.split("cursor=")[1]
    forged = cursor[:-1] + ("A" if cursor[-1] != "A" else "B")
    assert client.get(f"/?q=note&cursor={forged}").text.count("<li>") == 50  # a forged cursor
    second = client.get(nxt).text
    assert second.count("<li>") == 1 and "Next 50" not in second
    # an invalid cursor renders the first page, never an error
    assert client.get("/?q=note&cursor=garbage").text.count("<li>") == 50


def test_a_root_item_shows_user_self_and_no_ring_word(lb):
    boat, client, _ = lb
    t = boat.c.require_token()
    root_item = boat.c.store.add(body="at the root", scope=boat.c.nodes.user_root(), token=t,
                                 actor=OWNER, principal="interactive")
    row = client.get("/?q=root").text
    assert '<code class="scope">user:self</code>' in row
    detail = client.get(f"/items/{root_item.id}").text
    start = detail.index('class="where"')
    where = detail[start : detail.index("</p>", start)]
    assert "<code>user:self</code>" in where and "ring" not in where


def test_an_item_at_the_global_root_keeps_its_ring(lb):
    boat, client, _ = lb
    t = boat.c.require_token()
    g = boat.c.store.add(body="at global", scope=boat.c.nodes.global_root(), token=t, actor=OWNER,
                         principal="interactive")
    detail = client.get(f"/items/{g.id}").text
    start = detail.index('class="where"')
    assert "ring global" in detail[start : detail.index("</p>", start)]  # only user:self has none


# --- item detail (R6–R9) ---
def test_item_detail_sections_and_fixed_title(lb):
    boat, client, item = lb
    page = client.get(f"/items/{item.id}").text
    assert "<title>egzos · item</title>" in page
    assert f"ITEM {item.id[:8]} … {item.id[-4:]} · preference · v1" in page
    assert '<h1 tabindex="-1" autofocus>Prefer imperative commit messages</h1>' in page
    assert " · ring thread" in page
    for heading in ("content", "provenance", "trust", "lifecycle", "tags and key"):
        assert f"<h2>{heading}</h2>" in page
    assert page.index("<h2>tags and key</h2>") < page.index("Promote to verified")


def test_a_long_body_cuts_at_4000_with_show_all(lb):
    boat, client, _ = lb
    t = boat.c.require_token()
    long = boat.c.store.add(body="x" * 4001, token=t, actor=OWNER, principal="interactive")
    page = client.get(f"/items/{long.id}").text
    assert "x" * 4000 + "…" in page and "Show all" in page
    assert "x" * 4001 in client.get(f"/items/{long.id}?full=1").text


def test_promote_is_two_presses_then_the_tap_then_back(lb):
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    armed = post(client, boat, url, {"version": 1})
    assert armed.status_code == 200 and "Confirm promotion" in armed.text
    assert 'http-equiv="refresh" content="10"' in armed.text
    token = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    assert boat.c.backend.get(item.id).status == "unverified"
    to_tap = post(client, boat, url, {"version": 1, "arm": token})
    assert to_tap.status_code == 303 and to_tap.headers["location"].startswith("/tap/")
    tap_url = to_tap.headers["location"]
    page = client.get(tap_url).text
    assert "<title>egzos · presence</title>" in page and "Sign and approve" in page
    post(client, boat, tap_url, {"step": "arm"}, csrf=False)
    back = post(client, boat, tap_url, {"step": "confirm"}, csrf=False)
    assert back.status_code == 303 and back.headers["location"] == f"/items/{item.id}"
    assert boat.c.backend.get(item.id).status == "verified"
    done = client.get(f"/items/{item.id}").text
    assert "Served as verified from now on." in done and "Promote to verified" not in done
    assert client.get(tap_url).status_code == 404  # one decision, one page


def test_the_tap_decides_in_its_own_request_presence_first_then_the_act(lb):
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    arm = re.search(r'name="arm" value="([^"]+)"',
                    post(client, boat, url, {"version": 1}).text).group(1)
    tap_url = post(client, boat, url, {"version": 1, "arm": arm}).headers["location"]
    post(client, boat, tap_url, {"step": "arm"}, csrf=False)
    post(client, boat, tap_url, {"step": "confirm"}, csrf=False)
    chain = [e["event"] for e in boat.c.ledger.tail(20)]
    assert chain.index("step_up") < chain.index("approval.promote")
    # The answer is parked by the decision itself, before the redirect is served.
    assert boat.outcomes[item.id][0] == "approved"


def test_a_promotion_tap_has_no_deny_and_leaving_changes_nothing(lb):
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    arm = re.search(r'name="arm" value="([^"]+)"',
                    post(client, boat, url, {"version": 1}).text).group(1)
    tap_url = post(client, boat, url, {"version": 1, "arm": arm}).headers["location"]
    page = client.get(tap_url).text
    # approve.pending has no deny act (capabilities.md §4); its decline is design-gap #122.
    assert "value=deny" not in page and "Sign and approve" in page
    forged = post(client, boat, tap_url, {"step": "deny"}, csrf=False)
    assert forged.status_code == 200 and "Sign and approve" in forged.text
    assert boat.c.backend.get(item.id).status == "unverified"
    assert client.get(tap_url).status_code == 200  # still live: nothing was decided


def test_a_confirm_that_was_never_armed_only_arms(lb):
    boat, client, item = lb
    r = post(client, boat, f"/items/{item.id}/promote", {"version": 1, "arm": "999.forged"})
    assert "Confirm promotion" in r.text and boat.c.backend.get(item.id).status == "unverified"


def test_a_version_mismatch_is_act_invalid(lb):
    boat, client, item = lb
    r = post(client, boat, f"/items/{item.id}/promote", {"version": 7})
    assert "This item changed. Reload to see it." in r.text


def test_an_open_window_covers_the_promote(lb, monkeypatch):
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "300")
    boat, client, item = lb
    t = boat.c.require_token()
    other = boat.c.store.add(body="tabs", kind="preference", token=t, actor=OWNER,
                             principal="interactive")
    for target in (item, other):
        url = f"/items/{target.id}/promote"
        arm = re.search(r'name="arm" value="([^"]+)"',
                        post(client, boat, url, {"version": 1}).text).group(1)
        r = post(client, boat, url, {"version": 1, "arm": arm})
        if target is item:
            post(client, boat, r.headers["location"], {"step": "arm"}, csrf=False)
            post(client, boat, r.headers["location"], {"step": "confirm"}, csrf=False)
    assert r.headers["location"] == f"/items/{other.id}"  # no tap: the window covered it
    assert boat.c.backend.get(other.id).status == "verified"
    assert "window open · thread → thread" in client.get("/").text  # R1 shell line


def _arm(client, boat, url, version=1):
    return re.search(r'name="arm" value="([^"]+)"',
                     post(client, boat, url, {"version": version}).text).group(1)


def test_the_window_copy_follows_the_stored_key_with_no_variable(lb, monkeypatch):
    """#117: the tap page reads the container's key, not the process's environment alone."""
    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS")
    boat, client, item = lb
    boat.c.set_config("step_up.window_seconds", 120, token=boat.c.require_token())
    url = f"/items/{item.id}/promote"
    r = post(client, boat, url, {"version": 1, "arm": _arm(client, boat, url)})
    tap = r.headers["location"]
    page = client.get(tap).text
    assert "org policy 2:00" in page and "2-minute window" in page
    post(client, boat, tap, {"step": "arm"}, csrf=False)
    post(client, boat, tap, {"step": "confirm"}, csrf=False)
    assert boat.c.backend.get(item.id).status == "verified"
    assert boat.presence.window_status()["state"] == "open"
    boat.c.set_config("step_up.window_seconds", 0, token=boat.c.require_token())
    assert boat.presence.window_status() is None  # stored 0: no window, whatever the chain holds


def test_an_act_that_fails_inside_a_window_reverts_to_ready_with_the_error_line(lb, monkeypatch):
    # R9 error: back to ready, a red line, nothing changed — and decide put it on the chain.
    boat, client, item = lb
    monkeypatch.setattr(boat.presence, "covers", lambda act: True)

    def broken(*a, **kw):
        raise OSError("disk went away")

    monkeypatch.setattr(boat.c.trust, "promote", broken)
    url = f"/items/{item.id}/promote"
    r = post(client, boat, url, {"version": 1, "arm": _arm(client, boat, url)})
    assert r.headers["location"] == f"/items/{item.id}"
    page = client.get(f"/items/{item.id}").text
    assert "go through. Nothing changed. Try again." in page
    assert 'class="outcome alarm-text"' in page
    assert S["act.promote"] in page  # the act is back, enabled
    assert boat.c.backend.get(item.id).status == "unverified"
    last = [e for e in boat.c.ledger.tail(10) if e["event"] == "step_up"][-1]["details"]
    assert last["outcome"] == "closed" and last["reason"] == "act failed"


def test_a_window_that_lapses_between_the_presses_changes_nothing(lb, monkeypatch):
    # R9 lapsed: armed while a window covered the act, confirmed after it closed.
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    monkeypatch.setattr(boat.presence, "covers", lambda act: True)
    arm = _arm(client, boat, url)
    monkeypatch.setattr(boat.presence, "covers", lambda act: False)
    monkeypatch.setattr(boat.presence, "window_status",
                        lambda: {"state": "lapsed", "at": "2026-10-03T23:00:00Z"})
    r = post(client, boat, url, {"version": 1, "arm": arm})
    assert r.headers["location"] == f"/items/{item.id}"  # not the tap: the person decides again
    page = client.get(f"/items/{item.id}").text
    assert "Presence lapsed at " in page and "Nothing changed. Sign again to continue." in page
    assert boat.c.backend.get(item.id).status == "unverified"
    # Armed with no window, the same confirm asks for presence as before.
    r = post(client, boat, url, {"version": 1, "arm": _arm(client, boat, url)})
    assert r.headers["location"].startswith("/tap/")


def test_a_pending_arm_is_bound_to_the_proposal_as_it_stood(lb):
    boat, client, item = lb
    pid, _ = _proposal(boat, item, agent=True, verified=True)
    armed = post(client, boat, f"/pending/{pid}", {"step": "arm"})
    token = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    p = boat.c.backend.get_proposal(pid)
    p["reason"] = "changed after the first press"
    boat.c.backend.put_proposal(p)
    post(client, boat, f"/pending/{pid}", {"step": "confirm", "arm": token, "mode": "window"})
    assert boat.c.backend.get_proposal(pid)["status"] == "open"  # re-arms; nothing executed


def test_artifact_download_is_an_audited_pull(lb, tmp_path):
    boat, client, _ = lb
    t = boat.c.require_token()
    f = tmp_path / "notes.txt"
    f.write_text("hello blob")
    art = boat.c.store.add(file=f, token=t, actor=OWNER, principal="interactive")
    page = client.get(f"/items/{art.id}").text
    assert "<th scope=\"row\">sha256</th>" in page and "Download" in page
    r = client.get(f"/items/{art.id}/download")
    assert r.content == b"hello blob" and boat.c.ledger.tail(1)[0]["event"] == "blob.pull"


# --- R12: one page for five causes ---
def test_the_uniform_not_found_page_for_every_cause(lb):
    boat, client, item = lb
    t = boat.c.require_token()
    gone = boat.c.store.add(body="gone", token=t, actor=OWNER, principal="interactive")
    boat.c.backend.tombstone(gone.id)
    bad = boat.c.store.add(body="bad", token=t, actor=OWNER, principal="interactive")
    boat.c.trust.quarantine(bad, token=t, actor=OWNER, reason="x")
    pages = [client.get(f"/items/{ref}") for ref in
             ("01HZZZZZZZZZZZZZZZZZZZZZZZ", gone.id, bad.id, "not..an%2Fid", "%2e%2e")]
    assert {p.status_code for p in pages} == {404}
    bodies = {unclocked(p.text) for p in pages}
    assert len(bodies) == 1 and '<h1 tabindex="-1" autofocus>Nothing here.</h1>' in bodies.pop()
    assert all(e["details"].get("view") for e in fetches(boat)[-5:])  # every cause is a read
    # The cause goes to the owner's ledger, never to the page (R6, D-T8).
    # The store's `get` never returns a tombstone, so that id records `not-found`.
    causes = [e["details"]["cause"] for e in fetches(boat)[-5:]]
    assert causes[:3] == ["not-found", "not-found", "quarantined"], causes
    assert client.get("/items/a b").status_code == 404
    assert fetches(boat)[-1]["details"]["cause"] == "malformed"


def test_a_method_no_route_declares_gets_the_uniform_page(lb):
    boat, client, item = lb
    page = client.get("/items/01HZZZZZZZZZZZZZZZZZZZZZZZ")
    for method in ("PUT", "DELETE", "PATCH"):
        r = client.request(method, f"/items/{item.id}")
        assert r.status_code == 404 and unclocked(r.text) == unclocked(page.text)
        assert fetches(boat)[-1]["details"]["cause"] == "method"
    r = client.get(f"/items/{item.id}?full=x")  # a parameter that does not parse: no 422 JSON
    assert r.status_code == 404 and unclocked(r.text) == unclocked(page.text)


def test_the_item_page_and_search_share_one_predicate(lb, monkeypatch):
    import dataclasses

    boat, client, _ = lb
    t = boat.c.require_token()
    rule = boat.c.store.add(body="an unverified rule", kind="rule", token=t, actor=OWNER,
                            principal="interactive")
    assert rule.id in client.get("/?q=unverified").text  # the curator sees it
    plain = dataclasses.replace(t, capabilities=[c for c in t.capabilities if c != "curate"])
    monkeypatch.setattr(boat, "token", lambda: plain)
    monkeypatch.setattr(boat.c, "require_token", lambda: plain)
    assert rule.id not in client.get("/?q=unverified").text  # rules are served verified-only
    assert client.get(f"/items/{rule.id}").status_code == 404  # and by id, the same answer
    assert fetches(boat)[-1]["details"]["cause"] == "not-yours"


def test_an_error_renders_the_card_and_no_detail(lb, monkeypatch):
    boat, client, _ = lb

    def boom(*a, **k):
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr("egzos.web.app.find", boom)
    r = client.get("/")
    assert r.status_code == 500 and "Something went wrong on the container." in r.text
    assert "secret internal detail" not in r.text and 'role="alert"' in r.text
    assert fetches(boat)[-1]["details"]["view"] == "error"  # the card is a read too


def test_a_nul_in_a_path_a_query_or_a_form_is_the_uniform_page(lb):
    # rest.md §3: U+0000 never reaches a backend's refusal (the generic card); every place gets
    # the page an unknown id gets, which names neither the character nor the field.
    boat, client, item = lb
    unknown = unclocked(client.get("/items/01HZZZZZZZZZZZZZZZZZZZZZZZ").text)
    for r in (client.get("/pending/p%00"), client.get("/?q=a%00b"),
              post(client, boat, f"/items/{item.id}/promote", {"version": "1\0"})):
        assert r.status_code == 404 and unclocked(r.text) == unknown
        assert fetches(boat)[-1]["details"]["cause"] == "malformed"
    assert boat.c.backend.get(item.id).status == "unverified"


def test_a_body_that_is_no_form_is_the_uniform_page(lb):
    # R12: a shape no route declares gets the one not-found page, a multipart body that does not
    # parse included, as before the guard read the form itself.
    boat, client, item = lb
    unknown = unclocked(client.get("/items/01HZZZZZZZZZZZZZZZZZZZZZZZ").text)
    r = client.post(f"/items/{item.id}/promote", content=b"--x\r\nnot a part",
                    headers={"Origin": ORIGIN, "Content-Type": "multipart/form-data; boundary=x"},
                    follow_redirects=False)
    assert r.status_code == 404 and unclocked(r.text) == unknown
    assert boat.c.backend.get(item.id).status == "unverified"


def test_a_busy_store_answers_503_and_changes_nothing(lb, monkeypatch):
    from egzos._types import StorageBusy

    boat, client, item = lb

    def busy(*a, **k):
        raise StorageBusy("driver text: lock held by pid 42")

    proposals = boat.c.backend.list_proposals
    monkeypatch.setattr("egzos.web.app.find", busy)
    monkeypatch.setattr(boat.c.backend, "list_proposals", busy)  # the shell's read is busy too
    before = len(boat.c.ledger.tail(500))
    r = client.get("/")
    assert r.status_code == 503 and r.headers["retry-after"] == "1"
    assert S["fail.error"] in r.text and "pid 42" not in r.text  # R12's card and its words
    assert len(boat.c.ledger.tail(500)) == before  # nothing written
    monkeypatch.setattr(boat.c.backend, "list_proposals", proposals)
    monkeypatch.setattr(boat.presence, "covers", lambda act: True)
    monkeypatch.setattr(boat.c.trust, "promote", busy)
    armed = post(client, boat, f"/items/{item.id}/promote", {"version": 1})
    token = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    r = post(client, boat, f"/items/{item.id}/promote", {"version": 1, "arm": token})
    assert r.status_code == 503 and r.headers["retry-after"] == "1" and S["fail.error"] in r.text
    assert "pid 42" not in r.text and boat.c.backend.get(item.id).status == "unverified"
    armed = post(client, boat, f"/items/{item.id}/promote", {"version": 1})
    token = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    r = post(client, boat, f"/items/{item.id}/promote", {"version": 1, "arm": token},
             headers={"HX-Request": "true"})  # htmx swaps no 5xx: it reloads the page
    assert r.status_code == 503 and r.headers["hx-refresh"] == "true"


# --- the pending pages (the tap spec, L column) ---
def _proposal(boat, item, *, agent=False, verified=False):
    c = boat.c
    owner = c.require_token()
    if verified:
        c.trust.promote(c.backend.get(item.id), token=owner, actor=OWNER)
    org = c.nodes.create("org", "acme", c.nodes.user_root(), token=owner, actor=OWNER,
                         principal="interactive")
    c.auth.mint(principal="client", owner=OWNER, client="watcher", role="reader",
                scopes=[org.id], actor=OWNER, by_principal="interactive")
    by = owner
    if agent:
        by = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                         scopes=["*"], actor=OWNER, by_principal="interactive")
    r = c.trust.move(c.backend.get(item.id), org, token=by, actor="bot" if agent else OWNER)
    return r["proposal"]["id"], org


def test_pending_empty_and_nav_count(lb):
    boat, client, item = lb
    page = client.get("/pending").text
    assert "<title>egzos · pending</title>" in page and "Nothing is waiting for you." in page
    assert '<a href="/pending">pending</a>' in client.get("/").text
    _proposal(boat, item)
    assert "pending · 1" in client.get("/").text
    assert 'class="scheme"' not in client.get("/pending").text  # D-T5: no scheme switch there


def test_pending_detail_sign_two_presses_and_outcome(lb):
    boat, client, item = lb
    pid, org = _proposal(boat, item, agent=True, verified=True)
    page = client.get(f"/pending/{pid}").text
    assert "1 waiting for you" in page and "publish · outward" in page
    assert f"PROPOSAL {pid[:8]} … {pid[-4:]}" in page
    assert "agent:bot states:" in page
    assert "agent-run move resets" in page and "Consequence. Everything under" in page
    assert "Signing proves you are here. No window opens." in page
    armed = post(client, boat, f"/pending/{pid}", {"step": "arm"})
    assert "Confirm signature" in armed.text and 'content="10"' in armed.text
    tok = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    done = post(client, boat, f"/pending/{pid}", {"step": "confirm", "arm": tok,
                                                  "mode": "window"})
    assert done.status_code == 303
    outcome = client.get(f"/pending/{pid}").text
    assert f"1 items at {boat.c.nodes.path(org)}, unverified. No window opened." in outcome
    step = [e for e in boat.c.ledger.tail(50) if e["event"] == "step_up"][-1]
    assert step["details"]["via"] == "lifeboat" and step["details"]["outcome"] == "approved"


def test_pending_deny_is_one_press_with_the_canonical_outcome(lb):
    boat, client, item = lb
    pid, _ = _proposal(boat, item)
    post(client, boat, f"/pending/{pid}", {"step": "deny"})
    page = client.get(f"/pending/{pid}").text
    assert "The items never existed at" in page and "Staged bytes kept 30 days cold." in page
    assert boat.c.backend.get_proposal(pid)["status"] == "denied"


def test_a_quarantined_manifest_drops_sign_for_the_red_line(lb):
    boat, client, item = lb
    pid, _ = _proposal(boat, item)
    boat.c.trust.quarantine(boat.c.backend.get(item.id), token=boat.c.require_token(),
                            actor=OWNER, reason="x")
    page = client.get(f"/pending/{pid}").text
    assert "Contains a quarantined item. It cannot move." in page
    assert "Sign and approve" not in page and ">Deny<" in page


# --- R10 scheme switch and consent.md D-C5 ---
def test_the_scheme_switch_sets_the_cookie_and_returns_safely(lb):
    boat, client, _ = lb
    r = post(client, boat, "/prefs", {"scheme": "dark-violet", "return": "/?q=imperative"})
    assert r.status_code == 303 and r.headers["location"] == "/?q=imperative"
    page = client.get("/").text
    assert '<html lang="en" data-scheme="dark" data-canvas="violet">' in page
    assert 'aria-pressed="true">dark · violet' in page
    # Replace the cookie, as a browser would. Setting it alongside the server's host-scoped one
    # sends both, and which one the server reads is the test client's header order (#10 F40).
    client.cookies.delete("egz-scheme")
    client.cookies.set("egz-scheme", "<script>")
    assert "<html lang=\"en\">" in client.get("/").text  # invalid cookie is no cookie


@pytest.mark.parametrize("value,expected", [
    ("//evil.com/x", "/"), ("/\\x", "/"), ("/%2F%2Fx", "/"), ("/items/a/b", "/"),
    ("/elsewhere", "/"), ("https://evil.example/", "/"), ("/items/01ABC", "/items/01ABC"),
    ("/pending?x=1", "/pending"), ("/?q=a%20b", "/?q=a%20b"), ("/items/..", "/"), ("", "/"),
])
def test_return_follows_d_c5(value, expected):
    assert return_target(value) == expected


# --- every page is a read ---
def test_every_view_is_an_audited_read(lb):
    boat, client, item = lb
    for url in ("/", f"/items/{item.id}", "/pending", "/?q=x"):
        before = len(fetches(boat))
        client.get(url)
        after = fetches(boat)
        assert len(after) == before + 1 and "pending_count" in after[-1]["details"]


def test_the_hosted_tap_links_its_styles_and_no_page_allows_inline_style(lb):
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    tap_url = post(client, boat, url, {"version": 1, "arm": _arm(client, boat, url)}).headers[
        "location"]
    r = client.get(tap_url)
    assert '<link rel=stylesheet href="/static/tap.css">' in r.text and "<style>" not in r.text
    assert "unsafe-inline" not in r.headers["content-security-policy"]
    assert "style-src 'self'" in r.headers["content-security-policy"]
    css = client.get("/static/tap.css")
    assert css.status_code == 200 and css.headers["content-type"].startswith("text/css")


def test_a_failed_promote_through_the_tap_changes_nothing_and_says_so(lb, monkeypatch):
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    arm = re.search(r'name="arm" value="([^"]+)"',
                    post(client, boat, url, {"version": 1}).text).group(1)
    tap_url = post(client, boat, url, {"version": 1, "arm": arm}).headers["location"]

    def broken(*a, **kw):
        raise OSError("disk went away")

    monkeypatch.setattr(boat.c.trust, "promote", broken)
    post(client, boat, tap_url, {"step": "arm"}, csrf=False)
    r = post(client, boat, tap_url, {"step": "confirm"}, csrf=False)
    assert r.status_code == 200 and "That didn&#x27;t go through. Nothing changed." in r.text
    assert boat.c.backend.get(item.id).status == "unverified"
    last = [e for e in boat.c.ledger.tail(10) if e["event"] == "step_up"][-1]["details"]
    assert last["outcome"] == "closed" and last["reason"] == "act failed"


def test_a_busy_store_at_the_tap_answers_503_on_the_taps_own_page(lb, monkeypatch):
    from egzos._types import StorageBusy

    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    arm = re.search(r'name="arm" value="([^"]+)"',
                    post(client, boat, url, {"version": 1}).text).group(1)
    tap_url = post(client, boat, url, {"version": 1, "arm": arm}).headers["location"]

    def busy(*a, **kw):
        raise StorageBusy("driver text: lock held by pid 42")

    monkeypatch.setattr(boat.c.trust, "promote", busy)
    post(client, boat, tap_url, {"step": "arm"}, csrf=False)
    r = post(client, boat, tap_url, {"step": "confirm"}, csrf=False)
    assert r.status_code == 503 and r.headers["retry-after"] == "1"
    # The tap's page and R9's words, not R12's card; no driver text; still live for a retry.
    assert "That didn&#x27;t go through. Nothing changed." in r.text
    assert "Sign and approve" in r.text
    assert S["fail.error"] not in r.text and "pid 42" not in r.text
    assert boat.c.backend.get(item.id).status == "unverified"
    steps = [e["details"] for e in boat.c.ledger.tail(10) if e["event"] == "step_up"]
    assert [d["outcome"] for d in steps[-2:]] == ["approved", "closed"]  # as any failed act
    assert steps[-1]["reason"] == "act failed" and steps[-1]["error"] == "StorageBusy"
    assert client.get(tap_url).status_code == 200


def test_an_ambiguous_scope_searches_every_match_and_picks_none(lb):
    from egzos.store.find import find

    boat, client, _ = lb
    t = boat.c.require_token()
    root = boat.c.nodes.user_root()
    a = boat.c.nodes.create("org", "a", root, token=t, actor=OWNER, principal="interactive")
    b = boat.c.nodes.create("org", "b", root, token=t, actor=OWNER, principal="interactive")
    pa = boat.c.nodes.create("project", "x", a, token=t, actor=OWNER, principal="interactive")
    pb = boat.c.nodes.create("project", "x", b, token=t, actor=OWNER, principal="interactive")
    one = boat.c.store.add(body="alpha", scope=pa, token=t, actor=OWNER, principal="interactive")
    two = boat.c.store.add(body="beta", scope=pb, token=t, actor=OWNER, principal="interactive")
    found = {i.id for _, i in find(boat.c, t, "scope:project:x")}
    assert found == {one.id, two.id}


def test_the_lifeboat_refuses_a_client_principal_before_it_binds(tmp_path, monkeypatch):
    from egzos.web import serve_web

    c = Container(tmp_path / "home")
    c.init()
    bot = c.auth.mint(principal="client", owner=OWNER, client="bot", role="curator",
                      scopes=["*"], actor=OWNER, by_principal="interactive")
    monkeypatch.setenv("EGZOS_TOKEN", bot.secret)

    def never_runs(*a, **kw):
        pytest.fail("the server must not start for a client principal")

    monkeypatch.setattr("uvicorn.run", never_runs)
    with pytest.raises(PermissionError, match="owner's"):
        serve_web(Container(tmp_path / "home"), port=0, open_browser=False)


def test_a_refused_pending_approval_is_on_the_chain_and_closes_the_window(lb, monkeypatch):
    from egzos.trust import TrustError

    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "300")
    boat, client, _ = lb
    t = boat.c.require_token()
    root = boat.c.nodes.user_root()
    org = boat.c.nodes.create("org", "o", root, token=t, actor=OWNER, principal="interactive")
    a = boat.c.nodes.create("project", "a", org, token=t, actor=OWNER, principal="interactive")
    b = boat.c.nodes.create("project", "b", org, token=t, actor=OWNER, principal="interactive")
    boat.c.auth.mint(principal="client", owner=OWNER, client="w", role="reader", scopes=[b.id],
                     actor=OWNER, by_principal="interactive")
    item = boat.c.store.add(body="n", scope=a, token=t, actor=OWNER, principal="interactive")
    pid = boat.c.trust.move(item, b, token=t, actor=OWNER)["proposal"]["id"]

    def refuse(*args, **kw):
        raise TrustError("manifest changed since the proposal was made — re-propose")

    monkeypatch.setattr(boat.c.trust, "execute", refuse)
    armed = post(client, boat, f"/pending/{pid}", {"step": "arm"})
    tok = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    post(client, boat, f"/pending/{pid}", {"step": "confirm", "arm": tok, "mode": "window"})
    steps = [e["details"] for e in boat.c.ledger.tail(20) if e["event"] == "step_up"]
    assert [s["outcome"] for s in steps[-2:]] == ["approved", "closed"]
    assert steps[-1]["reason"] == "refused"
    assert boat.presence.window_status() is None  # the signature's window closed with the refusal


def _window_left(boat) -> float | None:
    """Seconds until the newest `step_up`'s window closes; None when it opened none."""
    step = [e["details"] for e in boat.c.ledger.tail(20) if e["event"] == "step_up"][-1]
    assert step["outcome"] == "approved"
    if step["window_closes"] is None:
        return None
    closes = datetime.strptime(step["window_closes"], "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=UTC)
    return (closes - datetime.now(UTC)).total_seconds()


def test_a_tapped_promote_opens_a_window_no_longer_than_its_page_said(lb, monkeypatch):
    """#117: the tap page stated 60 s; the key is 300 by the confirm: the window lasts 60 s."""
    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS")
    boat, client, item = lb
    t = boat.c.require_token()
    boat.c.set_config("step_up.window_seconds", 60, token=t)
    url = f"/items/{item.id}/promote"
    arm = re.search(r'name="arm" value="([^"]+)"',
                    post(client, boat, url, {"version": 1}).text).group(1)
    tap_url = post(client, boat, url, {"version": 1, "arm": arm}).headers["location"]
    assert "1-minute window" in post(client, boat, tap_url, {"step": "arm"}, csrf=False).text
    boat.c.set_config("step_up.window_seconds", 300, token=t)
    assert "5-minute window" in client.get(tap_url).text  # a later load of the same page
    post(client, boat, tap_url, {"step": "confirm"}, csrf=False)
    assert 0 < _window_left(boat) <= 61


@pytest.mark.parametrize("shown", [0, 60, 300])
def test_a_pending_approve_opens_a_window_only_when_its_page_showed_one(lb, monkeypatch, shown):
    """#117: armed with the key at `shown`, 300 at the confirm: a window opens only if shown, and
    lasts no longer than the armed page said."""
    monkeypatch.delenv("EGZOS_STEP_UP_WINDOW_SECONDS")
    boat, client, _ = lb
    t = boat.c.require_token()
    boat.c.set_config("step_up.window_seconds", shown, token=t)
    root = boat.c.nodes.user_root()
    org = boat.c.nodes.create("org", "o", root, token=t, actor=OWNER, principal="interactive")
    a = boat.c.nodes.create("project", "a", org, token=t, actor=OWNER, principal="interactive")
    b = boat.c.nodes.create("project", "b", org, token=t, actor=OWNER, principal="interactive")
    boat.c.auth.mint(principal="client", owner=OWNER, client="w", role="reader", scopes=[b.id],
                     actor=OWNER, by_principal="interactive")  # an audience: the move parks
    item = boat.c.store.add(body="n", scope=a, token=t, actor=OWNER, principal="interactive")
    pid = boat.c.trust.move(item, b, token=t, actor=OWNER)["proposal"]["id"]
    armed = post(client, boat, f"/pending/{pid}", {"step": "arm"}).text
    form = dict(re.findall(r'name="(arm|mode)" value="([^"]+)"', armed))
    boat.c.set_config("step_up.window_seconds", 300, token=t)
    post(client, boat, f"/pending/{pid}", {"step": "confirm", **form})
    left = _window_left(boat)
    assert (left is not None) == bool(shown) and (left or 0) <= shown + 1


def test_a_promote_of_an_item_no_longer_pending_is_refused_on_the_chain(lb):
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    arm = re.search(r'name="arm" value="([^"]+)"',
                    post(client, boat, url, {"version": 1}).text).group(1)
    tap_url = post(client, boat, url, {"version": 1, "arm": arm}).headers["location"]
    t = boat.c.require_token()
    boat.c.trust.quarantine(boat.c.backend.get(item.id), token=t, actor=OWNER, reason="x")
    post(client, boat, tap_url, {"step": "arm"}, csrf=False)
    post(client, boat, tap_url, {"step": "confirm"}, csrf=False)
    last = [e for e in boat.c.ledger.tail(10) if e["event"] == "step_up"][-1]["details"]
    assert last["outcome"] == "closed" and last["reason"] == "refused"
    assert boat.c.backend.get(item.id).status == "quarantined"


def test_quarantine_notices_pin_at_the_end_of_the_queue_without_a_link(lb):
    boat, client, item = lb
    t = boat.c.require_token()
    copy = boat.c.store.add(body="copy", token=t, actor=OWNER, principal="interactive")
    copy.provenance["derived_from"] = item.id
    boat.c.backend.put(copy)
    boat.c.trust.quarantine(boat.c.backend.get(item.id), token=t, actor=OWNER, reason="x")
    page = client.get("/pending").text
    assert '<li class="notice"><span class="kind alarm">quarantined · propagated</span>' in page
    assert f"derived_from {item.id[:8]}… · quarantined " in page
    notice = page[page.index('<li class="notice">'):]
    assert "<a " not in notice[:notice.index("</li>")]  # a notice, not an act
    assert S["queue.empty"] in page  # nothing to act on; the notice still shows
    # The page names that item, so the read records it, as home and item views record theirs.
    assert fetches(boat)[-1]["details"]["notices"] == [copy.id]


def test_copy_comes_from_strings_and_the_empty_header_drops_its_number(lb):
    boat, client, item = lb
    detail = client.get(f"/items/{item.id}").text
    assert '<p class="where">in <a href=' in detail  # §13 item.scope.root, around the link
    for key in ("prov.actor", "prov.approved", "life.created", "life.version", "dl.status"):
        assert f"<dt>{S[key]}</dt>" in detail, key
    assert "you · v1" in client.get("/").text  # §13 row.meta
    boat.c.trust.quarantine(boat.c.backend.get(item.id), token=boat.c.require_token(),
                            actor=OWNER, reason="x")
    assert "<h2>Recent</h2>" in client.get("/").text  # R3 empty: the header without a number


def test_the_armed_pending_page_is_a_read_and_a_refusal_is_styled_as_one(lb, monkeypatch):
    from egzos.trust import TrustError

    boat, client, item = lb
    pid, org = _proposal(boat, item, agent=True, verified=True)
    before = len(fetches(boat))
    armed = post(client, boat, f"/pending/{pid}", {"step": "arm"})
    assert len(fetches(boat)) == before + 1  # the armed page re-shows the proposal: audited

    def refuse(*args, **kw):
        raise TrustError("manifest changed since the proposal was made — re-propose")

    monkeypatch.setattr(boat.c.trust, "execute", refuse)
    tok = re.search(r'name="arm" value="([^"]+)"', armed.text).group(1)
    post(client, boat, f"/pending/{pid}", {"step": "confirm", "arm": tok, "mode": "window"})
    assert boat.outcomes[pid][0] == "invalid"
    page = client.get(f"/pending/{pid}").text
    # `invalid` is ink, not alarm (lifeboat.md §1.2's colour law; the tap spec R4).
    assert 'class="outcome" role="status"' in page and "alarm-text" not in page


def test_every_lifeboat_route_runs_on_the_event_loop():
    import inspect

    from fastapi.routing import APIRoute

    # The shared sqlite connection is safe only while no handler runs in the threadpool (a sync
    # `def` would): backends/sqlite.py states it; this keeps it true.
    app = create_app(Lifeboat(Container.__new__(Container), host="testserver"), ORIGIN)
    routes = [r for r in app.routes if isinstance(r, APIRoute)]
    assert routes and all(inspect.iscoroutinefunction(r.endpoint) for r in routes)


def test_a_tap_refuses_an_item_changed_since_it_was_armed(lb):
    # Tap spec §2.5: the act is the one the person saw. The armed version rides into the tap's
    # decision, and a change between the issue and the signature lands nothing.
    boat, client, item = lb
    url = f"/items/{item.id}/promote"
    arm = re.search(r'name="arm" value="([^"]+)"',
                    post(client, boat, url, {"version": 1}).text).group(1)
    tap_url = post(client, boat, url, {"version": 1, "arm": arm}).headers["location"]
    changed = boat.c.backend.get(item.id)
    changed.lifecycle["version"] = 2
    boat.c.backend.put(changed)
    post(client, boat, tap_url, {"step": "arm"}, csrf=False)
    post(client, boat, tap_url, {"step": "confirm"}, csrf=False)
    assert boat.outcomes[item.id][0] == "invalid"
    assert boat.c.backend.get(item.id).status == "unverified"


@pytest.mark.parametrize("where", ["key", "handoff", "cookie", "form", "cursor"])
def test_non_ascii_credentials_get_the_one_refusal_not_a_500(tmp_path, monkeypatch, where):
    from egzos.web import lifeboat_for
    from egzos.web.app import COOKIE

    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    c = Container(tmp_path / "home")
    c.init()
    boat, app, url = lifeboat_for(c, 7425)
    launch = TestClient(app, base_url="http://127.0.0.1:7425")
    home = TestClient(app, base_url=f"http://{boat.host}")
    bad = "é" * 8
    if where == "key":
        r = launch.get(f"/?k={bad}", follow_redirects=False)
    elif where == "handoff":
        launch.get(url, follow_redirects=False)  # a hand-off is now held, so it is compared
        r = home.get(f"/?h={bad}", follow_redirects=False)
    elif where == "cookie":
        r = home.get("/", headers={"cookie": f"{COOKIE}={bad}".encode()})
    else:
        home.get(launch.get(url, follow_redirects=False).headers["location"])
        if where == "form":
            r = home.post("/items/x/promote", data={"csrf": bad, "version": "1"},
                          headers={"Origin": f"http://{boat.host}"}, follow_redirects=False)
        else:
            r = home.get("/", params={"q": "x", "cursor": f"1.{bad}"})
    assert r.status_code in (200, 403)
    if where == "cursor":
        assert r.status_code == 200  # a forged cursor is the first page (R5)


def test_the_launch_says_what_to_do_when_localhost_does_not_resolve(capsys):
    from egzos.web import LOCALHOST_HINT, _launch

    assert _launch("http://127.0.0.1:1/?k=x", True, opener=lambda u: True)
    assert _launch("http://127.0.0.1:1/?k=x", False, terminal=True) is False
    out = capsys.readouterr().out
    assert out.count(LOCALHOST_HINT) == 2 and "egzoscore web --no-open" in LOCALHOST_HINT


def test_the_promoted_line_sits_with_the_stamp_unlabelled(lb):
    # §3.4: Trust is the status stamp plus, for verified, the trust.promoted line itself — no
    # second `promoted` label in front of a value that already begins with the word.
    boat, client, item = lb
    owner = boat.c.auth.interactive_token()
    boat.c.trust.promote(boat.c.backend.get(item.id), token=owner, actor=OWNER)
    page = client.get(f"/items/{item.id}").text
    assert "<dt>promoted</dt>" not in page
    assert re.search(r'stamp--verified">verified</span> promoted \d\d:\d\d:\d\d · manifest sha256 ',
                     page)


def test_an_item_stored_with_a_lossy_inline_shows_no_lossy_text(lb, tmp_path):
    """#407: a small text file an older container stored with a lossy `inline` shows no body;
    its bytes are the download's, and the record is not rewritten by the read."""
    boat, client, _ = lb
    t = boat.c.require_token()
    (tmp_path / "old.txt").write_bytes(b"caf\xe9 lossy body")
    item = boat.c.store.add(file=tmp_path / "old.txt", token=t, actor=OWNER,
                            principal="interactive")
    item.content["inline"] = "caf\ufffd lossy body"
    boat.c.backend.put(item)
    page = client.get(f"/items/{item.id}").text
    assert "lossy body" not in page and "\ufffd" not in page
    assert boat.c.backend.get(item.id).content["inline"] == "caf\ufffd lossy body"
