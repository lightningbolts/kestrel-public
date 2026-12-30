"""Parsing the Kansas Legislature's REST API (K-123, decision 0166).

The API is `https://kslegislature.gov/api/v1/`, the documented successor of the legacy KLISS
`/li/api/v13/` paths (which return 410 after 2026-11-01 by the legislature's own timeline). It
needs no key: anonymous clients get 30 requests a minute, so the runner spaces requests by
`PACE` seconds. Four endpoints are read:

* `events/`: every journal action of the biennium, newest entry first, each naming its bills.
  This is the change list.
* `bill_status/` (pages) and `bill_status/<BILLNO>/`: the whole bill, with its history.
* `votes/` ordered by `-rev_date`: every roll call, newest revision first (the vote change list),
  and `votes/<apn>/`: one roll call with each member's vote. `rev_date` is true UTC.

**Times.** An action's stamp (`occurred_datetime`, and a roll call's journal entry) is Kansas
(Central) local time, whatever offset it prints: a House vote stamped `2026-04-10T22:04:58Z` sits in
that day's `lateevening` journal file, and bills introduced on opening day are stamped after the
2 PM convening only when read as Central. So `local_stamp` drops the printed offset, and
`voted_at` is the journal stamp in America/Chicago. A roll call's `rev_date` is true UTC.

**Dates.** An action's date is its `session_date`, the legislative day, as the legislature's own
history page shows it (rule 7). `occurred_datetime` is when the clerk entered it: a bill that died
at sine die (April 10) was entered on May 5.

The response shape is checked: a missing or mistyped field raises `ShapeError`, so a changed API
stops the run instead of writing bad rows.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.ks_kslegislature.fiscal import fiscal_links
from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id
from kestrel_ingest.snapshot import (
    ActionClass,
    ActionSnap,
    BillSnapshot,
    CastSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

SOURCE = "ks-kslegislature"
KS = jurisdiction_id(BY_ABBR["ks"])
TZ = "America/Chicago"
HOST = "https://kslegislature.gov"
API = f"{HOST}/api/v1"
PACE = 2.5  # seconds between requests: the anonymous limit is 30 a minute
EVENTS_PAGE = 100
VOTES_PAGE = 100
BILLS_PAGE = 200  # the bill_status list's largest page

CHAMBERS = {"house": "ks-lower", "senate": "ks-upper"}
_BILLNO = re.compile(r"^(HCR|SCR|HB|SB|HR|SR)(\d+)$")
_DAY_DIR = re.compile(r"/day\d+_(\d{4})(\d{2})(\d{2})/")
_KPID = re.compile(r"/members/((?:rep|sen)_[a-z0-9_]+?_\d+)/?", re.I)
_TITLE = re.compile(r"^(Representative|Senator|Rep\.|Sen\.)\s+", re.I)


class ShapeError(ValueError):
    """The API answered in a shape this parser does not know."""


# --- bienniums and URLs ------------------------------------------------------------------------


def biennium_of(today: date) -> str:
    """'b2025_26' for 2025 and 2026."""
    start = today.year if today.year % 2 else today.year - 1
    return f"b{start}_{(start + 1) % 100:02d}"


def session_identifier(biennium: str) -> str:
    """The core.sessions identifier Open States uses for a biennium: 'b2025_26' -> '2025-2026'."""
    m = re.fullmatch(r"b(\d{4})_(\d{2})", biennium)
    if not m:
        raise ShapeError(f"not a biennium: {biennium!r}")
    start = int(m[1])
    return f"{start}-{start + 1}"


def _url(path: str, biennium: str, **params: Any) -> str:
    query = {"biennium": biennium, **{k: v for k, v in params.items() if v}}
    return f"{API}/{path}?{urlencode(query)}"


def events_url(biennium: str, offset: int = 0) -> str:
    return _url("events/", biennium, limit=EVENTS_PAGE, offset=offset)


def votes_url(biennium: str, offset: int = 0) -> str:
    return _url("votes/", biennium, ordering="-rev_date", limit=VOTES_PAGE, offset=offset)


def vote_url(biennium: str, apn: str) -> str:
    """A roll call's detail URL. The apn is a file path that can hold spaces and parentheses
    ('vote_394_Line Item Veto Override 88(m) .odt'), so it is percent-encoded (K-264)."""
    return _url(f"votes/{quote(apn, safe='/')}/", biennium)


def bills_url(biennium: str, offset: int = 0) -> str:
    return _url("bill_status/", biennium, limit=BILLS_PAGE, offset=offset)


def bill_url(biennium: str, billno: str) -> str:
    return _url(f"bill_status/{billno}/", biennium)


def biennia_url() -> str:
    return f"{API}/biennia/"


def split_billno(billno: str) -> tuple[str, int]:
    """'HB2001' -> ('HB', 2001)."""
    m = _BILLNO.match(billno)
    if not m:
        raise ShapeError(f"not a Kansas measure number: {billno!r}")
    return m[1], int(m[2])


# --- small helpers -----------------------------------------------------------------------------


def _json(body: bytes) -> Any:
    try:
        return json.loads(body)
    except ValueError as e:
        raise ShapeError(f"not JSON: {e}") from e


def _need(obj: Any, key: str, kind: type | tuple[type, ...], where: str) -> Any:
    if not isinstance(obj, dict) or key not in obj or not isinstance(obj[key], kind):
        raise ShapeError(f"{where}: no {key!r} of type {kind}")
    return obj[key]


def local_stamp(text: str) -> str:
    """The stamp as Kansas local time, to the second, without the offset the API prints."""
    m = re.match(r"^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", text or "")
    if not m:
        raise ShapeError(f"not a time stamp: {text!r}")
    return m[1]


def _spaces(text: str) -> str:
    return " ".join(text.split())


def digest(*parts: object) -> str:
    return hashlib.sha256("\x1f".join(str(p) for p in parts).encode()).hexdigest()[:20]


def chamber_id(name: str, where: str) -> str:
    found = CHAMBERS.get((name or "").lower())
    if found is None:
        raise ShapeError(f"{where}: unknown chamber {name!r}")
    return found


# --- the change lists ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One row of a change list: an action in `events/`, or a roll call in `votes/`."""

    digest: str
    stamp: str  # Kansas local time: when the action was entered, or the roll call revised
    bills: tuple[str, ...]
    key: str = ""  # a roll call's apn


@dataclass(frozen=True)
class Page:
    entries: list[Entry]
    count: int
    more: bool


def _page(body: bytes, where: str) -> tuple[list[Any], int, bool]:
    doc = _json(body)
    results = _need(doc, "results", list, where)
    count = _need(doc, "count", int, where)
    return results, count, doc.get("next") is not None


def parse_events(body: bytes) -> Page:
    results, count, more = _page(body, "events")
    entries = []
    for row in results:
        bills = tuple(_need(row, "bills", list, "event"))
        for b in bills:
            split_billno(b)
        stamp = local_stamp(_need(row, "occurred_datetime", str, "event"))
        code = _need(row, "action_code", str, "event")
        status = _need(row, "status", str, "event")
        chamber = row.get("chamber") or ""
        entries.append(Entry(digest("event", stamp, code, chamber, status, *bills), stamp, bills))
    return Page(entries, count, more)


def parse_votes(body: bytes) -> Page:
    results, count, more = _page(body, "votes")
    entries = []
    for row in results:
        apn = _need(row, "apn", str, "vote")
        bill = _need(row, "bill_no", str, "vote")
        rev = _need(row, "rev_date", str, "vote")
        # A Senate confirmation of an appointment is a roll call on no measure ('1591').
        bills = (bill,) if _BILLNO.match(bill) else ()
        entries.append(Entry(digest("vote", apn, rev), local_stamp(rev), bills, apn))
    return Page(entries, count, more)


def parse_bill_page(body: bytes) -> tuple[list[dict[str, Any]], int, bool]:
    results, count, more = _page(body, "bill_status")
    for row in results:
        _need(row, "BILLNO", str, "bill_status")
    return results, count, more


def parse_bill_detail(body: bytes) -> dict[str, Any]:
    results = _need(_json(body), "results", list, "bill_status detail")
    if len(results) != 1:
        raise ShapeError(f"bill_status detail: {len(results)} results")
    row: dict[str, Any] = results[0]
    _need(row, "BILLNO", str, "bill_status detail")
    return row


def active_biennium(body: bytes) -> str:
    active = _need(_json(body), "active", dict, "biennia")
    value = _need(active, "biennium", str, "biennia")
    session_identifier(value)
    return str(value)


def canonical(row: Mapping[str, Any]) -> bytes:
    """One bill's JSON as stored raw when it came from a page: sorted keys, so the same bill
    always stores the same bytes."""
    return json.dumps(row, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()


# --- bills --------------------------------------------------------------------------------------

# Action codes (`<group>_<kind>_<number>`, the API's own reference table) -> classifications.
_COW_READING = {180, 191, 192, 196, 197, 239, 704, 705, 708, 709, 710, 711, 712}
_CR_UNFAVORABLE = {273, 274, 275, 821}
_CR_NEUTRAL = {276, 289, 500, 802}


def classify(code: str, status: str) -> tuple[ActionClass, ...]:
    parts = code.split("_")
    group = parts[0]
    try:
        n = int(parts[-1])
    except ValueError:
        return ()
    text = status.lower()
    if group == "intro":
        if n == 156:
            return ("filing",)
        if n in (251, 255):
            return ("introduction", "passage")
        return ("introduction",)
    if group == "ref":
        return ("referral",) if n == 235 else ("referral-committee",)
    if group == "cref":
        return ("referral",) if n in (317, 318) else ("referral-committee",)
    if group == "cr":
        if n in _CR_UNFAVORABLE:
            return ("committee-passage-unfavorable",)
        if n in _CR_NEUTRAL:
            return ("committee-passage",)
        if n == 270:
            return ("committee-passage", "substitution")
        return ("committee-passage-favorable",)
    if group == "cow":
        if n in (718, 726):
            return ("amendment-passage",)
        if n in (719, 727):
            return ("amendment-failure",)
        if n in (720, 728):
            return ("amendment-withdrawal",)
        if n in (317, 707):
            return ("amendment-introduction",)
        return ("reading-2",) if n in _COW_READING else ()
    if group in ("fa", "efa"):
        if n in (912, 913):  # the motion to advance to emergency final action
            return ()
        if n in (104, 936) or re.search(r"\bnot\s+(passed|adopted)\b", text):
            return ("reading-3", "failure")
        return ("reading-3", "passage")
    if group == "ccal":
        return ("passage",) if n in (900, 901) else ()
    if group == "cur":
        return ("concurrence",) if n in (335, 336) else ()
    if group == "ccac":
        if n == 832:
            return ("concurrence",)
        return ("failure",) if "bill is killed" in text else ()
    if group == "ee":
        return ("executive-receipt",) if n == 149 else ()
    if group == "gov":
        if n == 150:
            return ("executive-signature",)
        if n == 378:
            return ("executive-signature", "executive-veto-line-item")
        if n == 151:
            return ("became-law",)
        if n == 154:
            return ("executive-veto",)
        if n in (885, 887):
            return ("veto-override-passage",)
        if n in (129, 336, 349):
            return ("veto-override-failure",)
        return ()
    if group == "dead":
        return ("failure",)
    if group == "mot" and code.startswith("mot_rcon_") and n == 302:
        return ("reconsideration",)
    return ()


def _actor(code: str) -> str:
    if code.startswith("cr_"):
        return "committee"
    if code.startswith("gov_mg_"):
        return "executive"
    return "chamber"


def actions(history: Iterable[Any], where: str) -> tuple[ActionSnap, ...]:
    rows = []
    for h in history:
        code = _need(h, "action_code", str, where)
        status = _spaces(_need(h, "status", str, where))
        on = date.fromisoformat(_need(h, "session_date", str, where))
        stamp = local_stamp(_need(h, "occurred_datetime", str, where))
        committees = h.get("committee_names") or []
        rows.append(
            (
                on,
                stamp,
                ActionSnap(
                    acted_on=on,
                    chamber_id=chamber_id(_need(h, "chamber", str, where), where),
                    actor=_actor(code),  # type: ignore[arg-type]
                    description=status or code,
                    classification=classify(code, status),
                    committee_ref=committees[0] if len(committees) == 1 else None,
                ),
            )
        )
    # The API lists the newest entry first; the snapshot keeps the order they happened in.
    return tuple(a for _, _, a in sorted(rows, key=lambda r: (r[0], r[1])))


def _sponsor(name: str, kind: str, ordinal: int) -> SponsorSnap:
    raw = _spaces(name)
    m = _TITLE.match(raw)
    chamber = None
    if m:
        chamber = "ks-lower" if m[1].lower().startswith("rep") else "ks-upper"
        raw = raw[m.end() :]
    elif raw.lower().startswith("house "):
        chamber = "ks-lower"
    elif raw.lower().startswith("senate "):
        chamber = "ks-upper"
    return SponsorSnap(name_raw=raw, kind=kind, ordinal=ordinal, chamber_id=chamber)  # type: ignore[arg-type]


def sponsors(row: Mapping[str, Any]) -> tuple[SponsorSnap, ...]:
    original = [str(n) for n in row.get("ORIGINAL_SPONSOR") or [] if str(n).strip()]
    current = [str(n) for n in row.get("SPONSOR_NAMES") or [] if str(n).strip()]
    out = [_sponsor(n, "primary", i) for i, n in enumerate(original, start=1)]
    seen = {_spaces(n) for n in original}
    for n in current:
        if _spaces(n) not in seen:
            seen.add(_spaces(n))
            out.append(_sponsor(n, "cosponsor", len(out) + 1))
    return tuple(out)


def versions(row: Mapping[str, Any]) -> tuple[VersionSnap, ...]:
    out = []
    for v in row.get("versions") or []:
        document = v.get("document") or ""
        if not document:
            continue
        out.append(
            VersionSnap(
                source_version_key=str(v.get("FILENAME") or document),
                version_label=_spaces(str(v.get("VERSION") or "Version")),
                note=_spaces(str(v.get("AMENDEDSTATUS") or "")) or None,
                url=HOST + document if document.startswith("/") else document,
                media_type="application/pdf",
            )
        )
    return tuple(out)


def bill_snapshot(row: Mapping[str, Any], biennium: str) -> BillSnapshot:
    """One bill_status row as a snapshot of the bill."""
    billno = _need(row, "BILLNO", str, "bill_status")
    where = f"bill_status {billno}"
    bill_type, number = split_billno(billno)
    history = _need(row, "HISTORY", list, where)
    acts = actions(history, where)
    intro = [
        date.fromisoformat(h["session_date"])
        for h in history
        if str(h.get("action_code", "")).startswith("intro_")
        and not str(h["action_code"]).endswith("_156")
    ]
    title = _spaces(str(row.get("SHORTTITLE") or "")) or _spaces(str(row.get("LONGTITLE") or ""))
    if not title:
        raise ShapeError(f"{where}: no title")
    if bill_type in ("HR", "SR"):
        classification: tuple[str, ...] = ("resolution",)
    elif bill_type in ("HCR", "SCR"):
        classification = ("concurrent resolution",)
    else:
        classification = ("bill",)
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{biennium}/{billno}",
        jurisdiction_id=KS,
        session_identifier=session_identifier(biennium),
        bill_type=bill_type,
        base_number=number,
        identifier=f"{bill_type} {number}",
        origin_chamber_id="ks-lower" if bill_type.startswith("H") else "ks-upper",
        title=title,
        description=_spaces(str(row.get("LONGTITLE") or "")) or None,
        classification=classification,
        introduced_on=min(intro, default=None) or (min(a.acted_on for a in acts) if acts else None),
        actions=acts,
        versions=versions(row),
        sponsors=sponsors(row),
        simple_resolution=bill_type in ("HR", "SR"),
        fiscal_links=fiscal_links(row),
    )


# --- roll calls ---------------------------------------------------------------------------------

POSITIONS = {
    "yea": "aye",
    "nay": "nay",
    "present": "present",
    "absent": "absent",
    "not_voting": "not_voting",
}


def member_kpid(url: str) -> str | None:
    """The member id ('rep_anderson_avery_1') in a legislator page URL, or None."""
    if "kslegislature" not in (url or ""):
        return None
    m = _KPID.search(url)
    return m[1].lower() if m else None


def _motion_kind(code: str, label: str) -> str:
    group = code.split("_")[0]
    if group in ("fa", "efa", "ccal") and not code.endswith(("_912", "_913")):
        return "passage"
    if group in ("cur", "ccac"):
        return "concurrence"
    if code.startswith("gov_avm_"):
        return "override"
    if code.startswith("mot_rcon_"):
        return "reconsider"
    if "amend" in label.lower():
        return "amendment"
    return "procedural" if group in ("cow", "mot", "misc", "fa") else "other"


def _result(label: str) -> str | None:
    text = label.lower()
    if re.search(r"\b(failed|not adopted|not passed|sustained|rejected)\b", text):
        return "fail"
    if re.search(r"\b(adopted|passed|prevailed|concurred)\b", text):
        return "pass"
    return None


def vote_snap(body: bytes, people: Mapping[str, str]) -> tuple[str, VoteSnap]:
    """One `votes/<apn>/` roll call: its bill number and its VoteSnap. `people` maps a member id
    (kpid) to a core.people id."""
    doc = _json(body)
    apn = _need(doc, "apn", str, "vote")
    where = f"vote {apn}"
    bill = _need(doc, "bill_no", str, where)
    split_billno(bill)
    tally = _need(doc, "tally", dict, where)
    members = _need(doc, "members", dict, where)
    je = doc.get("journal_element") or {}
    code = str(je.get("action_code") or "")
    label = _spaces(str(je.get("action_label") or "")).rstrip(";").strip()
    motion = label or _spaces(str(doc.get("motion") or "")) or f"Roll call {doc.get('rcs_num')}"
    # The journal entry's stamp is Kansas local time. The roll call's own `occurred` is
    # sometimes that stamp and sometimes its UTC revision time, so it is not used.
    entered = je.get("occurred")
    stamp = datetime.fromisoformat(local_stamp(entered)) if entered else None
    day = _DAY_DIR.search(apn)
    if day:
        voted_on = date(int(day[1]), int(day[2]), int(day[3]))
    elif stamp is not None:
        voted_on = stamp.date()
    else:
        raise ShapeError(f"{where}: no date")
    casts = []
    for key, rows in members.items():
        position = POSITIONS.get(key)
        if position is None or not isinstance(rows, list):
            raise ShapeError(f"{where}: unknown member group {key!r}")
        for m in rows:
            kpid = str(_need(m, "kpid", str, where)).lower()
            casts.append(
                CastSnap(
                    name_raw=_spaces(str(m.get("name") or kpid)),
                    position=position,  # type: ignore[arg-type]
                    person_id=people.get(kpid),
                    source_member_id=kpid,
                )
            )
    kind = _motion_kind(code, motion)
    if kind == "override" or "2/3" in motion:
        threshold = "two_thirds_elected"
    elif kind in ("passage", "concurrence"):
        threshold = "majority_elected"  # Kan. Const. art. 2, sec. 13
    else:
        threshold = "majority_voting"
    return bill, VoteSnap(
        source_key=f"{SOURCE}:{apn}",
        chamber_id=chamber_id(_need(doc, "chamber", str, where), where),
        voted_on=voted_on,
        voted_at=None if stamp is None else stamp.replace(tzinfo=ZoneInfo(TZ)),
        motion=motion[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        threshold=threshold,  # type: ignore[arg-type]
        record_kind="roll_call",
        result=_result(motion),  # type: ignore[arg-type]
        reported_counts={k: int(v) for k, v in tally.items() if isinstance(v, int)},
        casts=tuple(casts),
    )
