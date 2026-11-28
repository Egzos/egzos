# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""Text for a terminal: stored content is data, and a terminal treats some characters as commands.

Anything an agent wrote (a title, a body, a scope it probed) can reach the owner's terminal through
`ls`, `find`, `fetch` or an error line. Control characters there are not text: an escape sequence
can rewrite what is on screen or reach the clipboard, and bidi controls can reorder a line. So
every character that is not printable text is shown as its escape, visible and inert. Newline and
tab stay: bodies have lines.
"""

from __future__ import annotations

import json
import re

# C0 controls except tab and newline, DEL, C1 controls, the bidi / directional formatting marks,
# and surrogate code points, which no terminal or encoder takes. Written as escapes, never as the
# characters themselves.
_UNSAFE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069\ud800-\udfff]"
)
_SURROGATE = re.compile("[\ud800-\udfff]")
# What JSON text writes as its escape: every control (Cc), format (Cf), line separator (Zl) and
# paragraph separator (Zp) character of every Unicode version a supported Python carries, and the
# surrogates, but the zero-width non-joiner and joiner (U+200C, U+200D), which ordinary writing and
# emoji sequences need. Tab and newline are left to json.dumps, which escapes them inside a string
# and may lay out with a newline outside one.
_JSON_UNSAFE = re.compile(
    "[\x00-\x08\x0b-\x1f\x7f-\x9f\xad\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891\u08e2\u180e"
    "\u200b\u200e\u200f\u2028-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb\ud800-\udfff"
    "\U000110bd\U000110cd\U00013430-\U0001343f\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e007f]"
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
    """`text` with every non-printing control shown as its escape. With `json` the escape is the
    JSON form, so serialised JSON stays valid (json.dumps escapes C0; this adds C1 and bidi)."""
    return _UNSAFE.sub(_json_escape if json else _escape, text)


def json_text(value: object, **options: object) -> str:
    """`value` as JSON text in which printable text keeps its characters and every control, format,
    line or paragraph separator character but U+200C and U+200D, and every surrogate code point, is
    written as its escape, as the REST door's JSON writes it: the text always encodes as UTF-8 and
    no such character reaches a reader raw. Outside a string the text is ASCII, so each sits inside
    a JSON string, where the escape is valid and reads back to the same value."""
    return json_escaped(json.dumps(value, ensure_ascii=False, **options))  # type: ignore[arg-type]


def json_escaped(text: str) -> str:
    """JSON `text`, already written, with the characters `json_text` escapes written as their
    escapes. Outside its strings, JSON as `json.dumps` and the MCP SDK write it holds only printable
    ASCII, space and newline, so this changes only what sits inside strings, and the text parses to
    exactly the same value. Text it returns holds none of
    those characters, so a second pass returns it unchanged."""
    return _JSON_UNSAFE.sub(_json_escape, text)


def inert(text: str) -> str:
    """`text` for a log line read in a terminal: every character `json_text` escapes is shown as
    its escape, as `safe` shows one, so text a caller sent cannot act on the terminal or hide in
    the line. Newline and tab stay: a traceback has lines."""
    return _JSON_UNSAFE.sub(_escape, text)


def replaced(text: str) -> str:
    """`text` with each surrogate code point replaced by U+FFFD, for a surface that draws text
    rather than escaping it."""
    return _SURROGATE.sub("\ufffd", text)
