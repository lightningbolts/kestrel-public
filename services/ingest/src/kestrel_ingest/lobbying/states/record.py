"""Record the state lobbying test fixtures once from the real sources (AGENTS.md rule 14).

    python -m kestrel_ingest.lobbying.states.record services/ingest/tests/fixtures/states \
        --co FY --co FY --il YEAR --tx YEAR --tx YEAR --oh YEAR --md YEAR --md YEAR --nv YEAR \\
        --ne YEAR --sd YEAR --tn YEAR --or YEAR --or YEAR --la YEAR

Each Socrata state is the runner's own requests, narrowed to a few filers and in small pages, so
the tests replay the real URLs. The Texas workbooks are cut to the listed clients' rows, with the
address and phone cells replaced, and the lobby page to its code tables. Everything is gzipped,
with `manifest.json` mapping each file to its URL.

Ohio's exports are cut to a few employers and its search page to its period list. Maryland's tables
are cut to their first page, its registrations to the employers on that page and a few others, and
its two pages to the list and links used. Nevada's lists are cut to a few lobbyists, with every
address, phone and email replaced. Oregon's lists are cut to a few filers, with each list's stated
length and sums made those of the rows kept, and its search page to its two lists of years.
Louisiana's list is cut to a few lobbyists, with every address and phone replaced. Nebraska's
reports are cut to whole pages; they hold no address. South Dakota's export is cut to a few
employers, with every column not listed replaced, and its page to its year list.
Tennessee's archive pages are cut to the recorded years' lines, with every address and contact
replaced, and its searches to the chosen lobbyists' lines.
"""

from __future__ import annotations

import argparse
import csv
import gzip
import io
import json
import re
import zipfile
from collections import Counter
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from xml.sax.saxutils import escape

import pypdf
from pypdf.generic import ContentStream

from kestrel_ingest.http import FIXTURE_RECORDING_USER_AGENT, PoliteClient
from kestrel_ingest.lobbying.states import (
    louisiana,
    maryland,
    nebraska,
    nevada,
    ohio,
    oregon,
    south_dakota,
    tennessee,
    texas,
)
from kestrel_ingest.lobbying.states.base import Fetched, Fetcher
from kestrel_ingest.lobbying.states.colorado import Colorado
from kestrel_ingest.lobbying.states.illinois import Illinois

PAGE = 100
# A firm, an employee the firm pays, an organization's own lobbyist, and one with expenditures.
CO_ONLY = (
    "(primarylobbyistid in('20235015284','20145020590','20235094209')"
    " or (primarylobbyistid='20225037115' and clientname in('BusPatrol','Suncor Energy')))"
    " and reportmonth in('February','August')"
)
CO_ONLY_EXPENSES = "primarylobbyistid in('20235094209') and reportmonth in('February','August')"
IL_ONLY = "ent_id in('2','10','9225','9725')"
TX_CLIENTS = 12
# The listed columns a Texas fixture keeps as they are; the others are replaced.
TX_KEPT = (*texas.COLUMNS, "Method Payment")


class Recorder:
    """A Fetcher that saves each answer as a fixture."""

    def __init__(self, out: Path) -> None:
        self.out = out
        self.client = PoliteClient(FIXTURE_RECORDING_USER_AGENT, timeout=180)
        self.manifest: dict[str, str] = {}

    def save(self, url: str, body: bytes) -> None:
        if url in self.manifest.values():  # a dataset's totals, asked again after its pages
            return
        name = f"{len(self.manifest):03d}.gz"
        (self.out / name).write_bytes(gzip.compress(body, mtime=0))
        self.manifest[name] = url

    def body(self, url: str) -> bytes:
        resp = self.client.get(url)
        if resp.status != 200:
            raise RuntimeError(f"{url}: HTTP {resp.status}")
        return resp.body

    def get(self, url: str, **_: Any) -> Fetched:
        body = self.body(url)
        self.save(url, body)
        print(f"{url[:90]}... {len(body)} bytes")
        return Fetched(body, 0, 200, None, None)

    def close(self) -> None:
        text = json.dumps(self.manifest, indent=2, sort_keys=True) + "\n"
        (self.out / "manifest.json").write_text(text)


def _workbook(rows: list[list[str]]) -> bytes:
    """A one-sheet workbook with inline strings."""
    xml = []
    for number, row in enumerate(rows, 1):
        cells = "".join(
            f'<c r="{chr(65 + i)}{number}" t="inlineStr"><is><t>{escape(v)}</t></is></c>'
            for i, v in enumerate(row)
        )
        xml.append(f'<row r="{number}">{cells}</row>')
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as book:
        book.writestr(
            zipfile.ZipInfo("xl/worksheets/sheet1.xml"),
            '<worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">'
            f"<sheetData>{''.join(xml)}</sheetData></worksheet>",
        )
    return out.getvalue()


def _all_rows(body: bytes) -> list[dict[str, str]]:
    replaced = ("Lobby Addr 1", "Lobby Addr 2", "City", "State", "Zip", "Phone Number")
    return texas.rows(body, (*TX_KEPT, *replaced))


def record_texas(rec: Recorder, years: list[str]) -> None:
    page = rec.body(texas.CODES_URL).decode()
    start = page.index('id="compCodes"')
    end = page.index("</table>", page.rindex("LOBBCOMPEXACTAMT")) + len("</table>")
    rec.save(texas.CODES_URL, page[start - 4 : end].encode())
    for year in years:
        rows = _all_rows(rec.body(texas.file_url(year)))
        clients = sorted({r["Client Name"] for r in rows if r.get("Client Name")})[:TX_CLIENTS]
        # Every pay form the file holds: each odd code once, so the fixture has them.
        odd = {
            r.get("Amount", ""): r for r in rows if not r.get("Amount", "").startswith("LOBBCOMP0")
        }
        picked = [r for r in rows if r.get("Client Name") in clients] + list(odd.values())
        header = list(rows[0])
        table = [header] + [
            [r.get(h, "") if h in TX_KEPT else "REDACTED" for h in header] for r in picked
        ]
        rec.save(texas.file_url(year), _workbook(table))
        print(f"tx {year}: {len(picked)} of {len(rows)} rows")


OH_EMPLOYERS = 8
MD_OTHERS = 3  # employers with registrations and no total on the recorded page
NV_LOBBYISTS = 12
NV_PRIVATE = ("BusinessPhone", "Email", "UserName", "ImageFileName", "ContactInfo")


def _csv(header: list[str], rows: list[dict[str, str]]) -> bytes:
    out = io.StringIO()
    writer = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\r\n")
    writer.writerow(header)
    writer.writerows([r[h] for h in header] for r in rows)
    return out.getvalue().encode()


def _rows(body: bytes) -> tuple[list[str], list[dict[str, str]]]:
    reader = csv.DictReader(io.StringIO(body.decode("utf-8-sig")))
    rows = list(reader)
    return list(reader.fieldnames or []), rows


def record_ohio(rec: Recorder, years: list[str]) -> None:
    page = rec.body(ohio.SEARCH).decode()
    offered = [p for p in ohio.periods(page) if str(p.start.year) in years]
    options = "".join(f'<option value="{p.value}">{p.label}</option>' for p in offered)
    rec.save(ohio.SEARCH, f'<select name="StartingPeriodId">{options}</select>'.encode())
    chosen: list[str] = []
    for period in offered:
        header, rows = _rows(rec.body(ohio.export_url(period)))
        if not chosen:
            # Some with an employer's own report, several agents and both chambers' bills.
            agents: dict[str, set[str]] = {}
            for row in rows:
                agents.setdefault(row["Employer"], set()).add(row["Agent L Name"])
            chosen = sorted(e for e, a in agents.items() if "" in a and 2 <= len(a) <= 4)
            chosen = chosen[:: max(len(chosen) // OH_EMPLOYERS, 1)][:OH_EMPLOYERS]
        picked = [r for r in rows if r["Employer"] in chosen]
        rec.save(ohio.export_url(period), _csv(header, picked))
        print(f"oh {period.label}: {len(picked)} of {len(rows)} rows")


def record_maryland(rec: Recorder, years: list[str]) -> None:
    offered = maryland.years(rec.body(maryland.PORTAL).decode())
    options = "".join(
        f'<option value="{offered[int(y)]}">Nov {int(y) - 1} - Oct {y}</option>' for y in years
    )
    select = f'<select name="filters[registration_lobbying_year]">{options}</select>'
    rec.save(maryland.PORTAL, select.encode())
    listed = [
        t for t in maryland.tables(rec.body(maryland.TOTALS).decode()) if str(t.year) in years
    ]
    links = "\n".join(
        f"<p>Summary totals for {t.start:%B} {t.start.day}, {t.start.year} through"
        f" {t.end:%B} {t.end.day}, {t.end.year}:"
        f' <a href="{t.url}">Employer Expenditures</a></p>'
        for t in listed
    )
    rec.save(maryland.TOTALS, links.encode())
    named: dict[int, set[str]] = {}
    for table in listed:
        one = pypdf.PdfWriter()
        one.add_page(pypdf.PdfReader(io.BytesIO(rec.body(table.url))).pages[0])
        out = io.BytesIO()
        one.write(out)
        rec.save(table.url, out.getvalue())
        named.setdefault(table.year, set()).update(
            n for n, _ in maryland.totals(table, out.getvalue())[0]
        )
    for year in years:
        url = maryland.export_url(offered[int(year)])
        header, rows = _rows(rec.body(url))
        keys = {maryland._key(n) for n in named.get(int(year), set())}
        others = sorted({r["Employer"] for r in rows if maryland._key(r["Employer"]) not in keys})
        picked = [
            r for r in rows
            if maryland._key(r["Employer"]) in keys or r["Employer"] in others[:MD_OTHERS]
        ]  # fmt: skip
        rec.save(url, _csv(header, picked))
        print(f"md {year}: {len(picked)} of {len(rows)} rows")


def _redact(row: dict[str, Any]) -> dict[str, Any]:
    out = {k: ("REDACTED" if k in NV_PRIVATE and v else v) for k, v in row.items()}
    if out.get("FullName"):
        out["FullName"] = out["FullName"].split("</b>")[0] + "</b><br/>REDACTED"
    if out.get("Employers"):  # each name in bold, then its address up to the next line break
        out["Employers"] = re.sub(r"</b>.*?<br/>", "</b>, REDACTED <br/>", out["Employers"])
    return out


def record_nevada(rec: Recorder, years: list[str]) -> None:
    offered = nevada.lists(rec.body(nevada.INDEX).decode())
    mine = {s: k for s, k in offered.items() if str(nevada.year_of(s)) in years}
    links = "".join(
        f'<a href="/Lobbyist/Report/{kind}/{session}">{kind}</a>'
        for session, kinds in mine.items()
        for kind in kinds
    )
    rec.save(nevada.INDEX, links.encode())
    chosen: dict[str, list[str]] = {}
    for session, kinds in mine.items():
        for kind in sorted(kinds):
            url = nevada.list_url(kind, session)
            rows = nevada.grid(rec.body(url).decode(), url, ("FullNameLastFirst",))
            if kind == nevada.REGISTERED:
                # Some with several clients, some with one, and some who spent.
                spenders = {
                    r["FullNameLastFirst"]
                    for r in (
                        nevada.grid(
                            rec.body(nevada.list_url(nevada.SPENT, session)).decode(),
                            url,
                            ("Expenditures",),
                        )
                        if nevada.SPENT in kinds
                        else []
                    )
                    if "text-right" in r["Expenditures"]
                }
                half = NV_LOBBYISTS // 2
                many = [r for r in rows if r["Employers"].count("<b>") > 1][:half]
                few = [r for r in rows if r["FullNameLastFirst"] in spenders][:half]
                chosen[session] = [r["FullNameLastFirst"] for r in many + few]
            picked = [_redact(r) for r in rows if r["FullNameLastFirst"] in chosen[session]]
            page = f"<script>dataSource: {nevada.MARK}{json.dumps(picked, indent=1)})</script>"
            rec.save(url, page.encode())
            print(f"nv {kind} {session}: {len(picked)} of {len(rows)} rows")


NE_PAGES = 2  # pages of each report; the expense report keeps a lobbyist's blocks on a page


def _pages(body: bytes, numbers: list[int]) -> bytes:
    """These pages alone, their printed page numbers made 1, 2, 3."""
    reader, one = pypdf.PdfReader(io.BytesIO(body)), pypdf.PdfWriter()
    for at, number in enumerate(numbers, 1):
        page = one.add_page(reader.pages[number])
        content = page.get_contents()
        assert content is not None
        text, changed = re.subn(
            rb"\(\d+\) Tj(?!.*\) Tj)", b"(%d) Tj" % at, content.get_data(), flags=re.S
        )
        assert changed == 1
        stream = ContentStream(None, one)
        stream.set_data(text)
        page.replace_contents(stream)
        page.compress_content_streams()
    out = io.BytesIO()
    one.write(out)
    return out.getvalue()


def record_nebraska(rec: Recorder, years: list[str]) -> None:
    newest = rec.body(nebraska.url(nebraska.CURRENT, nebraska.EXPENSES))
    current = nebraska.expenses(nebraska.lines(newest, "current"), "current")
    for year in map(int, years):
        folder = nebraska.CURRENT
        if year != current.year:
            folder = str(current.legislature - (current.year - year + 1) // 2)
        where = nebraska.url(folder, nebraska.EXPENSES)
        cut = _pages(rec.body(where), list(range(NE_PAGES)))
        rec.save(where, cut)
        pairs = {
            f"{b.lobbyist} {b.principal}".casefold()
            for b in nebraska.expenses(nebraska.lines(cut, where), where).blocks
        }
        listing = nebraska.url(folder, nebraska.ACTIVITY)
        body = rec.body(listing)
        # The first page, which holds the heading, and the two with the most of these pairs.
        hits = []
        for number, page in enumerate(pypdf.PdfReader(io.BytesIO(body)).pages):
            text = " ".join((page.extract_text() or "").split()).casefold()
            hits.append((sum(pair in text for pair in pairs), -number))
        best = sorted({0, *(-n for _, n in sorted(hits, reverse=True)[:2])})
        rec.save(listing, _pages(body, best))
        print(f"ne {year}: folder {folder}, {len(pairs)} pairs, activity pages {best}")


SD_EMPLOYERS = 10
SD_KEPT = (*south_dakota.COLUMNS, "SUBJECT_OF_LEGISLATION")


def record_south_dakota(rec: Recorder, years: list[str]) -> None:
    page = rec.body(south_dakota.SEARCH).decode()
    hidden, _ = south_dakota.form(page)
    options = "".join(f'<option value="{y}">{y}</option>' for y in years)
    stub = (
        '<input type="hidden" name="__VIEWSTATE" value="REDACTED" />'
        f'<select name="{south_dakota.PREFIX}slctYears">{options}</select>'
    )
    rec.save(south_dakota.SEARCH, stub.encode())
    chosen: list[str] = []
    for year in map(int, years):
        body = rec.client.post(
            south_dakota.SEARCH, south_dakota.post_body(hidden, year),
            south_dakota.FORM,
        ).body  # fmt: skip
        text = south_dakota.text_of(body, south_dakota.export_url(year))
        lines = text[:-2].split("\r\n")
        header = lines[0].split("|")
        found, _ = south_dakota.rows(text, year)
        if not chosen:
            names = sorted({r["EMPLOYER"] for r in found})
            chosen = names[:: max(len(names) // SD_EMPLOYERS, 1)][:SD_EMPLOYERS]
        picked = [r for r in found if r["EMPLOYER"] in chosen]
        table = ["|".join(header)] + [
            "|".join(r[h] if h in SD_KEPT else "REDACTED" for h in header) for r in picked
        ]
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
            archive.writestr(
                zipfile.ZipInfo("LOBBYIST_REGISTRATION.txt"), "".join(f"{r}\r\n" for r in table)
            )
        rec.save(south_dakota.export_url(year), out.getvalue())
        print(f"sd {year}: {len(picked)} of {len(found)} rows")


TN_LOBBYISTS = 6  # of those in both years, so that their archive pages hold both


def _tn_stub(title: str, body: str) -> bytes:
    return f"<html><head><title>{title}</title></head><body>{body}</body></html>\n".encode()


def _tn_archive(body: bytes, years: set[str]) -> bytes:
    """The page cut to these years' lines, with every address and contact replaced."""
    text = body.decode("iso-8859-1")
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    address = r"(<strong>.*?</strong>).*?</p>"
    text = re.sub(address, r"\1 <br /> REDACTED\n</p>", text, count=1, flags=re.S)

    def keep(row: re.Match[str]) -> str:
        cells = re.findall(r"<td[^>]*>.*?</td>", row[0], re.S)
        if not cells:
            return row[0]
        if re.sub(r"<[^>]+>|\s", "", cells[-1]) not in years:
            return ""
        return row[0].replace(cells[1], "<td>REDACTED</td>")

    return re.sub(r"<tr[^>]*>.*?</tr>", keep, text, flags=re.S).encode("iso-8859-1")


def record_tennessee(rec: Recorder, years: list[str]) -> None:
    searches = {
        int(y): rec.client.post(
            tennessee.SEARCH, tennessee.search_body(int(y)), tennessee.FORM
        ).body
        for y in years
    }
    both = set.intersection(*(set(tennessee.found(b, y)) for y, b in searches.items()))
    chosen = sorted(both, key=int)[:: max(len(both) // TN_LOBBYISTS, 1)][:TN_LOBBYISTS]
    for year, body in searches.items():
        lines = [
            f'<tr><td><a href="viewLobbyistDashboard.htm?lobbyistId={who}">REDACTED</a></td></tr>'
            for who in chosen
            for _ in range(tennessee.found(body, year)[who])
        ]
        table = "<table><tr><th>Lobbyist</th></tr>" + "".join(lines) + "</table>"
        rec.save(tennessee.search_url(year), _tn_stub("Search Results - Lobby", table))
    rec.save(tennessee.SEARCH, _tn_stub("Search - Lobby", ""))
    session = {"Cookie": rec.client.get(tennessee.SEARCH).cookies}
    for who in chosen:
        url = tennessee.archive_url(who)
        body = rec.client.get(url, headers=session).body
        rec.save(url, _tn_archive(body, set(years)))
        print(f"tn lobbyist {who}")


OR_CLIENTS = 6


def record_oregon(rec: Recorder, years: list[str]) -> None:
    page = rec.body(oregon.SEARCH).decode()
    _, periods = oregon.offered(page)
    selects = "".join(
        f'<select name="{name}">' + "".join(f"<option>{v}</option>" for v in values) + "</select>"
        for name, values in (
            ("FromYear", years),
            ("RegistrationPeriod", sorted({periods[int(y)] for y in years})),
        )
    )
    rec.save(oregon.SEARCH, selects.encode())

    class Unsaved:
        """The loader's own fetches, not saved: what is saved is the cut list."""

        run = SimpleNamespace(id=0)

        def get(self, url: str, **_: Any) -> Fetched:
            return Fetched(rec.body(url), 0, 200, None, None)

    loader, fetch = oregon.Oregon(), cast(Fetcher, Unsaved())

    def whole(result: str, filer: str, period: str, year: int) -> list[dict[str, Any]]:
        """The whole list, read and checked as the loader does it."""
        return loader._list(fetch, (result, filer), period, year).rows

    def keep(
        result: str,
        filer: str,
        period: str,
        year: int,
        rows: list[dict[str, Any]],
        sums: dict[str, str],
    ) -> None:
        extra = [
            {"Key": label, "Value": f"${sum(Decimal(str(r[column])) for r in rows):,.2f}"}
            for label, column in sums.items()
        ]
        body = {"current": 1, "rowCount": oregon.PAGE, "total": len(rows), "rows": rows,
                "jsonExtra": json.dumps(extra)}  # fmt: skip
        url = oregon.list_url(result, filer, period, year, 1)
        rec.save(url, json.dumps(body, default=float).encode())
        print(f"or {year} {filer} {result}: {len(rows)} rows")

    for period in sorted({periods[int(y)] for y in years}):
        mine = [int(y) for y in years if periods[int(y)] == period]
        first = int(period[:4])
        registered = whole(oregon.REGISTERED, oregon.LOBBYIST, period, first)
        # Clients with an ended registration, and lobbyists of theirs.
        ended = sorted(
            {r["BusinessName"] for r in registered if r["RegistrationStatus"] == oregon.ENDED}
        )
        names = set(ended[:: max(len(ended) // OR_CLIENTS, 1)][:OR_CLIENTS])
        lists = {y: {k: whole(*k, period, y) for k in oregon.LISTS} for y in mine}
        # And lobbyists whose own total is above and below zero.
        own = set()
        for got in lists.values():
            totals = got[oregon.SPENT, oregon.LOBBYIST]
            for sign in (1, -1):
                own |= {
                    r["FilerID"]
                    for r in [t for t in totals if t["TotalExpenditures"] * sign > 0][:2]
                }
        chosen = [r for r in registered if r["BusinessName"] in names]
        ids = own | {r["FilerID"] for r in chosen}
        keep(oregon.REGISTERED, oregon.LOBBYIST, period, first, chosen, {})
        for year, got in lists.items():
            clients = {
                r["FilerID"] for r in got[oregon.SPENT, oregon.CLIENT] if r["BusinessName"] in names
            }
            for (result, filer), rows in got.items():
                wanted = clients if filer == oregon.CLIENT else ids
                picked = [r for r in rows if r["FilerID"] in wanted]
                sums = {}
                if result == oregon.SPENT and filer == oregon.CLIENT:
                    sums = {f"Exp Q{q}": f"Q{q}Exp" for q in oregon.QUARTERS}
                elif result == oregon.SPENT:
                    sums = {"Total Net Expenditures": "TotalExpenditures"}
                keep(result, filer, period, year, picked, sums)


LA_LOBBYISTS = 10


def record_louisiana(rec: Recorder, years: list[str]) -> None:
    header, rows = _rows(rec.body(louisiana.EXPORT))
    people = sorted({louisiana._person(r) for r in rows})
    chosen = set(people[:: max(len(people) // LA_LOBBYISTS, 1)][:LA_LOBBYISTS])
    counts = Counter((louisiana._person(r), louisiana._text(r[louisiana.CLIENT])) for r in rows)
    chosen |= {who for (who, _), n in counts.items() if n > 1 and len(chosen) < LA_LOBBYISTS + 2}
    picked = [r for r in rows if louisiana._person(r) in chosen]
    private = re.compile(r"(Street|City|State|Zip|Phone)$")
    picked = [
        {k: "REDACTED" if private.search(k) and v else v for k, v in r.items()} for r in picked
    ]
    rec.save(louisiana.EXPORT, _csv(header, picked))
    print(f"la: {len(picked)} of {len(rows)} rows")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("out", type=Path)
    for state in ("co", "il", "tx", "oh", "md", "nv", "ne", "sd", "tn", "or", "la"):
        parser.add_argument(f"--{state}", action="append", default=[])
    args = parser.parse_args()
    for state, slices, loader in (
        ("co", args.co, Colorado(page=PAGE, only=CO_ONLY, only_expenses=CO_ONLY_EXPENSES)),
        ("il", args.il, Illinois(page=PAGE, only=IL_ONLY)),
        ("tx", args.tx, None),
        ("oh", args.oh, None),
        ("md", args.md, None),
        ("nv", args.nv, None),
        ("ne", args.ne, None),
        ("sd", args.sd, None),
        ("tn", args.tn, None),
        ("or", getattr(args, "or"), None),
        ("la", args.la, None),
    ):
        if not slices:
            continue
        out = args.out / state
        out.mkdir(parents=True, exist_ok=True)
        rec = Recorder(out)
        if loader is None:
            cut = {
                "tx": record_texas,
                "oh": record_ohio,
                "md": record_maryland,
                "ne": record_nebraska,
                "sd": record_south_dakota,
                "tn": record_tennessee,
                "or": record_oregon,
                "la": record_louisiana,
            }
            cut.get(state, record_nevada)(rec, slices)
        else:
            for slice_id in slices:
                loader.read(slice_id, 0, rec, {})  # type: ignore[arg-type]
        rec.close()


if __name__ == "__main__":
    main()
