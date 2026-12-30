"""Readable version labels and other-session links (K-210, decision 0293).

Open States gives some states' versions a file name as the note: Montana's "HB0765_3.pdf",
Puerto Rico's "pc1397-inf.doc", Oklahoma's "HB2048 (5-01-25) (HOWARD) RT FA1.PDF", and West
Virginia's adopted amendments, "hb5348 s gov amt _1 2-29 adopted.htm". The label is what the
bill page shows, so a file name becomes words. The version's key is untouched: it still comes
from the note (decision 0057), so a relabel renames a stored row and never adds one.

The West Virginia amendment names follow one pattern, which is read into words. Every other
file name keeps its own words without the extension or underscores, and a file in an amendment
folder says so. No abbreviation is expanded that the name does not spell out: "s gov" becomes
"Senate GOV committee", not a committee name Kestrel would have to guess.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from urllib.parse import unquote, urlsplit

FILE_NAME = re.compile(r"\.(?:html?|pdf|docx?)$", re.I)

_MONTHS = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")
_CHAMBER = {"s": "Senate", "h": "House"}
_STATUS = re.compile(r"\b(adopted|rejected|withdrawn|tabled)\b")
_DATE = re.compile(r"(?<![\d_])(\d{1,2})-(\d{1,2})(?![\d-])")
_NUMBER = re.compile(r"_(\d+)")

# "hb5348 s gov amt _1 2-29 adopted": bill, chamber, committee, "am"/"amt", then the rest.
_WV_COMMITTEE = re.compile(
    r"^[a-z]{2,4}\s?\d+\s+(?P<ch>[sh])\s+(?P<cmte>[a-z&]+)\s+(?:am|amt|amd|amend)\b(?P<rest>.*)$"
)
# "sb182 hfa funkhouser 3-11 _1_revised adopted", "sb845 hfat criss 3-12 adopted": a floor
# amendment ("t": to the title), its sponsor, then the rest.
_WV_FLOOR = re.compile(r"^[a-z]{2,4}\s?\d+\s+(?P<ch>[sh])fa(?P<title>t)?\b\s*(?P<rest>.*)$")
_WORD = re.compile(r"^[a-z][a-z'.-]*$")


def is_file_name(label: str) -> bool:
    return bool(FILE_NAME.search(label.strip()))


def _when(rest: str) -> str:
    m = _DATE.search(rest)
    if not m:
        return ""
    month, day = int(m[1]), int(m[2])
    if not (1 <= month <= 12 and 1 <= day <= 31):
        return ""
    return f"{_MONTHS[month - 1]} {day}"


def _tail(rest: str) -> str:
    """ ", revised, adopted Feb 29" from the end of a West Virginia amendment's name."""
    parts = []
    if "revised" in rest:
        parts.append("revised")
    statuses = _STATUS.findall(rest)
    when = _when(rest)
    if statuses:
        parts.append(" ".join(p for p in (statuses[-1], when) if p))
    elif when:
        parts.append(when)
    return "".join(f", {p}" for p in parts)


def _wv_amendment(stem: str) -> str | None:
    name = re.sub(r"\s+", " ", stem.lower()).strip()
    m = _WV_COMMITTEE.match(name)
    if m:
        number = _NUMBER.search(m["rest"])
        head = f"{_CHAMBER[m['ch']]} {m['cmte'].upper()} committee amendment"
        return head + (f" {number[1]}" if number else "") + _tail(m["rest"])
    m = _WV_FLOOR.match(name)
    if m:
        rest = m["rest"]
        words = rest.split()
        sponsor = (
            words[0] if words and _WORD.match(words[0]) and not _STATUS.match(words[0]) else ""
        )
        number = _NUMBER.search(rest)
        kind = "floor title amendment" if m["title"] else "floor amendment"
        head = f"{_CHAMBER[m['ch']]} {kind}" + (f" {number[1]}" if number else "")
        if sponsor:
            head += f" ({sponsor.title()})"
        return head + _tail(rest)
    return None


def _folder_kind(url: str) -> str | None:
    """'Floor amendment', 'Committee amendment', or 'Amendment' when the file sits in a folder
    of amendments (West Virginia's com_amends and floor_amends, Oklahoma's "FLOOR AMENDMENTS")."""
    folders = unquote(urlsplit(url).path).lower().split("/")[:-1]
    for folder in reversed(folders):
        if re.search(r"floor[ _]?amend", folder):
            return "Floor amendment"
        if re.search(r"com(?:mittee)?[ _]?amend", folder):
            return "Committee amendment"
        if "amend" in folder:
            return "Amendment"
    return None


def readable_label(label: str, url: str) -> str:
    """The label a reader sees. A label that is not a file name is returned as it is."""
    label = label.strip()
    if not is_file_name(label):
        return label
    stem = FILE_NAME.sub("", label).strip()
    host = (urlsplit(url).hostname or "").lower()
    if host.endswith("wvlegislature.gov") and _folder_kind(url):
        wv = _wv_amendment(stem)
        if wv:
            return wv
    words = re.sub(r"\s+", " ", stem.replace("_", " ")).strip(" -")
    if not words:
        return "Version"
    kind = _folder_kind(url)
    if kind and "amend" not in words.lower():
        return f"{kind}: {words}"
    return words


# A folder named for a session year: "2026_SESSIONS" (West Virginia), "2024" (West Virginia's
# legisdocs/chamber/2024), "2023-24 COMMITTEE AMENDMENTS" (Oklahoma), "session2026" (Hawaii),
# "2026F" (Arkansas). Not "20241E" (Mississippi's session code) or "2001-2099" (a number range).
_YEAR_FOLDER = re.compile(r"^(?:session)?((?:19|20)\d{2})(?:-(\d{2})(?!\d))?(?:$|[_ a-z])", re.I)


def url_years(url: str) -> set[int]:
    """The years the URL's folders name. The file name itself is not read: a date in it is
    the document's date, not its session's."""
    years: set[int] = set()
    for folder in unquote(urlsplit(url).path).split("/")[:-1]:
        m = _YEAR_FOLDER.match(folder)
        if not m:
            continue
        first = int(m[1])
        last = (first // 100) * 100 + int(m[2]) if m[2] else first
        years.update(range(first, max(first, last) + 1))
    return years


def other_session_url(url: str, own: Iterable[int], others: Iterable[int]) -> bool:
    """Whether a version URL clearly belongs to another session of the same legislature: every
    year its folders name is after the bill's own session, and another session covers it.
    West Virginia's HB 5348 of 2024 listed ".../2026_SESSIONS/RS/bills/hb5348 intr.pdf", the
    2026 bill of the same number. An earlier year is never enough: Wisconsin files its 2026
    special session's bills under the 2025 biennium."""
    years = url_years(url)
    own_years = set(own)
    if not years or not own_years:
        return False
    return min(years) > max(own_years) and years <= set(others)
