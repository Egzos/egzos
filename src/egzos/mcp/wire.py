# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
What the MCP door writes, past the tools: each JSON-RPC message on its way out, and each log line.

The tools write their answers with `_term.json_text`. The SDK writes the rest of a message itself
(the envelope, an echoed id, a protocol error and its `data`). Each transport passes every message
it sends through `_term.json_escaped` at the last point before the wire, the same characters
escaped as a tool answer's: over stdio the line written to standard output, over `/mcp` the body
of a JSON answer. A message still parses to exactly the values it held, an id included, and a tool
answer, already escaped, is unchanged.

Log lines are written with `_term.inert`, so a name, a uri or a method a caller sent never reaches
an operator's terminal raw. Once a door is built, this holds for the message, traceback and stack
of every record the `mcp` and `egzos` loggers make through a logging call in the process, the MCP
door's and the rest of the core's alike: each is rewritten as it is made, so it reaches every
handler escaped, one added after the door was built among them, and `Inert` sits on the root
logger's handlers as well.
"""

from __future__ import annotations

import contextlib
import io
import logging
import os
import sys
from collections.abc import Iterator
from typing import Any

from starlette.types import Message, Send

from egzos._term import inert, json_escaped

#: The loggers whose lines are written with `inert`: the SDK's, and the core's own, the MCP door's
#: among them.
LOGGERS = ("mcp", "egzos")


class Inert(logging.Filter):
    """A handler filter: a record from `LOGGERS` is formatted once, its traceback included, and
    written with `inert`, its message on one line. The traceback is folded into the message, so a
    handler that renders one itself sees none to render, and a record that cannot be formatted is
    written as the repr of its parts, or in fixed words."""

    def filter(self, record: logging.LogRecord) -> bool:
        _made_inert(record)
        return True


def _made_inert(record: logging.LogRecord) -> logging.LogRecord:
    """`record`, if it is from `LOGGERS` and not yet written inert, rewritten in place."""
    if str(record.name).split(".")[0] not in LOGGERS or getattr(record, "egzos_inert", False):
        return record
    try:
        text = _written(record)
    except Exception:
        try:
            text = _line(repr((record.msg, record.args)))
        except Exception:
            text = "a log record that cannot be formatted"
    record.msg, record.args, record.egzos_inert = text, None, True
    record.exc_info = record.exc_text = record.stack_info = None
    return record


def _line(text: str) -> str:
    return inert(text).replace("\n", "\\n").replace("\t", "\\t")


def _written(record: logging.LogRecord) -> str:
    """The record's message on one line, then its traceback and stack with their own lines."""
    text = _line(record.getMessage())
    trace = record.exc_text
    if record.exc_info:
        trace = logging.Formatter().formatException(record.exc_info)
    for part in (trace, record.stack_info):
        if part:
            text += "\n" + inert(part)
    return text


def inert_logs() -> None:
    """Write the message, traceback and stack of every record of `LOGGERS` inert from here on,
    whichever handler it reaches: wrap the logging record factory once, so each such record is
    rewritten as it is made, and put `Inert` on every handler of the root logger, where the SDK
    installs its own."""
    made = logging.getLogRecordFactory()
    if not getattr(made, "egzos_inert", False):
        def factory(*args: Any, **kwargs: Any) -> logging.LogRecord:
            return _made_inert(made(*args, **kwargs))

        factory.egzos_inert = True  # type: ignore[attr-defined]
        logging.setLogRecordFactory(factory)
    for handler in logging.getLogger().handlers:
        if not any(isinstance(f, Inert) for f in handler.filters):
            handler.addFilter(Inert())


class _EscapedLines(io.TextIOBase):
    """The stdio wire: each line the SDK writes, escaped, then written on."""

    def __init__(self, wire: io.TextIOBase):
        self._wire = wire

    def write(self, text: str) -> int:
        self._wire.write(json_escaped(text))
        return len(text)

    def flush(self) -> None:
        if not self._wire.closed:  # a flush after the wire is closed, as at exit, has nothing to do
            self._wire.flush()


@contextlib.contextmanager
def stdio_wire() -> Iterator[io.TextIOBase]:
    """Standard output as the stdio wire, every line escaped. While it is held, file descriptor 1
    points at stderr, as the SDK's own stdio holds it, so a stray write cannot reach the wire."""
    try:
        sys.stdout.flush()
        wire_fd = os.dup(1)
    except (OSError, ValueError, AttributeError):
        yield _EscapedLines(sys.stdout)  # not a file descriptor: written in place
        return
    os.dup2(2, 1)
    wire = io.TextIOWrapper(os.fdopen(wire_fd, "wb", closefd=True), encoding="utf-8",
                            newline="\n", write_through=True)
    try:
        yield _EscapedLines(wire)
    finally:
        with contextlib.suppress(OSError, ValueError):
            wire.flush()
        os.dup2(wire_fd, 1)
        with contextlib.suppress(OSError, ValueError):
            wire.close()


def escaped_send(send: Send) -> Send:
    """`/mcp`'s ASGI `send`, every JSON answer's body escaped. The body is held until its last
    part, and its `content-length` is that of the escaped body. Any other answer, the SDK's bare
    `400`, `405`, `406` and `413` among them, is passed on as it is."""
    held: dict[str, Any] = {}
    parts: list[bytes] = []

    async def wrapped(message: Message) -> None:
        if message["type"] == "http.response.start":
            headers = dict(message.get("headers", []))
            if headers.get(b"content-type", b"").startswith(b"application/json"):
                held["start"] = message
                return
        elif message["type"] == "http.response.body" and "start" in held:
            parts.append(message.get("body", b""))
            if message.get("more_body", False):
                return
            body = json_escaped(b"".join(parts).decode("utf-8")).encode("utf-8")
            start = held.pop("start")
            parts.clear()
            headers = [(k, v) for k, v in start.get("headers", [])
                       if k.lower() != b"content-length"]
            await send({**start, "headers": [*headers, (b"content-length", b"%d" % len(body))]})
            await send({"type": "http.response.body", "body": body, "more_body": False})
            return
        await send(message)

    return wrapped
