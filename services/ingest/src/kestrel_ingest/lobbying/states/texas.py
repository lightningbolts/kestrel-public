"""Texas Ethics Commission lobby registrations: one xlsx per year, client by lobbyist, with the
pay as a range code. The ranges of each year's codes are read from the Commission's lobby page, so
no year or amount is written here. A range stays a range (compensation_low and _high) and
`compensation` stays empty, even for the few exact amounts, so no total is made of a handful of
rows. The file's address and phone columns are not read. The itemized activity zip is closed by
robots.txt and is never requested."""

from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from typing import Any
from xml.etree import ElementTree

from kestrel_ingest.lobbying.states import files
from kestrel_ingest.lobbying.states.base import Fetcher, Report, Slice, SourceError, digest_of

HOST = "https://www.ethics.texas.gov"
CODES_URL = f"{HOST}/data-reports/lobby/"
VERSION = "tx-1"
COLUMNS = ("Client Name", "FilerID", "Lobby Name", "Start", "Stop", "Amount")

Band = tuple[Decimal, Decimal | None]


def file_url(year: str) -> str:
    return f"{HOST}/data/search/lobby/{year}/{year}LobbyGroupByClient.xlsx"


def _text(value: Any) -> str:
    return " ".join(str(value or "").split())


def band(words: str) -> Band | None:
    """'$0', 'Less than $22,890', '$22,890 – $57,219.99', '$1,144,330 or more'."""
    amounts = [Decimal(a.replace(",", "")) for a in re.findall(r"\$\s*([\d,]+(?:\.\d+)?)", words)]
    if not amounts:
        return None
    if words.lower().startswith("less than"):
        return Decimal(0), amounts[0] - Decimal("0.01")
    if "or more" in words.lower():
        return amounts[0], None
    return amounts[0], amounts[-1]


def codes(page: str) -> dict[str, dict[str, Band]]:
    """Year to code to range, from the lobby page's one table per registration year."""
    out: dict[str, dict[str, Band]] = {}
    year = None
    heading_or_row = r'class="accordion-title"[^>]*>\s*<span>(.*?)</span>|<tr[^>]*>(.*?)</tr>'
    for m in re.finditer(heading_or_row, page, re.S):
        if m[1] is not None:
            # A table under any other heading belongs to no year.
            year = m[1].strip() if re.fullmatch(r"\s*\d{4}\s*", m[1]) else None
            continue
        found_cells = re.findall(r"<td[^>]*>(.*?)</td>", m[2], re.S)
        cells = [_text(re.sub(r"<[^>]+>|&nbsp;", " ", c)) for c in found_cells]
        if year and len(cells) == 2 and cells[0].startswith("LOBBCOMP"):
            found = band(cells[1].replace("&#8211;", "-").replace("&ndash;", "-"))
            if found:
                out.setdefault(year, {})[cells[0]] = found
    return out


_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"


def rows(body: bytes, columns: tuple[str, ...] = COLUMNS) -> list[dict[str, str]]:
    """The first sheet's rows by header name, only the columns used. The zip's checksums catch a cut
    file. The sheet numbers its rows and may state its last one, so a missing row is caught too."""
    try:
        book = zipfile.ZipFile(io.BytesIO(body))
        shared: list[str] = []
        if "xl/sharedStrings.xml" in book.namelist():
            for item in ElementTree.fromstring(book.read("xl/sharedStrings.xml")):
                shared.append("".join(t.text or "" for t in item.iter(f"{_NS}t")))
        sheet = ElementTree.fromstring(book.read("xl/worksheets/sheet1.xml"))
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as err:
        raise SourceError(f"not the expected workbook: {err}") from err
    numbers = [int(row.get("r") or 0) for row in sheet.iter(f"{_NS}row")]
    size = sheet.find(f"{_NS}dimension")
    stated = re.search(r":[A-Z]+(\d+)$", str(size.get("ref"))) if size is not None else None
    last = int(stated[1]) if stated else len(numbers)
    if numbers != list(range(1, last + 1)):
        raise SourceError(f"rows are missing: {len(numbers)} of {max([last, *numbers])}")
    header: dict[str, str] | None = None
    out = []
    for row in sheet.iter(f"{_NS}row"):
        cells: dict[str, str] = {}
        for c in row.findall(f"{_NS}c"):
            column = str(c.get("r")).rstrip("0123456789")
            if header is not None and column not in header:
                continue
            value = c.find(f"{_NS}v")
            if c.get("t") == "inlineStr":
                cells[column] = "".join(t.text or "" for t in c.iter(f"{_NS}t"))
            elif value is not None and value.text is not None:
                cells[column] = shared[int(value.text)] if c.get("t") == "s" else value.text
        if header is None:
            header = {col: name for col, name in cells.items() if name in columns}
            if set(header.values()) != set(columns):
                raise SourceError(f"columns changed: {sorted(cells.values())}")
            continue
        out.append({header[col]: value for col, value in cells.items()})
    return out


def _day(value: str) -> date | None:
    try:
        return datetime.strptime(value.strip(), "%m/%d/%Y").date()
    except ValueError:
        return None


def pay(code: str, bands: dict[str, Band]) -> Band | None:
    if code in bands:
        return bands[code]
    try:
        exact = Decimal(code.replace(",", ""))
    except InvalidOperation:
        return None
    return (exact, exact) if exact.is_finite() and exact >= 0 else None


@dataclass
class Texas:
    abbr: str = "tx"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:tx/government"
    source: str = "tx-tec-lobby"
    _codes: tuple[int, dict[str, dict[str, Band]]] | None = None

    def slices(self, floor: int, today: date) -> list[str]:
        # Next year's list appears before it starts; a year with no file answers 404.
        return [str(y) for y in range(floor, today.year + 2)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def filing(self, source_key: str) -> str:
        """One lobbyist's list for the year: a client's name or start date is part of the key."""
        return ":".join(source_key.split(":")[:3])

    def _table(self, fetch: Fetcher) -> dict[str, dict[str, Band]]:
        if self._codes is None or self._codes[0] != fetch.run.id:
            table = codes(fetch.get(CODES_URL).body.decode("utf-8", "replace"))
            if not table:
                raise SourceError("no compensation code table on the lobby page")
            self._codes = (fetch.run.id, table)
        return self._codes[1]

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        # The page keeps only the newest years' tables: a year that has left it keeps the ranges
        # this loader last read for it.
        bands = self._table(fetch).get(slice_id) or {
            code: (Decimal(low), None if high is None else Decimal(high))
            for code, (low, high) in last.get("bands", {}).items()
        }
        kept = {c: [str(lo), None if hi is None else str(hi)] for c, (lo, hi) in bands.items()}
        table = digest_of(VERSION, json.dumps(kept, sort_keys=True))
        # A changed table rereads the file even when the file has not moved.
        known = last if last.get("table") == table else {}
        got = files.read(fetch, file_url(slice_id), known, ok=(200, 404))
        if got.status != 200:
            if got.status == 404:
                fetch.run.counts["files_missing"] += 1
            return None
        return Slice(
            digest_of(table, got.body),
            {"table": table, "bands": kept, **files.validators(got)},
            lambda: self._build(slice_id, got.body, got.raw_id, bands, fetch),
        )

    def _build(
        self, slice_id: str, body: bytes, raw_id: int, bands: dict[str, Band], fetch: Fetcher
    ) -> list[Report]:
        first, final = self.period(slice_id)
        out: dict[str, Report] = {}
        for row in rows(body):
            client = _text(row.get("Client Name"))
            filer, name = _text(row.get("FilerID")), _text(row.get("Lobby Name"))
            if not client or not filer or not name:
                fetch.run.counts["rows_without_names"] += 1
                continue
            start = min(max(_day(row.get("Start", "")) or first, first), final)
            stop = max(min(_day(row.get("Stop", "")) or final, final), start)
            code = _text(row.get("Amount"))
            found = pay(code, bands)
            if code and found is None:
                fetch.run.counts["unknown_pay_codes"] += 1
            who = hashlib.sha256(client.lower().encode()).hexdigest()[:16]
            key = f"tx:{slice_id}:{filer}:{who}:{start.isoformat()}"
            rep = out.get(key)
            if rep is None:
                low, high = found or (None, None)
                out[key] = Report(
                    key, filer, name, client, start, stop, file_url(slice_id),
                    compensation_low=low, compensation_high=high, raw_id=raw_id,
                )  # fmt: skip
                continue
            # Listed twice for one start: the widest range, never a sum.
            rep.period_end = max(rep.period_end, stop)
            if found:
                low, high = found
                if rep.compensation_low is None:
                    rep.compensation_low, rep.compensation_high = low, high
                else:
                    rep.compensation_low = min(rep.compensation_low, low)
                    rep.compensation_high = (
                        None if high is None or rep.compensation_high is None
                        else max(rep.compensation_high, high)
                    )  # fmt: skip
        return list(out.values())
