# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""GHSA-g47c-ph44-w5wm: the presence page and the lifeboat's pages draw the escape class as
visible escapes.

A title, a tag, a body, a file's name, a place's name, a token's name and a proposal's reason are
untrusted display data that every surface escapes (rest.md §4.4 item 1, §4.7). The pages a person
reads and confirms on draw each character of category Cc, Cf, Zl or Zp and each with the
Default_Ignorable_Code_Point property as its escape (`\\xNN`, `\\uNNNN`, `\\UNNNNNNNN`), as the
command line prints it, but four: U+200C and U+200D, which ordinary writing and emoji sequences
need, and U+FE0E and U+FE0F, the text and emoji presentation selectors. Newline and tab stay: bodies
have lines. Ordinary text, those four among it, is drawn byte for byte as HTML escaping alone draws
it, and every link, form action and form value on a page leads and submits exactly what it would
with HTML escaping alone: what is shown is escaped, never what is sent. Names stored before the
character rule ran may hold such characters, so the test writes them as such a record would hold
them."""

from __future__ import annotations

import hashlib
import html
import re
import threading
import unicodedata
import urllib.request

import pytest
from fastapi.testclient import TestClient

from egzos._term import replaced
from egzos.authz import presence
from egzos.authz.presence import Presence, Tap, build_act
from egzos.container import OWNER, Container
from egzos.web import app as web
from egzos.web.app import Lifeboat, create_app

pytestmark = pytest.mark.adversarial

ORIGIN = "http://testserver"
KW = {"actor": OWNER, "principal": "interactive"}
#: The four characters ordinary writing needs: the zero-width non-joiner and joiner, and the text
#: and emoji presentation selectors.
KEPT = {"‌", "‍", "︎", "️"}
#: Unicode's Default_Ignorable_Code_Point property, as DerivedCoreProperties.txt lists it.
IGNORABLE = [(0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160),
             (0x17B4, 0x17B5), (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E),
             (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
             (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A),
             (0xE0000, 0xE0FFF)]
#: Every character a page may not draw raw, newline and tab aside: the four categories from the
#: character database of the Python that runs the test, and the property from the list above.
BARRED = ({chr(n) for n in range(0x110000)
           if unicodedata.category(chr(n)) in ("Cc", "Cf", "Zl", "Zp")}
          | {chr(n) for low, high in IGNORABLE for n in range(low, high + 1)}) - KEPT
RAW = re.compile("[" + "".join(sorted(BARRED - {"\n", "\t"})) + "]")
#: Bidi controls: an override, an embedding, isolates and their close, and the marks.
BIDI = "a‮b‫c⁦d⁧e⁨f⁩g‬h‏i‎j؜k"
#: A message spelled in tag characters, then zero-width characters inside ordinary words.
TAGGED = "".join(chr(0xE0000 + ord(ch)) for ch in "hello")
FORMAT = f"a\U000e0001{TAGGED}\U000e007fb na​me so­ft ﻿bom wo⁠rd"
#: Bytes spelled in variation selectors, then a Hangul filler and other characters that do not show.
SPELLED = "".join(chr(0xFE00 + b) if b < 14 else chr(0xE0100 + b - 14) for b in b"hello\x00\x0d")
HIDDEN = f"a{SPELLED}b haㅤngul gra͏pheme ᅟᅠﾠ"
#: Persian with a zero-width non-joiner, emoji sequences with joiners, a keycap, both presentation
#: selectors, accents and CJK.
WORDS = ("café ☕ שלום 日本 \U0001f469‍\U0001f4bb می‌خواهم "
         "\U0001f468‍\U0001f469‍\U0001f467 ❤️ 1️⃣ ❤︎")
DATA = b"%PDF-1.7 a file"


def _escape(match: re.Match[str]) -> str:
    n = ord(match.group(0))
    return f"\\x{n:02x}" if n < 0x100 else f"\\u{n:04x}" if n < 0x10000 else f"\\U{n:08x}"


def drawn(text: str) -> str:
    """`text` as a page draws it: each barred character as its escape, then HTML-escaped."""
    return html.escape(RAW.sub(_escape, text), quote=True)


@pytest.fixture(autouse=True)
def _every_act_taps(monkeypatch):
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    monkeypatch.setenv("EGZOS_STEP_UP_WINDOW_SECONDS", "0")


def _box(tmp_path, text: str):
    """A lifeboat over a container whose place names, token names, an agent's note (its title,
    body, tags and key), a file's name and an open proposal's reason hold `text`."""
    c = Container(tmp_path / "home")
    owner = c.init()
    place = c.nodes.create("project", "notes", c.nodes.user_root(), token=owner, **KW)
    org = c.nodes.create("org", "acme", c.nodes.user_root(), token=owner, **KW)
    for node in (place, org):
        node.name = f"{node.name} {text}"  # a name given before the character rule ran
        c.backend.put_node(node)
    bot = c.auth.mint(principal="client", owner=OWNER, client="bot", role="operator",
                      scopes=["*"], actor=OWNER, by_principal="interactive")
    watcher = c.auth.mint(principal="client", owner=OWNER, client="watcher", role="reader",
                          scopes=[org.id], actor=OWNER, by_principal="interactive")
    for token in (bot, watcher):
        token.client = f"{token.client} {text}"
        c.backend.put_token(token)
    agent = {"token": bot, "actor": "bot", "principal": "client"}
    note = c.store.add(body=f"{text} title\n{text} body", tags=[f"tag {text}"], key="k.note",
                       scope=place, **agent)
    moved = c.store.add(body=f"{text} moved\nbody", tags=[text], scope=place, **agent)
    record = c.uploads.open(owner, scope=place, name="report.pdf", mime="application/pdf",
                            size=len(DATA), sha256=hashlib.sha256(DATA).hexdigest())
    c.backend.put_upload({**record, "name": f"{text}.pdf"})  # recorded before the rule ran
    c.uploads.put(owner, record["id"], DATA)
    report = c.uploads.item(owner, record["id"], scope=place, key=None, tags=[])
    pid = c.trust.move(c.backend.get(moved.id), org, token=bot, actor="bot")["proposal"]["id"]
    proposal = c.backend.get_proposal(pid)
    proposal["reason"] = f"{text} reason"
    c.backend.put_proposal(proposal)
    boat = Lifeboat(c, key="k" * 32, host="testserver")
    client = TestClient(create_app(boat, ORIGIN), base_url=ORIGIN)
    assert client.get(f"/?k={boat.key}", follow_redirects=False).status_code == 303
    return boat, client, note, report, pid


def post(client, url, data, *, boat=None):
    form = {**data, **({"csrf": boat.form_key} if boat else {})}
    return client.post(url, data=form, headers={"Origin": ORIGIN}, follow_redirects=False)


def _value(page: str, name: str) -> str:
    return html.unescape(re.search(rf'name="{name}" value="([^"]*)"', page).group(1))


def _pages(boat, client, note, report, pid) -> dict[str, str]:
    """Every page that shows the stored text: the reads, the armed renders, and the hosted tap
    the promote's step-up leads to, before and after its first press."""
    pages = {}
    for path in ("/", "/?q=title", f"/items/{note.id}", f"/items/{note.id}?full=1",
                 f"/items/{report.id}", "/pending", f"/pending/{pid}"):
        r = client.get(path)
        assert r.status_code == 200, path
        pages[path] = r.text
    armed = post(client, f"/pending/{pid}", {"step": "arm"}, boat=boat)
    pages["pending armed"] = armed.text
    first = post(client, f"/items/{note.id}/promote", {"version": "1"}, boat=boat)
    pages["promote armed"] = first.text
    step = post(client, f"/items/{note.id}/promote",
                {"version": "1", "arm": _value(first.text, "arm")}, boat=boat)
    assert step.status_code == 303 and step.headers["location"].startswith("/tap/")
    pages["tap"] = client.get(step.headers["location"]).text
    pages["tap armed"] = post(client, step.headers["location"], {"step": "arm"}).text
    return pages


@pytest.mark.parametrize("hostile", [BIDI, FORMAT, HIDDEN], ids=["bidi", "format", "ignorable"])
def test_every_lifeboat_page_draws_the_class_as_escapes(tmp_path, hostile):
    boat, client, note, report, pid = _box(tmp_path, hostile)
    pages = _pages(boat, client, note, report, pid)
    for label, page in pages.items():
        assert not RAW.search(page), label
    title = note.content["auto_title"]
    assert RAW.search(title)  # stored as written
    shown = drawn(title)
    assert re.search(rf"<h1[^>]*>{re.escape(shown)}</h1>", pages[f"/items/{note.id}"])
    assert f'title="{shown}">{shown}</span>' in pages["/"]
    assert f"<code>#{drawn(f'tag {hostile}')}</code>" in pages[f"/items/{note.id}"]
    assert f"{drawn(hostile)} body</pre>" in pages[f"/items/{note.id}"]
    assert f"<code>{drawn(f'{hostile}.pdf')}</code>" in pages[f"/items/{report.id}"]
    assert f"<code>{drawn(f'bot {hostile}')}</code>" in pages[f"/items/{note.id}"]
    for label in (f"/pending/{pid}", "pending armed"):
        page = pages[label]
        assert f"“{drawn(f'{hostile} reason')}”" in page, label
        assert f"agent:{drawn(f'watcher {hostile}')}" in page, label
        assert drawn(f"acme {hostile}") in page and drawn(f"notes {hostile}") in page, label
    for label in ("tap", "tap armed"):  # the heading names the item and its place
        heading = re.search(r"<h1[^>]*>(.*?)</h1>", pages[label]).group(1)
        assert shown in heading and drawn(f"notes {hostile}") in heading, label
        assert f"<td>{shown}</td>" in pages[label], label


def _tap_pages(c, ref: str, steps: list[str]) -> tuple[str, list[str]]:
    """The command line's own tap for `ref`, on its loopback server: the page as first served and
    after each press, as a browser would see them."""
    seen: list[str] = []
    browser: list[threading.Thread] = []

    def person(url):
        def run():
            seen.append(urllib.request.urlopen(url, timeout=10).read().decode())
            origin = url.split("/tap/")[0]
            for step in steps:
                req = urllib.request.Request(url, data=f"step={step}".encode(),
                                             headers={"Origin": origin})
                seen.append(urllib.request.urlopen(req, timeout=10).read().decode())
        browser.append(threading.Thread(target=run, daemon=True))
        browser[0].start()
        return True

    act = build_act(c, ref, token=c.require_token())
    outcome = Presence(c).require(act, timeout=10, opener=person)
    browser[0].join(10)  # the last answer was sent before the server closed; let it be read
    return outcome, seen


@pytest.mark.parametrize("hostile", [BIDI, FORMAT, HIDDEN], ids=["bidi", "format", "ignorable"])
def test_the_command_lines_tap_draws_the_class_as_escapes(tmp_path, hostile):
    boat, _, note, _, pid = _box(tmp_path, hostile)
    outcome, seen = _tap_pages(boat.c, note.id, ["arm", "confirm"])
    assert outcome == "approved" and len(seen) == 3
    shown = drawn(note.content["auto_title"])
    for page in seen:
        assert not RAW.search(page)
    for page in seen[:2]:
        heading = re.search(r"<h1[^>]*>(.*?)</h1>", page).group(1)
        assert shown in heading and drawn(f"notes {hostile}") in heading
        assert f"<td>{shown}</td>" in page
    outcome, seen = _tap_pages(boat.c, pid, ["arm", "deny"])
    assert outcome == "denied" and len(seen) == 3
    for page in seen:
        assert not RAW.search(page)
    for page in seen[:2]:
        assert f"“{drawn(f'{hostile} reason')}”" in page
        assert f"agent:{drawn(f'watcher {hostile}')}" in page
        assert drawn(f"acme {hostile}") in re.search(r"<h1[^>]*>(.*?)</h1>", page).group(1)


def _html_escaping_alone(monkeypatch):
    """Draw with HTML escaping alone (on the lifeboat, a surrogate as U+FFFD): what ordinary text
    must look like, byte for byte."""
    monkeypatch.setattr(web._TEMPLATES.env, "finalize",
                        lambda v: type(v)(replaced(v)) if isinstance(v, str) else v)
    monkeypatch.setattr(presence, "_e",
                        lambda v: html.escape("" if v is None else str(v), quote=True))


def _unclocked(page: str) -> str:
    return re.sub(r'<p class="print-footer">[^<]*</p>', "", page)


def test_ordinary_text_and_the_four_kept_characters_are_drawn_byte_for_byte(tmp_path, monkeypatch):
    boat, client, note, report, pid = _box(tmp_path, WORDS)
    step = post(client, f"/items/{note.id}/promote", {"version": "1"}, boat=boat)
    step = post(client, f"/items/{note.id}/promote",
                {"version": "1", "arm": _value(step.text, "arm")}, boat=boat)
    tap = step.headers["location"]
    paths = ("/", "/?q=title", f"/items/{note.id}", f"/items/{report.id}", "/pending",
             f"/pending/{pid}", tap, "/nope")
    now = {p: _unclocked(client.get(p).text) for p in paths}
    acts = [build_act(boat.c, ref, token=boat.c.require_token()) for ref in (note.id, pid)]
    taps = [Tap(act, container=boat.c.home.name, host="127.0.0.1:1") for act in acts]
    pages = [t.page(armed=armed) for t in taps for armed in (False, True)]
    assert WORDS in now[f"/items/{note.id}"] and WORDS in now[tap] and WORDS in pages[0]
    _html_escaping_alone(monkeypatch)
    for p in paths:
        assert _unclocked(client.get(p).text) == now[p], p
    assert [t.page(armed=armed) for t in taps for armed in (False, True)] == pages


@pytest.mark.parametrize("hostile", [BIDI, FORMAT, HIDDEN], ids=["bidi", "format", "ignorable"])
def test_links_and_forms_still_lead_and_submit_what_they_did(tmp_path, hostile):
    boat, client, note, report, pid = _box(tmp_path, hostile)
    # The search box gives back what was asked, character for character.
    asked = f"title {hostile}"
    page = client.get("/", params={"q": asked}).text
    assert _value(page, "q") == asked
    assert _value(client.get("/", params={"q": _value(page, "q")}).text, "q") == asked
    # Every link on the pages that show the text leads to a page.
    for path in ("/", f"/items/{note.id}", f"/items/{report.id}", f"/pending/{pid}"):
        page = client.get(path).text
        for href in set(re.findall(r'href="(/[^"]*)"', page)):
            if href.startswith("/static/"):
                continue
            assert client.get(html.unescape(href)).status_code == 200, (path, href)
        assert f'href="/items/{note.id}"' in client.get("/").text
    # The scheme switch returns to the page it was pressed on.
    page = client.get(f"/items/{note.id}").text
    back = post(client, "/prefs", {"scheme": "light", "return": _value(page, "return")},
                boat=boat)
    assert back.headers["location"] == f"/items/{note.id}"
    # The promote's two presses, with the values scraped from the page, reach its step-up.
    first = post(client, f"/items/{note.id}/promote", {"version": _value(page, "version")},
                 boat=boat)
    assert re.search(rf'action="/items/{note.id}/promote"', first.text)
    second = post(client, f"/items/{note.id}/promote",
                  {"version": _value(first.text, "version"), "arm": _value(first.text, "arm")},
                  boat=boat)
    assert second.headers["location"].startswith("/tap/")
    # The proposal's two presses, likewise, land the move.
    page = client.get(f"/pending/{pid}").text
    assert f'action="/pending/{pid}"' in page
    armed = post(client, f"/pending/{pid}", {"step": "arm"}, boat=boat)
    done = post(client, f"/pending/{pid}", {"step": "confirm", "arm": _value(armed.text, "arm"),
                                            "mode": _value(armed.text, "mode")}, boat=boat)
    assert done.headers["location"] == f"/pending/{pid}"
    assert boat.c.backend.get_proposal(pid)["status"] != "open"


#: Where a page leads or what it sends: every link, form action, htmx request and form value.
SENT = re.compile(r'(?:href|action|hx-get|hx-post|value)="([^"]*)"')


@pytest.mark.parametrize("hostile", [BIDI, FORMAT, HIDDEN], ids=["bidi", "format", "ignorable"])
def test_every_link_and_form_value_is_what_html_escaping_alone_writes(tmp_path, hostile,
                                                                      monkeypatch):
    boat, client, note, report, pid = _box(tmp_path, hostile)
    asked = {"q": f"title {hostile}"}
    pages = [("/", asked), (f"/items/{note.id}", None), (f"/items/{report.id}", None),
             ("/pending", None), (f"/pending/{pid}", None)]

    def sent() -> list[list[str]]:
        return [SENT.findall(client.get(path, params=params).text) for path, params in pages]

    now = sent()
    assert any(RAW.search(v) for v in now[0])  # the search box's value, as asked
    with monkeypatch.context() as m:
        _html_escaping_alone(m)
        assert sent() == now


@pytest.mark.parametrize("hostile", [BIDI, FORMAT, HIDDEN], ids=["bidi", "format", "ignorable"])
def test_the_window_poll_asks_for_the_path_it_was_given(hostile):
    # The poll's own path comes from the request, so it can hold anything a request sent; the
    # line it shows is drawn with escapes, the path it asks for again is the one it was given.
    pid = f"p{hostile}"
    section = web._TEMPLATES.env.get_template("_window.html").render(pid=pid,
                                                                      window_text=f"open {hostile}")
    asks = re.search(r'hx-get="([^"]*)"', section).group(1)
    assert RAW.search(asks)
    assert asks == html.escape(f"/pending/{pid}/window", quote=True)
    assert f'<p class="mono">{drawn(f"open {hostile}")}</p>' in section
