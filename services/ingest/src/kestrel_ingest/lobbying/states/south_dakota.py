"""South Dakota Secretary of State lobbyist registrations (K-1021, decision 0889).

The search page's "Export Selected Year" button answers one year's private registrations as a
zipped, pipe-separated text file: a form post that needs only the page's own hidden fields. A report
row here is one registration: a lobbyist, an employer and a year. The source gives no amount and
names no bill; its "subject of legislation" is free text and is not stored. A registration still
waiting for the employer's authorization says nothing about who lobbies for whom yet, and is left
out until it is authorized. Public entities' lobbyists have their own search, with no export, and
are not read. The file holds addresses, phones and emails: none is read into a row."""

from __future__ import annotations

import hashlib
import html
import io
import re
import zipfile
from dataclasses import dataclass, field
from datetime import date
from typing import Any
from urllib.parse import urlencode

from kestrel_ingest.backfill.rawstore import record_raw
from kestrel_ingest.lobbying.states import inventory
from kestrel_ingest.lobbying.states.asking import Asking
from kestrel_ingest.lobbying.states.base import (
    Fetcher,
    Report,
    Slice,
    SourceError,
    digest_of,
)

SEARCH = "https://sosenterprise.sd.gov/BusinessServices/Lobbyist/LobbyistSearch.aspx"
FORM = "application/x-www-form-urlencoded"
VERSION = "sd-2"
PREFIX = "ctl00$MainContent$"
COLUMNS = (
    "YEAR",
    "REGISTRATION_NUMBER",
    "REGISTRATION_STATUS",
    "LOBBYIST_FIRST_NAME",
    "LOBBYIST_MIDDLE_NAME",
    "LOBBYIST_LAST_NAME",
    "EMPLOYER",
)
NAME = ("LOBBYIST_FIRST_NAME", "LOBBYIST_MIDDLE_NAME", "LOBBYIST_LAST_NAME")
# What tells two lobbyists of one name apart. These are compared while a file is read, and never
# stored, hashed or shown.
CONTACTS = ("LOBBYIST_EMAIL", "LOBBYIST_PHONE", "LOBBYIST_ZIP")
# Registrations that name who lobbies for whom: one not yet authorized by its employer does not.
STATED = ("Active", "Withdrawn")
PENDING = "Pending Authorization"
UNREAD_MAX = 25


def form(page: str) -> tuple[dict[str, str], list[int]]:
    """The page's hidden fields and the years it offers to export."""
    hidden = {}
    for tag in re.findall(r'<input[^>]*type="hidden"[^>]*>', page):
        name = re.search(r'name="([^"]*)"', tag)
        value = re.search(r'value="([^"]*)"', tag)
        if name:
            hidden[name[1]] = html.unescape(value[1]) if value else ""
    select = re.search(rf'<select[^>]*name="{re.escape(PREFIX)}slctYears".*?</select>', page, re.S)
    years = [int(y) for y in re.findall(r'value="(20\d\d)"', select[0] if select else "")]
    if "__VIEWSTATE" not in hidden or not years:
        raise SourceError("not the lobbyist search page: no form or no years")
    return hidden, years


def post_body(hidden: dict[str, str], year: int) -> bytes:
    """What the button sends: the hidden fields, the private search and the year."""
    fields = dict(hidden)
    fields.update(
        {
            "__EVENTTARGET": f"{PREFIX}ExportButton",
            "__EVENTARGUMENT": "",
            f"{PREFIX}searchBy": "chkSearchByPrivate",
            f"{PREFIX}slctYears": str(year),
        }
    )
    for name in ("txtFirstName", "txtMiddleName", "txtLastName", "txtEmployerName", "txtSubject"):
        fields[PREFIX + name] = ""
    return urlencode(fields).encode()


def export_url(year: int) -> str:
    """How an export is named in raw_objects and the fixtures: the post goes to `SEARCH`."""
    return f"{SEARCH}?export={year}"


def text_of(body: bytes, where: str) -> str:
    """The one text file of the export. A page in its place or a cut zip is refused."""
    try:
        with zipfile.ZipFile(io.BytesIO(body)) as archive:
            [name] = archive.namelist()
            return archive.read(name).decode("utf-8-sig", "replace")
    except (zipfile.BadZipFile, ValueError, OSError) as err:
        raise SourceError(f"{where}: not a whole export: {err}") from err


def rows(text: str, year: int) -> tuple[list[dict[str, str]], int]:
    """The export's rows by header name, and how many lines could not be read. Lines end CR LF;
    a field may hold a bare line feed."""
    if not text.endswith("\r\n"):
        raise SourceError(f"{year}: the file is cut")
    lines = text[:-2].split("\r\n")
    header = lines[0].split("|")
    if missing := [c for c in (*COLUMNS, *CONTACTS) if c not in header]:
        raise SourceError(f"{year}: no column {', '.join(missing)}")
    out, unread = [], 0
    for line in lines[1:]:
        cells = line.split("|")
        if len(cells) != len(header):
            unread += 1
            continue
        row = dict(zip(header, cells, strict=True))
        if row["YEAR"] != str(year):
            raise SourceError(f"{year}: a row of {row['YEAR']!r}")
        named = row["REGISTRATION_NUMBER"].isdigit() and row["LOBBYIST_LAST_NAME"].strip()
        status = row["REGISTRATION_STATUS"]
        if not named or not row["EMPLOYER"].strip() or status not in (*STATED, PENDING):
            unread += 1
            continue
        out.append(row)
    if unread > UNREAD_MAX:
        raise SourceError(f"{year}: {unread} lines cannot be read")
    return out, unread


def _text(value: str) -> str:
    return " ".join(value.split())


def _name(row: dict[str, str]) -> str:
    return _text(" ".join(row[part] for part in NAME))


def people(found: list[dict[str, str]]) -> list[list[dict[str, str]]]:
    """The year's registrations by person. Those of one full name are one person's when they share
    an email, phone, ZIP code or employer, directly or through another; else they are namesakes'."""
    out: list[tuple[list[dict[str, str]], set[tuple[str, str]]]] = []
    for row in sorted(found, key=lambda r: int(r["REGISTRATION_NUMBER"])):
        name = _name(row).casefold()
        signs = {(name, "")} if not any(row[c].strip() for c in CONTACTS) else set()
        for column in (*CONTACTS, "EMPLOYER"):
            value = _text(row[column]).casefold()
            if column == "LOBBYIST_PHONE":
                value = re.sub(r"\D", "", value)
            if value:
                signs.add((name, f"{column} {value}"))
        rows = [row]
        for other in [o for o in out if o[1] & signs]:
            out.remove(other)
            rows, signs = other[0] + rows, signs | other[1]
        out.append((rows, signs))
    return [rows for rows, _ in out]


@dataclass(frozen=True)
class Known:
    """The stored registrations: who each is of, and whom each lobbyist of a name lobbied for."""

    filer: dict[str, str]  # registration number to the lobbyist's id
    clients: dict[str, dict[str, set[str]]]  # name to id to employers


def filers(found: list[dict[str, str]], known: Known) -> dict[str, str]:
    """Registration number to the lobbyist's id. The id comes from the name. A namesake's also has
    the number of the first registration seen, so it says nothing of the person. Whoever a stored
    registration or employer ties to a stored lobbyist keeps that one's id."""
    out: dict[str, str] = {}
    taken: set[str] = set()
    rest: list[tuple[str, list[dict[str, str]]]] = []
    for rows in people(found):
        name = _name(rows[0]).casefold()
        numbers = [r["REGISTRATION_NUMBER"] for r in rows]
        employers = {_text(r["EMPLOYER"]).casefold() for r in rows}
        shared = {who: len(names & employers) for who, names in known.clients.get(name, {}).items()}
        who = next((known.filer[n] for n in numbers if n in known.filer), "")
        if not who and any(shared.values()):
            who = max(sorted(shared), key=lambda w: shared[w])
        if not who:
            rest.append((name, rows))
            continue
        taken.add(who)
        out.update(dict.fromkeys(numbers, who))
    for name, rows in rest:
        who = f"l-{hashlib.sha256(name.encode()).hexdigest()[:16]}"
        if who in taken:
            who += f"-{rows[0]['REGISTRATION_NUMBER']}"
        taken.add(who)
        out.update(dict.fromkeys((r["REGISTRATION_NUMBER"] for r in rows), who))
    return out


@dataclass
class SouthDakota:
    abbr: str = "sd"
    jurisdiction: str = "ocd-jurisdiction/country:us/state:sd/government"
    source: str = "sd-sos-lobby"
    ends_when_refused: bool = True  # see live.py
    allow_loss: bool = False  # take a list that lost rows, as live.py --allow-loss
    _asking: Asking = field(default_factory=Asking)
    _today: date = field(default_factory=date.today)

    def slices(self, floor: int, today: date) -> list[str]:
        self._today = today
        # The next year's registrations open before it starts.
        return [str(y) for y in range(floor, today.year + 2)]

    def period(self, slice_id: str) -> tuple[date, date]:
        return date(int(slice_id), 1, 1), date(int(slice_id), 12, 31)

    def _form(self, fetch: Fetcher) -> tuple[dict[str, str], list[int]]:
        return self._asking.shared(fetch, SEARCH, form)

    def _export(self, fetch: Fetcher, year: int) -> tuple[bytes, int]:
        """Post the form and store the answer raw before it is read (rule 3)."""
        hidden, _ = self._form(fetch)
        resp = fetch.client.post(SEARCH, post_body(hidden, year), FORM)  # type: ignore[attr-defined]
        fetch.run.counts["requests"] += 1
        raw = record_raw(
            fetch.conn, fetch.store, fetch.run.id, fetch.source, export_url(year), resp.body,
            resp.status, resp.media_type,
        )  # fmt: skip
        fetch.conn.commit()
        self._asking.answered(export_url(year), resp.status)
        if resp.status != 200:
            raise SourceError(f"{export_url(year)}: HTTP {resp.status}")
        return resp.body, raw.id

    def read(self, slice_id: str, floor: int, fetch: Fetcher, last: dict[str, Any]) -> Slice | None:
        year, end = int(slice_id), self.period(slice_id)[1]
        if inventory.resting(last, end, self._today):
            fetch.run.counts["slices_resting"] += 1
            return None
        offered = self._form(fetch)[1]
        before: dict[str, int] = last.get("rows", {})
        if year not in offered:  # not opened yet, or no longer offered: stored rows stay
            return None
        body, raw_id = self._export(fetch, year)
        text = text_of(body, export_url(year))  # the zip holds the time it was made
        digest = digest_of(VERSION, text)
        if same := inventory.unchanged(digest, last, end, self._today):
            return same
        found, unread = rows(text, year)
        counted = {"registrations": len(found) + unread}
        inventory.check_rows(slice_id, before, counted, self.allow_loss)
        fetch.run.counts["lines_unread"] += unread
        if unread and before:  # which registration it was of is not known
            raise SourceError(f"{year}: {unread} lines cannot be read; the stored rows stay")
        return Slice(
            digest,
            inventory.entry(counted, end, self._today),
            lambda: self._build(year, found, raw_id, fetch),
        )

    def _known(self, fetch: Fetcher) -> Known:
        cur = fetch.conn.cursor()
        cur.execute(
            "select source_key, filer_state_id, lobbyist_name, client_name_raw"
            " from core.lobby_reports"
            " where jurisdiction_id = %s and filer_key is not null and removed_at is null",
            (self.jurisdiction,),
        )
        known = Known({}, {})
        for key, who, name, client in cur.fetchall():
            known.filer[key.rsplit(":", 1)[1]] = who
            ids = known.clients.setdefault(_text(name).casefold(), {})
            ids.setdefault(who, set()).add(_text(client).casefold())
        fetch.conn.commit()
        return known

    def _build(
        self, year: int, found: list[dict[str, str]], raw_id: int, fetch: Fetcher
    ) -> list[Report]:
        out = []
        who = filers(found, self._known(fetch))
        for row in found:
            if row["REGISTRATION_STATUS"] == PENDING:
                fetch.run.counts["registrations_pending"] += 1
                continue
            out.append(
                Report(
                    f"sd:{year}:{row['REGISTRATION_NUMBER']}",
                    who[row["REGISTRATION_NUMBER"]],
                    _name(row),
                    _text(row["EMPLOYER"]),
                    date(year, 1, 1),
                    date(year, 12, 31),
                    SEARCH,
                    raw_id=raw_id,
                )
            )
        return out
