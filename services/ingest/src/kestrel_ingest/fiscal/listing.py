"""The fiscal note package list (decision 0112). URLs and parsing only; no database.

OFM's public search (fnspublic.ofm.wa.gov) loads its result table with one POST to
/fnspublicsearch/dosearch. With no bill number and no title, the answer is every package
published for the biennium, as JSON: about 5,700 rows (1.9 MB) for 2025-26. A package is one
PDF: the notes of every agency that answered, at one point in time. OFM publishes a Partial
package while agencies still answer, a Final one when all have, and a Revised one after that,
each under a new packageId, so a package never changes once listed.

Each row names the bill ("ESHB 1878", or "1001 HB"), the version it costs by its substitute,
engrossed, and passed-legislature notations, and, for a note on an amendment, the amendment.
`version_key` writes the version in the Legislature's document-name form ('1878-S.E',
'2689-S.PL'), the `source_version_key` the Washington fast adapter stores, so a note finds its
version in core.bill_versions. A row with ProposedFlag Y is a note on a proposed substitute,
which is not a version yet.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import UTC, date, datetime
from urllib.parse import urlencode

from kestrel_ingest.dates import legislative_date

SOURCE = "wa-ofm-fiscal-notes"
HOST = "https://fnspublic.ofm.wa.gov"
SEARCH_URL = f"{HOST}/fnspublicsearch/dosearch"
FORM_TYPE = "application/x-www-form-urlencoded; charset=UTF-8"
TZ = "America/Los_Angeles"

# Washington's base bill types (core.bills.bill_type), longest first so 'HJR' wins over 'HB'.
BILL_TYPES = ("HJM", "HJR", "HCR", "SJM", "SJR", "SCR", "HB", "SB", "HR", "SR")
# A bill label: 'E2SHB' is engrossed, second substitute, HB; '2ESHB' is second engrossed,
# substitute, HB (as OFM's own notations for those rows say). A number goes before its letter.
_LABEL = re.compile(r"^(?:(\d)?(E))?(?:(\d)?(S)(?=[HS]))?(" + "|".join(BILL_TYPES) + r")$")
_NUMBER = re.compile(r"\b(\d{4})\b")
_DATE = re.compile(r"^/Date\((-?\d+)\)/$")
STATUSES = {"partial", "final", "revised"}


class ListingError(ValueError):
    """The list is not the JSON the search sends."""


@dataclass(frozen=True)
class Package:
    package_id: int
    biennium: str  # '2025-26'
    bill_type: str  # 'HB'
    number: int  # 1878
    version_key: str  # '1878-S.E'
    proposed: bool  # a note on a proposed substitute
    amendment: str | None  # 'AMH CS H2077.1', or a proposed substitute's draft 'S-0773.1/25'
    status: str  # 'partial', 'final', 'revised'
    title: str
    published_at: datetime

    @property
    def published_on(self) -> date:
        return legislative_date(self.published_at, TZ)

    @property
    def url(self) -> str:
        return pdf_url(self.package_id)


def session_code(biennium: str) -> int:
    """The search's SessionYear value: 69 for 2025-26, 57 for 2001-02."""
    start = int(biennium[:4])
    if start % 2 == 0 or start < 2001:
        raise ValueError(f"not a Washington biennium: {biennium}")
    return (start - 1887) // 2


def biennium_of(day: date) -> str:
    start = day.year if day.year % 2 else day.year - 1
    return f"{start}-{str(start + 1)[2:]}"


def search_body(biennium: str) -> bytes:
    """Every bill package in the biennium: no number and no title."""
    form = {
        "SessionYear": str(session_code(biennium)),
        "BillNumber": "",
        "BillTitle": "",
        "RequestType": "bill",
    }
    return urlencode(form).encode()


def search_ref(biennium: str) -> str:
    """The URL stored for a list in ingest.raw_objects. The search answers only a POST, so the
    form goes in the fragment, which is never sent: one URL per biennium, and the stored row
    says what was asked."""
    return f"{SEARCH_URL}#SessionYear={session_code(biennium)}&RequestType=bill"


def pdf_url(package_id: int) -> str:
    return f"{HOST}/FNSPublicSearch/GetPDF?packageID={package_id}"


@dataclass(frozen=True)
class _Label:
    bill_type: str  # 'HB'
    number: int  # 1878
    substitute: str  # 'S', 'S2', or ''
    engrossed: str  # 'E', 'E2', or ''


def _bill(row: dict[str, object]) -> _Label:
    """The bill and its version marks from BillId ('ESHB 1878', '1001 HB', '1395 ESHB AMS ',
    '5303 ESSB .PL')."""
    text = str(row.get("BillId") or "")
    number = _NUMBER.search(text)
    if number is None:
        raise ListingError(f"no bill number in {text!r}")
    for word in text.split():
        m = _LABEL.match(word)
        if m:
            eng = f"E{m[1] or ''}" if m[2] else ""
            sub = f"S{m[3] or ''}" if m[4] else ""
            return _Label(m[5], int(number[1]), sub, eng)
    raise ListingError(f"no bill type in {text!r}")


def _notation(value: object, letter: str) -> str:
    """'S ' -> 'S', 'S2' -> 'S2', '  ' -> ''."""
    text = str(value or "").strip().upper()
    if not text:
        return ""
    if not re.fullmatch(rf"{letter}\d?", text):
        raise ListingError(f"unknown notation {value!r}")
    return text


def version_key(label: _Label, row: dict[str, object]) -> str:
    """The Legislature's document name: '1878-S.E', '1102-S2', '5105-S.E2', '2689-S.PL'. OFM's
    own notations come first; when one is blank, the bill label's mark stands in (package 75792
    is 'SSB 5574' with no substitute notation, and costs the substitute)."""
    key = str(label.number)
    sub = _notation(row.get("SustituteNotation"), "S") or label.substitute
    if sub:
        key += f"-{sub}"
    if str(row.get("Qualifier") or "").strip().upper() == "PL":
        return key + ".PL"  # the passed-legislature text drops the engrossed mark
    eng = _notation(row.get("EngrossedNotation"), "E") or label.engrossed
    if eng:
        key += f".{eng}"
    return key


def _published(value: object) -> datetime:
    m = _DATE.match(str(value or ""))
    if m is None:
        raise ListingError(f"bad PublishedDate {value!r}")
    return datetime.fromtimestamp(int(m[1]) / 1000, UTC)


def parse_row(row: dict[str, object], biennium: str) -> Package:
    label = _bill(row)
    status = str(row.get("BillType") or "").strip().lower()
    if status not in STATUSES:
        raise ListingError(f"unknown note status {row.get('BillType')!r}")
    if str(row.get("RequestType") or "B") != "B":
        raise ListingError(f"not a bill note: {row.get('RequestType')!r}")
    amendment = " ".join(str(row.get("AmendmentName") or "").split()) or None
    title = " ".join(str(row.get("BillTitle") or "").split())
    return Package(
        package_id=int(str(row["packageId"])),
        biennium=biennium,
        bill_type=label.bill_type,
        number=label.number,
        version_key=version_key(label, row),
        proposed=str(row.get("ProposedFlag") or "N").strip().upper() == "Y",
        amendment=amendment,
        status=status,
        title=title,
        published_at=_published(row.get("PublishedDate")),
    )


@dataclass(frozen=True)
class Listing:
    packages: list[Package]
    errors: list[tuple[str, str]]  # (package id, why) for rows that did not parse


def parse_listing(body: bytes, biennium: str) -> Listing:
    try:
        doc = json.loads(body)
    except ValueError as e:
        raise ListingError(f"not JSON: {e}") from e
    if not isinstance(doc, dict) or not isinstance(doc.get("data"), list):
        raise ListingError("no data list")
    packages: list[Package] = []
    errors: list[tuple[str, str]] = []
    for row in doc["data"]:
        try:
            packages.append(parse_row(row, biennium))
        except (ListingError, KeyError, TypeError, ValueError) as e:
            errors.append((str(row.get("packageId") if isinstance(row, dict) else row), str(e)))
    return Listing(packages, errors)
