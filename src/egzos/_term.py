# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""Text for a terminal: stored content is data, and a terminal treats some characters as commands.

Anything an agent wrote (a title, a body, a scope it probed) can reach the owner's terminal through
`ls`, `find`, `fetch` or an error line. Control characters there are not text: an escape sequence
can rewrite what is on screen or reach the clipboard, bidi controls can reorder a line, and an
invisible character can carry words no reader sees. So every character of one class (`_UNSAFE`)
is shown as its escape, visible and inert, on the command line, the MCP door and its log lines, and
in every value the presence page and the lifeboat's pages draw; a link, a form action and a form
value on those pages keep their characters, so each leads and submits what it did. Newline and tab
stay: bodies have lines.
"""

from __future__ import annotations

import json
import re

_SURROGATE = re.compile("[\ud800-\udfff]")
# The one class of characters each of those surfaces writes as its escape: every control (Cc),
# format (Cf), line separator (Zl) and paragraph separator (Zp) character of every Unicode version a
# supported Python carries, every character with the Default_Ignorable_Code_Point property, and the
# surrogates. Four characters are kept as themselves: the zero-width non-joiner and joiner (U+200C,
# U+200D), which Persian and other Arabic-script text, Indic scripts and emoji sequences need, and
# the text and emoji presentation selectors (U+FE0E, U+FE0F). Python carries no table for the
# property, so its ranges are written out (DerivedCoreProperties.txt, Unicode 16): the ranges it
# reserves for ignorable characters are covered whole, and a character it makes ignorable outside
# them needs a line here unless it is a format character, which Cf already takes. Tab and newline
# are not in the class: each caller decides how to write those two.
_UNSAFE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2"
    "\u115f\u1160\u17b4\u17b5\u180b-\u180f\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f\u3164"
    "\ufe00-\ufe0d\ufeff\uffa0\ufff0-\ufffb\ud800-\udfff"
    "\U000110bd\U000110cd\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]"
)


def _escape(match: re.Match[str]) -> str:
    code = ord(match.group(0))
    if code < 0x100:
        return f"\\x{code:02x}"
    return f"\\u{code:04x}" if code <= 0xFFFF else f"\\U{code:08x}"


def _json_escape(match: re.Match[str]) -> str:
    code = ord(match.group(0))
    if code > 0xFFFF:  # JSON spells a character beyond the BMP as its UTF-16 pair
        code -= 0x10000
        return f"\\u{0xD800 + (code >> 10):04x}\\u{0xDC00 + (code & 0x3FF):04x}"
    return f"\\u{code:04x}"


def safe(text: str, *, json: bool = False) -> str:
    """`text` with every character of the class shown as its escape; tab and newline stay. With
    `json` the escape is the JSON form, so serialised JSON stays valid and reads back to the same
    values (json.dumps already escapes C0, tab and newline among them, inside a string)."""
    return _UNSAFE.sub(_json_escape if json else _escape, text)


def json_text(value: object, **options: object) -> str:
    """`value` as JSON text in which printable text keeps its characters and every character of
    the class is written as its JSON escape: the text always encodes as UTF-8 and no such character
    reaches a reader raw. Outside a string the text is ASCII, so each sits inside
    a JSON string, where the escape is valid and reads back to the same value."""
    return json_escaped(json.dumps(value, ensure_ascii=False, **options))  # type: ignore[arg-type]


def json_escaped(text: str) -> str:
    """JSON `text`, already written, with the characters `json_text` escapes written as their
    escapes. Outside its strings, JSON as `json.dumps` and the MCP SDK write it holds only printable
    ASCII, space and newline, so this changes only what sits inside strings, and the text parses to
    exactly the same value. Text it returns holds none of
    those characters, so a second pass returns it unchanged."""
    return _UNSAFE.sub(_json_escape, text)


def inert(text: str) -> str:
    """`text` for a log line read in a terminal: every character `json_text` escapes is shown as
    its escape, as `safe` shows one, so text a caller sent cannot act on the terminal or hide in
    the line. Newline and tab stay: a traceback has lines."""
    return _UNSAFE.sub(_escape, text)


#: The longest scope reference a write takes, a node id or a path tail: at `POST /v1/items` and
#: `POST /v1/uploads`, and at the tools that mirror them.
REF_MAX = 1024
#: What a probe's entry carries in place of a name it does not keep (rest.md §4).
UNKEPT = "(name not kept)"


def traced(ref: object) -> str | None:
    """The `ref` a probe's `context.fetch` carries for the name a refused call gave: the name as
    given where it is text of 1 to `REF_MAX` characters holding no tab, no newline and no character
    `json_text` escapes; else `UNKEPT`. No name stays none. So the entry is bounded, whatever a
    caller sent."""
    if ref is None:
        return None
    if (isinstance(ref, str) and 0 < len(ref) <= REF_MAX and "\t" not in ref and "\n" not in ref
            and not _UNSAFE.search(ref)):
        return ref
    return UNKEPT


def replaced(text: str) -> str:
    """`text` with each surrogate code point replaced by U+FFFD, for a value a page draws as given
    because it is sent back or followed (a form value, a link)."""
    return _SURROGATE.sub("\ufffd", text)
