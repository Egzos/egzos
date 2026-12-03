# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""
Auto-titling runs at write time for every item (v0.3 §3, v0.4 §16). Engines: BYO key, local
model, or DEGRADED — no model, metadata only, nothing breaks. The skeleton ships degraded;
`organize --backfill` retro-titles the moment an engine appears.
"""

from __future__ import annotations

from typing import Protocol

#: The longest title an engine writes here; a title's number (rest.md §4.4) is kept within it.
TITLE_KEEP = 80


class Titler(Protocol):
    name: str

    def title(self, *, body: str | None, filename: str | None, mime: str | None) -> str: ...


class DegradedTitler:
    name = "degraded"

    def title(self, *, body: str | None, filename: str | None, mime: str | None) -> str:
        if body:
            for line in body.splitlines():
                line = line.strip().lstrip("#-*> ").strip()
                if line:
                    return line[:TITLE_KEEP]
        if filename:
            return filename
        return f"untitled ({mime or 'text'})"
