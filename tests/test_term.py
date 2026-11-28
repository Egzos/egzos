# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""Terminal output shows stored text as text: controls and invisible characters become visible
escapes, data stays intact."""

from __future__ import annotations

import json
import unicodedata

import pytest

from egzos._term import safe
from egzos.cli import main
from egzos.container import OWNER, Container


def test_controls_and_bidi_marks_become_visible_escapes():
    assert safe("a\x1b[31mb\x07c\x9bd\u202ee") == "a\\x1b[31mb\\x07c\\x9bd\\u202ee"
    assert safe("line one\n\tline two") == "line one\n\tline two"  # bodies keep their lines
    assert safe("plain · “quoted” → ok") == "plain · “quoted” → ok"  # printable Unicode is text


def test_the_json_form_stays_valid_json_and_round_trips():
    value = {"title": "x\x1b]52;c;e30=\x07\x9by\u2066z"}
    out = safe(json.dumps(value, ensure_ascii=False), json=True)
    assert "\x1b" not in out and "\x9b" not in out and "\u2066" not in out
    assert json.loads(out) == value


# -- the one class: invisible characters too, and four kept as themselves -----------------------
#: Bytes spelled in variation selectors, a Hangul filler, the combining grapheme joiner, a soft
#: hyphen, a word joiner and tag characters: none of them shows.
HIDDEN = ("note " + "".join(chr(0xFE00 + b) if b < 14 else chr(0xE0100 + b - 14) for b in b"hi\x03")
          + " ha\u3164n gra\u034fph so\u00adft wo\u2060rd ta\U000e0080\U000e0041g")
#: An emoji with its presentation selector, a keycap, a text-presentation heart, Persian with a
#: zero-width non-joiner and a family joined by zero-width joiners.
WORDS = "❤\ufe0f 1\ufe0f⃣ ❤\ufe0e می\u200cخواهم 👨\u200d👩\u200d👧"
KEPT = set("\u200c\u200d\ufe0e\ufe0f")
#: Unicode's Default_Ignorable_Code_Point property, as DerivedCoreProperties.txt lists it.
IGNORABLE = [(0x00AD, 0x00AD), (0x034F, 0x034F), (0x061C, 0x061C), (0x115F, 0x1160),
             (0x17B4, 0x17B5), (0x180B, 0x180F), (0x200B, 0x200F), (0x202A, 0x202E),
             (0x2060, 0x206F), (0x3164, 0x3164), (0xFE00, 0xFE0F), (0xFEFF, 0xFEFF),
             (0xFFA0, 0xFFA0), (0xFFF0, 0xFFF8), (0x1BCA0, 0x1BCA3), (0x1D173, 0x1D17A),
             (0xE0000, 0xE0FFF)]
#: What the command line may not print raw, from the character database and the list above, not
#: from the code: tab and newline aside, which bodies keep.
UNSEEN = ({chr(n) for n in range(0x110000)
           if unicodedata.category(chr(n)) in ("Cc", "Cf", "Zl", "Zp")}
          | {chr(n) for low, high in IGNORABLE for n in range(low, high + 1)}) - KEPT - set("\t\n")
#: Every one of them in one body, but U+0000, which is never stored.
EVERY = "every " + "".join(sorted(UNSEEN - {"\0"}))


def _spelled(ch: str) -> str:
    n = ord(ch)
    return f"\\x{n:02x}" if n < 0x100 else f"\\u{n:04x}" if n < 0x10000 else f"\\U{n:08x}"


def _escaped(text: str, *, as_json: bool) -> str:
    """`text` with each character of `UNSEEN` as the test spells its escape."""
    def one(ch: str) -> str:
        return json.dumps(ch)[1:-1] if as_json else _spelled(ch)
    return "".join(one(ch) if ch in UNSEEN else ch for ch in text)


def test_invisible_characters_become_escapes_and_the_four_kept_ones_stay():
    assert safe(HIDDEN) == _escaped(HIDDEN, as_json=False)
    assert safe(EVERY) == _escaped(EVERY, as_json=False)
    assert safe(WORDS) == WORDS and safe("\u200c\u200d\ufe0e\ufe0f") == "\u200c\u200d\ufe0e\ufe0f"
    value = {"t": HIDDEN + WORDS}
    out = safe(json.dumps(value, ensure_ascii=False), json=True)
    assert not UNSEEN & set(out) and json.loads(out) == value


@pytest.fixture
def at_home(tmp_path, monkeypatch, capsys):
    home = tmp_path / ".egzos"
    monkeypatch.setenv("EGZOS_HOME", str(home))
    monkeypatch.delenv("EGZOS_TOKEN", raising=False)
    assert main(["init"]) == 0
    c = Container(home)
    owner, kw = c.require_token(), {"actor": OWNER, "principal": "interactive"}
    project = c.nodes.create("project", "p", c.nodes.user_root(), token=owner, **kw)
    for scope in (None, project):
        c.store.add(body=f"{HIDDEN} {WORDS} title\n{WORDS}\tbody\n{HIDDEN}", tags=[HIDDEN, WORDS],
                    scope=scope, token=owner, **kw)
    c.store.add(body=f"{EVERY}\n{EVERY}{WORDS}", scope=project, token=owner, **kw)
    capsys.readouterr()


def _run(argv, capsys):
    main(argv)
    out = capsys.readouterr()
    return out.out, out.err


@pytest.mark.parametrize("argv", [["ls", "--inbox"], ["find", "note"], ["fetch", "p"],
                                  ["no" + EVERY + WORDS]], ids=["ls", "find", "fetch", "usage"])
@pytest.mark.parametrize("as_json", [False, True], ids=["words", "json"])
def test_the_command_line_shows_each_invisible_character_as_its_escape_and_nothing_else_changes(
        at_home, capsys, monkeypatch, argv, as_json):
    argv = ["--json", *argv] if as_json else argv
    shown = _run(argv, capsys)
    monkeypatch.setattr("egzos.cli.safe", lambda text, json=False: text)
    raw = _run(argv, capsys)
    assert any(UNSEEN & set(part) for part in raw)  # the stored text reached the output
    for got, held in zip(shown, raw, strict=True):
        assert not UNSEEN & set(got)
        assert got == _escaped(held, as_json=as_json)  # WORDS, tabs and newlines byte for byte
        # The four kept characters stay as themselves (a usage error's own words quote the name).
        assert KEPT <= set(got) or not held or argv[-1].startswith("no")
        if as_json and held:
            assert json.loads(got) == json.loads(held)


def test_a_body_holding_every_barred_character_prints_none_raw_with_json_and_reads_back(
        at_home, capsys):
    out, _ = _run(["--json", "fetch", "p"], capsys)
    assert not UNSEEN & set(out) and KEPT <= set(out)
    bodies = [held["item"]["content"]["body"] for held in json.loads(out)["items"]]
    assert f"{EVERY}\n{EVERY}{WORDS}" in bodies
