"""Parse SUTRA pages: the event-date list and one measure's page."""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from datetime import date, datetime, time
from urllib.parse import parse_qs, urlsplit
from zoneinfo import ZoneInfo

from kestrel_ingest.adapters.pr_sutra import endpoints
from kestrel_ingest.adapters.pr_sutra.actions import (
    LAW,
    LOWER,
    UPPER,
    chamber_of,
    hearing_kind,
    kind_of,
)
from kestrel_ingest.adapters.pr_sutra.html import Node, parse_html
from kestrel_ingest.snapshot import (
    ActionSnap,
    BillSnapshot,
    HearingItemSnap,
    HearingSnap,
    SponsorSnap,
    VersionSnap,
    VoteSnap,
)

PR = "ocd-jurisdiction/country:us/territory:pr/government"

SOURCE = "pr-sutra"
TZ = "America/Puerto_Rico"

_MEASURE_HREF = re.compile(r"^/medidas/(\d+)$")


@dataclass(frozen=True)
class ListPage:
    ids: tuple[int, ...]  # SUTRA measure ids, in the page's order
    next_page: int | None  # the "Página Siguiente" link's page, None on the last page


def parse_list(body: bytes) -> ListPage:
    root = parse_html(body)
    ids: list[int] = []
    for ul in root.find_all("ul"):
        if ul.attrs.get("class") != "list-none":
            continue
        for a in ul.find_all("a"):
            m = _MEASURE_HREF.match(a.attrs.get("href", ""))
            if m and int(m[1]) not in ids:
                ids.append(int(m[1]))
    following: int | None = None
    for a in root.find_all("a"):
        if a.attrs.get("aria-label") == "Página Siguiente" and a.attrs.get("href"):
            page = parse_qs(urlsplit(a.attrs["href"]).query).get("page", [""])[0]
            if page.isdigit():
                following = int(page)
    return ListPage(tuple(ids), following)


# --- one measure's page ------------------------------------------------------------------------

# 'Proyecto de la Cámara (PC0164)': the measure's kind and its number.
_HEADING = re.compile(r"^(?P<kind>.+?)\s*\((?P<code>(?P<type>[A-Z]+)(?P<num>\d+))\)$")
_DATE = re.compile(r"^(\d{2})/(\d{2})/(\d{4})$")
_TIME = re.compile(r"^(\d{1,2}):(\d{2})\s*([AP]M)$", re.IGNORECASE)

# Measure types (the codes of SUTRA's "Tipo de Medida" list) and their Open Civic Data class.
# A code ending in C is the Cámara's; one ending in S, and NM, the Senado's.
BILL_TYPES: dict[str, str] = {
    "PC": "bill",  # Proyecto de la Cámara
    "PS": "bill",  # Proyecto del Senado
    "PRC": "bill",  # Plan de Reorganización (Cámara)
    "PRS": "bill",  # Plan de Reorganización (Senado)
    "RC": "resolution",  # Resolución de la Cámara
    "RS": "resolution",  # Resolución del Senado
    "RCC": "joint resolution",  # Resolución Conjunta de la Cámara
    "RCS": "joint resolution",  # Resolución Conjunta del Senado
    "RKC": "concurrent resolution",  # Resolución Concurrente de la Cámara
    "RKS": "concurrent resolution",  # Resolución Concurrente del Senado
    "NM": "appointment",  # Nombramiento
}
SIMPLE_RESOLUTIONS = frozenset({"RC", "RS"})  # one chamber's own measures

# Events whose document is the measure's text: the filed text, a report's marked-up text
# (entirillado), the final text sent to the other chamber, the enrolled text, and the law.
# A committee report, a vote record, or a notice is not a version.
_VERSION_EVENTS = re.compile(
    r"^(Radicad[oa]|Entirillado|Texto de Aprobaci[oó]n Final|Se dispone que sea enrolad|Ley \d)",
    re.IGNORECASE,
)
_MEDIA = {
    ".pdf": "application/pdf",
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
}
_VOTE_LABELS = {
    "Votos a favor": "aye",
    "Votos en contra": "nay",
    "Votos abstenidos": "abstain",
    "Votos ausentes": "absent",
}
# The authors tab is drawn in the browser from the page's embedded React payload, not in the
# HTML: each author is a link to `/legisladores/M-<member>-<measure>` with the name, then a
# second link with the role ('Autor', 'Co-Autor').
_PUSH = re.compile(r'self\.__next_f\.push\(\[1,(".*?")\]\)</script>', re.S)
_AUTHOR_NAME = re.compile(
    r'"href":"/legisladores/M-(\d+)-\d+","children":\[\[[^\]]*\],"\$undefined"," ","([^"]+)"\]'
)
_AUTHOR_ROLE = re.compile(
    r'"href":"/legisladores/M-(\d+)-\d+","className":"relative truncate hover:underline",'
    r'"children":"([^"]*)"'
)


class NotAMeasure(ValueError):
    """SUTRA answers an unused id with HTTP 200 and "Medida no encontrada"."""


@dataclass(frozen=True)
class Event:
    """One item of the Eventos tab, as published."""

    description: str
    on: date
    time: time | None
    committee: str | None
    documents: tuple[tuple[str, str], ...]  # (file name, path)
    votes: dict[str, int]  # 'aye', 'nay', 'abstain', 'absent', when the event gives a tally
    details: tuple[tuple[str, str], ...]  # any other 'Label: value' lines


def _date(text: str) -> date | None:
    m = _DATE.match(text.strip())
    return date(int(m[3]), int(m[1]), int(m[2])) if m else None


def _time(text: str) -> time | None:
    m = _TIME.match(text.strip())
    if not m:
        return None
    hour = int(m[1]) % 12 + (12 if m[3].upper() == "PM" else 0)
    return time(hour, int(m[2]))


def _labelled(root: Node) -> dict[str, str]:
    """The measure's header: 'Cuatrienio:', 'Fecha de Radicación:', 'Título:' and its value."""
    out: dict[str, str] = {}
    for strong in root.find_all("strong"):
        label = strong.text().rstrip(":").strip()
        holder = strong.parent
        while holder is not None and holder.tag == "span" and len(holder.children) == 1:
            holder = holder.parent
        if holder is None:
            continue
        value = holder.text()
        head = strong.text()
        if value.startswith(head):
            value = value[len(head) :].strip()
        out.setdefault(label, value)
    return out


def _event(li: Node) -> Event | None:
    h2 = li.find("h2")
    if h2 is None:
        return None
    description = h2.text()
    on: date | None = None
    at: time | None = None
    committee: str | None = None
    votes: dict[str, int] = {}
    details: list[tuple[str, str]] = []
    docs: list[tuple[str, str]] = []
    for a in li.find_all("a"):
        href = a.attrs.get("href", "")
        if href:
            docs.append((a.text(), href))
    for p in li.find_all("p"):
        if any(n.tag == "a" for n in _ancestors(p, li)):
            continue
        bold = next((s for s in p.iter() if "font-bold" in s.classes()), None)
        if bold is None:
            committee = committee or p.text() or None
            continue
        label = bold.text().rstrip(":").strip()
        value = p.text()[len(bold.text()) :].strip()
        if label == "Fecha":
            on = _date(value)
        elif label == "Hora":
            at = _time(value)
        elif label in _VOTE_LABELS and value.isdigit():
            votes[_VOTE_LABELS[label]] = int(value)
        else:
            details.append((label, value))
    if on is None:
        return None
    return Event(description, on, at, committee, tuple(docs), votes, tuple(details))


def _ancestors(node: Node, stop: Node) -> list[Node]:
    out: list[Node] = []
    cur = node.parent
    while cur is not None and cur is not stop:
        out.append(cur)
        cur = cur.parent
    return out


@dataclass(frozen=True)
class Measure:
    sutra_id: int
    kind: str  # 'Proyecto de la Cámara'
    bill_type: str  # 'PC'
    base_number: int
    cuatrienio: str  # '2025-2028'
    filed_on: date | None
    title: str
    events: tuple[Event, ...]
    authors: tuple[tuple[str, str, str], ...]  # (member id, name, role)


def _authors(body: bytes) -> tuple[tuple[str, str, str], ...]:
    text = "".join(json.loads(c) for c in _PUSH.findall(body.decode("utf-8", "replace")))
    names = _AUTHOR_NAME.findall(text)
    roles = _AUTHOR_ROLE.findall(text)
    out: list[tuple[str, str, str]] = []
    for i, (member, name) in enumerate(names):
        role = roles[i][1].strip() if i < len(roles) and roles[i][0] == member else ""
        out.append((member, " ".join(name.split()), role))
    return tuple(out)


def parse_measure(body: bytes, sutra_id: int) -> Measure:
    root = parse_html(body)
    heading = next((h.text() for h in root.find_all("h1") if _HEADING.match(h.text())), None)
    if heading is None:
        if "Medida no encontrada" in body.decode("utf-8", "replace"):
            raise NotAMeasure(f"SUTRA {sutra_id}: Medida no encontrada")
        raise ValueError(f"SUTRA {sutra_id}: no measure heading")
    m = _HEADING.match(heading)
    assert m is not None
    head = _labelled(root)
    events: list[Event] = []
    for ul in root.find_all("ul"):
        if ul.attrs.get("role") != "list":
            continue
        for li in ul.children:
            if isinstance(li, Node) and li.tag == "li":
                event = _event(li)
                if event is not None:
                    events.append(event)
    return Measure(
        sutra_id=sutra_id,
        kind=m["kind"],
        bill_type=m["type"],
        base_number=int(m["num"]),
        cuatrienio=head.get("Cuatrienio", ""),
        filed_on=_date(head.get("Fecha de Radicación", "")),
        title=head.get("Título", ""),
        events=tuple(events),
        authors=_authors(body),
    )


# --- the snapshot ------------------------------------------------------------------------------


def origin_chamber(bill_type: str) -> str:
    return LOWER if bill_type.endswith("C") else UPPER


def _slug(text: str) -> str:
    return hashlib.sha256(" ".join(text.lower().split()).encode()).hexdigest()[:12]


def _media(path: str) -> str | None:
    lower = path.lower()
    return next((m for ext, m in _MEDIA.items() if lower.endswith(ext)), None)


def _vote(
    m: Measure, e: Event, chamber: str | None, classes: tuple[str, ...], key: str
) -> VoteSnap | None:
    if chamber is None or not e.votes or not any(e.votes.values()):
        return None
    if "passage" in classes:
        kind, result = "passage", "pass"
    elif "concurrence" in classes:
        kind, result = "concurrence", "pass"
    elif "failure" in classes:
        kind, result = "passage", "fail"
    else:
        kind, result = "other", None
    return VoteSnap(
        source_key=key,
        chamber_id=chamber,
        voted_on=e.on,
        motion=e.description[:500],
        motion_kind=kind,  # type: ignore[arg-type]
        threshold="other",
        record_kind="roll_call",
        result=result,  # type: ignore[arg-type]
        reported_counts=dict(e.votes),
    )


def _hearing(m: Measure, e: Event, chamber: str | None, item: str) -> HearingSnap | None:
    if e.time is None:
        return None
    starts = datetime.combine(e.on, e.time, tzinfo=ZoneInfo(TZ))
    _, _, place = e.description.partition(":")
    place_key = e.description + (e.committee or "")
    return HearingSnap(
        source_key=f"{m.sutra_id}/{starts.isoformat()}/{_slug(place_key)}",
        chamber_id=chamber,
        committee_name=e.committee,
        kind="committee",
        starts_at=starts,
        location=" ".join(place.split()) or None,
        items=(HearingItemSnap(item_kind=item, description=e.description),),  # type: ignore[arg-type]
    )


def measure_snapshot(m: Measure) -> BillSnapshot:
    """The measure as a BillSnapshot. Events keep their Spanish text. Each event's chamber is the
    one its words name, else the chamber the measure is in (`actions.chamber_of`)."""
    if m.bill_type not in BILL_TYPES:
        raise NotAMeasure(f"SUTRA {m.sutra_id}: unknown measure type {m.bill_type}")
    origin = origin_chamber(m.bill_type)
    where = origin
    acts: list[ActionSnap] = []
    versions: list[VersionSnap] = []
    votes: list[VoteSnap] = []
    hearings: list[HearingSnap] = []
    seen: dict[str, int] = {}
    law: str | None = None
    for e in m.events:
        kind = kind_of(e.description)
        if kind.executive:
            chamber: str | None = None
        else:
            chamber, where = chamber_of(e.description, where, origin)
        committee = (
            e.committee
            if e.committee
            and kind.classes
            and ("referral-committee" in kind.classes or kind.actor == "committee")
            else None
        )
        acts.append(
            ActionSnap(
                acted_on=e.on,
                chamber_id=chamber,
                actor=kind.actor,
                description=e.description,
                classification=kind.classes,
                committee_ref=committee,
            )
        )
        found = LAW.match(e.description)
        if found:
            law = f"Ley {found[1]}"
        base = f"{m.sutra_id}/{e.on.isoformat()}/{_slug(e.description)}"
        seen[base] = seen.get(base, 0) + 1
        key = base if seen[base] == 1 else f"{base}/{seen[base]}"
        if _VERSION_EVENTS.search(e.description):
            for name, path in e.documents:
                versions.append(
                    VersionSnap(
                        source_version_key=path,
                        version_label=e.description,
                        note=name or None,
                        version_date=e.on,
                        url=endpoints.document(path),
                        media_type=_media(path),
                    )
                )
        vote = _vote(m, e, chamber, kind.classes, key)
        if vote is not None:
            votes.append(vote.model_copy(update={"day_seq": len(acts)}))
        item = hearing_kind(e.description)
        if item is not None:
            hearing = _hearing(m, e, chamber, item)
            if hearing is not None:
                hearings.append(hearing)
    sponsors = tuple(
        SponsorSnap(
            name_raw=name,
            kind="primary" if role.lower().startswith("autor") else "cosponsor",
            ordinal=i,
            source_member_id=member,
        )
        for i, (member, name, role) in enumerate(m.authors, start=1)
    )
    return BillSnapshot(
        source=SOURCE,
        source_key=f"{m.cuatrienio}/{m.bill_type}{m.base_number:04d}",
        jurisdiction_id=PR,
        session_identifier=m.cuatrienio,
        bill_type=m.bill_type,
        base_number=m.base_number,
        identifier=f"{m.bill_type} {m.base_number}",
        origin_chamber_id=origin,
        title=m.title or f"{m.kind} {m.bill_type}{m.base_number:04d}",
        classification=(BILL_TYPES[m.bill_type],),
        introduced_on=m.filed_on,
        session_law_cite=law,
        actions=tuple(acts),
        versions=_unique_versions(versions),
        sponsors=sponsors,
        votes=tuple(votes),
        hearings=tuple(hearings),
        simple_resolution=m.bill_type in SIMPLE_RESOLUTIONS,
    )


def _unique_versions(versions: list[VersionSnap]) -> tuple[VersionSnap, ...]:
    out: dict[str, VersionSnap] = {}
    for v in versions:
        out.setdefault(v.source_version_key, v)
    return tuple(out.values())
