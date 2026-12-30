"""The recorded Maryland fixtures (tests/fixtures/md_mgaleg), served the way the source serves
them. Recorded once (`kestrel_ingest.adapters.md_mgaleg.record`); no test calls the source."""

from __future__ import annotations

import gzip
import json
import lzma
from dataclasses import dataclass, field
from datetime import date
from functools import cache
from pathlib import Path
from typing import Any

from kestrel_ingest.adapters.md_mgaleg import endpoints
from kestrel_ingest.adapters.md_mgaleg.history import Row, parse_history, vote_links
from kestrel_ingest.http import Response

from fast.kit import Recorded, ReplayHttp

MD_FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "md_mgaleg"
CODE = "2026RS"
SAMPLE = (
    "HB0001",
    "SB0002",
    "HB0007",
    "HB0014",
    "HB0107",
    "HB0862",
    "HB0344",
    "HB0039",
    "HB0390",
    "SB0001",
    "HJ0005",
    "HS0002",
    "SJ0005",
)


def unpack(rel: str) -> bytes:
    data = (MD_FIXTURES / rel).read_bytes()
    if rel.endswith(".xz"):
        return lzma.decompress(data)
    if rel.endswith(".gz"):
        return gzip.decompress(data)
    return data


@cache
def manifest() -> dict[str, dict[str, Any]]:
    return json.loads((MD_FIXTURES / "manifest.json").read_text())  # type: ignore[no-any-return]


@cache
def full_master() -> list[dict[str, Any]]:
    return json.loads(unpack(f"{CODE}/legislation.json.xz"))  # type: ignore[no-any-return]


def master(numbers: tuple[str, ...] = SAMPLE) -> list[dict[str, Any]]:
    """The recorded master list cut down to these bills, in the source's order."""
    wanted = set(numbers)
    return [r for r in full_master() if r["BillNumber"] in wanted]


def page(number: str) -> bytes:
    return unpack(f"{CODE}/{number}/details.html.gz")


def rows(number: str) -> list[Row]:
    return parse_history(page(number))


def vote_pdf(href: str) -> bytes:
    return unpack(href.lstrip("/") + ".xz")


def sheets_of(number: str) -> dict[str, bytes]:
    return {href: vote_pdf(href) for href in vote_links(rows(number))}


def cut_page(number: str, before: date) -> bytes:
    """The recorded page with every history row dated on or after `before` taken out: the bill
    as it stood the day before."""
    html = page(number).decode()
    start = html.index('id="detailsHistory"')
    body_at = html.index("<tbody", start)
    end = html.index("</tbody>", body_at)
    head, table, tail = html[:body_at], html[body_at:end], html[end:]
    pieces = table.split("<tr")
    kept = [pieces[0]]
    for piece in pieces[1:]:
        cells = parse_history(
            ('<table id="detailsHistory"><tbody><tr' + piece + "</tbody></table>").encode()
        )
        if cells and cells[0].calendar_on is not None and cells[0].calendar_on >= before:
            continue
        kept.append(piece)
    return (head + "<tr".join(kept) + tail).encode()


def master_url(code: str = CODE) -> str:
    return endpoints.legislation_json(code)


@dataclass
class MarylandHttp(ReplayHttp):
    """ReplayHttp with the floor page's POST change check."""

    checks: dict[str, Any] = field(default_factory=dict)  # chamber -> JSON answer
    posts: list[tuple[str, bytes]] = field(default_factory=list)

    def post(self, url: str, body: bytes, content_type: str, **_: Any) -> Response:
        self.posts.append((url, body))
        chamber = json.loads(body)["id"]
        if url != endpoints.check_proceedings() or chamber not in self.checks:
            raise AssertionError(f"no recorded POST answer for {url} {body!r}")
        answer = json.dumps(self.checks[chamber]).encode()
        return Response(url, 200, "application/json", answer, None, None)


def recorded_checks() -> dict[str, Any]:
    return {c: json.loads(unpack(f"floor/check-{c}.json")) for c in endpoints.CHAMBERS}


def source(
    numbers: tuple[str, ...] = SAMPLE,
    *,
    pages: dict[str, bytes] | None = None,
    records: list[dict[str, Any]] | None = None,
    etag: str | None = '"list-1"',
    proceedings: dict[str, Recorded] | None = None,
    checks: dict[str, Any] | None = None,
) -> MarylandHttp:
    """The source as recorded, for these bills: the master list, each page, each roll call."""
    body = json.dumps(records if records is not None else master(numbers)).encode()
    routes = {master_url(): Recorded(body, etag=etag)}
    for n in numbers:
        html = (pages or {}).get(n) or page(n)
        routes[endpoints.details(n, CODE)] = Recorded(html, "text/html")
        for href in vote_links(parse_history(html)):
            routes[endpoints.absolute(href)] = Recorded(vote_pdf(href), "application/pdf")
    for chamber in endpoints.CHAMBERS:
        routes[endpoints.proceedings(chamber)] = (proceedings or {}).get(chamber) or Recorded(
            b"", "text/html", status=500
        )
    return MarylandHttp(routes, checks=checks if checks is not None else recorded_checks())
