"""The interface every state code adapter implements (K-651, decision 0660).

Adding a state must touch only `statutes/states/<xx>.py`, its fixtures, and its test. A module
defines one `CODE` object (a `StateCode`) and the registry below finds it by importing every
module in this package. The loader asks the code for a plan (the files to fetch), parses each
raw payload into tree nodes and sections, and finds the cites a bill section names.

A fetch unit is usually a GET of a file. A source whose page loads its text by POST (the West
Virginia Code does) names the method, body, and headers on the unit, so the same loader and the
same R2/`ingest.raw_objects` path carry it; the URL is the unit's identity and may repeat the
POST body's fields so two units are never confused in the raw store.
"""

from __future__ import annotations

import importlib
import pkgutil
from dataclasses import dataclass, field
from functools import lru_cache
from typing import Any, Protocol, cast
from urllib.parse import urlsplit

from kestrel_ingest.statutes.wa_rcw import Section


@dataclass(frozen=True)
class FetchUnit:
    """One file or API answer to fetch before parsing it.

    `kind` tells the adapter's `parse` which parser to use ("chapter", "articles", "article",
    ...). `stamp` is the source's own change marker when it publishes one (a sitemap lastmod,
    a listing date); the loader skips a whole chapter whose stored stamp still matches. The
    `url` is the raw object's identity. A POST unit keeps its form fields in the query string
    as well as the body so two answers from one endpoint have two raw rows.
    """

    url: str
    kind: str
    method: str = "GET"
    body: bytes | None = None
    headers: tuple[tuple[str, str], ...] = ()
    stamp: str | None = None
    group: str | None = None  # the chapter or article the unit belongs to
    sort: int = 0
    # The structural parents a chapter's page does not carry itself (a title, from a listing the
    # plan already reads). A parser writes them before the chapter so every chapter has a title
    # parent, and the title is a root (K-671).
    ancestors: tuple[StateNode, ...] = ()

    @property
    def host(self) -> str:
        return urlsplit(self.url).hostname or ""

    @property
    def request_headers(self) -> dict[str, str]:
        return dict(self.headers)


@dataclass
class Parsed:
    """What one raw unit contributes to the tree and the code."""

    nodes: list[Any] = field(default_factory=list)
    sections: list[Section] = field(default_factory=list)


@dataclass(frozen=True)
class StateNode:
    """A title, chapter, article, or section of a state code, in the store's shape."""

    level: str
    cite: str
    parent_cite: str | None
    sort_key: str
    heading: str | None
    official_url: str
    depth: int


class StateCode(Protocol):
    """One jurisdiction's code, as the loader and the web registry need it."""

    jurisdiction_id: str
    abbr: str
    name: str
    short: str
    prefixes: tuple[str, ...]
    time_zone: str
    home_url: str
    source: str
    hosts: tuple[str, ...]

    def plan(self, client: object) -> list[FetchUnit]: ...

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed: ...

    def cites_in_text(self, text: str) -> set[str]: ...

    def reference_cites(self, body: str) -> set[str]: ...

    def path_slug(self, cite: str) -> str: ...

    # Optional: add a secret to the request only, never to the unit's `url` (the raw object's
    # identity). New York's Open Legislation key is added this way; the default is identity.
    def prepare(self, unit: FetchUnit) -> tuple[str, dict[str, str]]: ...


def prepare_unit(code: StateCode, unit: FetchUnit) -> tuple[str, dict[str, str]]:
    """The URL and headers to request for a unit, with an optional per-code prepare hook."""
    hook = getattr(code, "prepare", None)
    if hook is None:
        return unit.url, unit.request_headers
    return cast(tuple[str, dict[str, str]], hook(unit))


@lru_cache(maxsize=1)
def registry() -> dict[str, StateCode]:
    """Every state module's `CODE`, by abbreviation. The package auto-discovers them."""
    found: dict[str, StateCode] = {}
    for info in pkgutil.iter_modules(__path__):
        if info.name.startswith("_"):
            continue
        module = importlib.import_module(f"{__name__}.{info.name}")
        code = getattr(module, "CODE", None)
        if code is not None:
            found[code.abbr] = code
    return found


def get_state(abbr: str) -> StateCode | None:
    return registry().get(abbr.lower())
