"""The adapter interface (spec section 5)."""

from __future__ import annotations

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Protocol

from kestrel_ingest.snapshot import BillSnapshot


@dataclass(frozen=True)
class Cursor:
    """An adapter's position, stored in ingest.cursors as JSON."""

    value: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RawRef:
    """One unit of work from changed_since: for WSLWS, one bill in one biennium."""

    source: str
    key: str  # '2025-26/1710'
    params: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class RawPart:
    """One HTTP payload, exactly as received."""

    name: str  # 'legislation', 'history', ...
    url: str
    fetched_at: datetime
    http_status: int
    media_type: str | None
    body: bytes

    @property
    def sha256(self) -> bytes:
        return hashlib.sha256(self.body).digest()


@dataclass(frozen=True)
class RawObject:
    """Everything fetch() downloaded for one RawRef. Each part gets its own raw_objects row."""

    ref: RawRef
    parts: tuple[RawPart, ...]

    def part(self, name: str) -> RawPart:
        for p in self.parts:
            if p.name == name:
                return p
        raise KeyError(name)


class SourceAdapter(Protocol):
    name: str  # 'wa-wslws', 'openstates', 'govinfo-billstatus'
    jurisdictions: list[str]

    def changed_since(self, cursor: Cursor) -> Iterator[RawRef]: ...
    def fetch(self, ref: RawRef) -> RawObject: ...
    def parse(self, raw: RawObject) -> list[BillSnapshot]: ...
