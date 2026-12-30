"""Iowa: the Iowa Administrative Code from the Legislature's chapter Word files, and the Iowa
Administrative Bulletin from the Word file of each rulemaking document (K-973, decision 0870).

The chapter files carry the date of the current biweekly publication in their names, and no
change stamp. A walk whose publication date equals the one the last whole walk saw stops after
one request; else every chapter file is read, and one whose bytes did not change is not parsed.

Iowa numbers a rule agency, em dash, chapter, rule: 11—4.1. The tree here is agency 'IAC 11',
chapter 'IAC 11-4', rule 'IAC 11-4.1', with a plain hyphen so a reader can type it.
"""

from __future__ import annotations

import functools
import html
import re
from dataclasses import dataclass
from datetime import date, time
from typing import Any
from urllib.parse import quote

from kestrel_ingest.rules import docx, state, store
from kestrel_ingest.rules.text import first_date, scrub, scrub_body, written_dates, written_time

CODE = state.Code(
    code="iac",
    jurisdiction_id=state.jurisdiction("ia"),
    name="Iowa Administrative Code",
    short="IAC",
    adapter="ia-iac",
    zone="America/Chicago",
    home="https://www.legis.iowa.gov/law/administrativeRules/agencies",
)
REGISTER = state.Code(
    code="iac",
    jurisdiction_id=CODE.jurisdiction_id,
    name=CODE.name,
    short=CODE.short,
    adapter="ia-bulletin",
    zone=CODE.zone,
    home=CODE.home,
)
SITE = "https://www.legis.iowa.gov"
AGENCIES = f"{SITE}/law/administrativeRules/agencies"
BULLETINS = f"{SITE}/law/administrativeRules/bulletinSupplementListings"


class IaParseError(ValueError):
    pass


def _plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _page(payload: bytes) -> str:
    text = payload.decode("utf-8", "replace")
    if "</html>" not in text.lower():
        raise IaParseError("page cut off")
    return text


def _rows(text: str) -> list[list[str]]:
    return [
        re.findall(r"<td[^>]*>(.*?)</td>", row, re.S)
        for row in re.findall(r"<tr[^>]*>(.*?)</tr>", text, re.S)
    ]


def _list(text: str, heading: str) -> str:
    """The whole list of a page whose heading is `heading` (a pattern), or an error."""
    if not re.search(rf"<h2>\s*{heading}\s*</h2>", text):
        raise IaParseError("not the page asked for")
    m = re.search(r'<table id="iacList"[^>]*>(.*?)</table>', text, re.S)
    if not m:
        raise IaParseError("no whole list")
    return m.group(1)


def parse_agencies(payload: bytes) -> tuple[date, list[tuple[str, str]]]:
    """The publication date and (number, name) of each agency."""
    heading = r"Iowa Administrative Code - \d\d/\d\d/\d{4} \(Official Edition\)"
    out: dict[str, str] = {}
    published = None
    for cells in _rows(_list(_page(payload), heading)):
        if len(cells) < 2:
            continue
        link = re.search(r"chapters\?agency=(\d+)&(?:amp;)?pubDate=(\d\d-\d\d-\d{4})", cells[1])
        if not link:
            continue
        out[link.group(1)] = re.sub(r"\s*\[\d+\]$", "", _plain(cells[0]))
        published = state.slash_day(link.group(2).replace("-", "/"))
    if not out or published is None:
        raise IaParseError("no agencies")
    return published, list(out.items())


def parse_chapters(payload: bytes, agency: str, published: date) -> list[tuple[str, str]]:
    """(chapter number, Word file URL) of each chapter of one agency that has a file, from the
    agency's list of that publication. Empty only when every chapter it lists is reserved."""
    text = _page(payload)
    found = _list(text, f"Iowa Administrative Code - {published:%m/%d/%Y}")
    if f"[{agency}] |" not in text:
        raise IaParseError(f"not agency {agency}")
    out = {}
    for m in re.finditer(rf'href="(/docs/iac/chapter/[\d-]+\.{agency}\.(\d+)\.rtf)"', found):
        out[m.group(2)] = SITE + m.group(1)
    if not out:
        chapters = [_plain(cells[0]) for cells in _rows(found) if len(cells) > 1]
        if not chapters or not all(re.match(r"Chapter \S+ Reserved\b", c) for c in chapters):
            raise IaParseError("no chapters")
    return list(out.items())


_RULE = re.compile(r"^(\d+)—(\d+)\.(\d+[A-Z]?)\s*\(([^)]*)\)\s*(.*)$")
_AFTER = re.compile(
    r"^(?:These rules (?:are|were)|This rule (?:is|was) intended|\[Filed|\d+—\d+\.\d+)"
)
_TITLE_END = re.compile(r"(?<!\bU)(?<!\bS)(?<!\bNo)(?<!\bsec)\.\s+(?=[A-Z“\"(\[]|Rescinded)")


@dataclass(frozen=True)
class Rule:
    number: str  # '11-4.1'
    title: str
    body: str
    history: str | None
    authority: tuple[str, ...]
    repealed: str | None


def authority_cites(inside: str) -> tuple[str, ...]:
    """'8A,22' and '17A.7' inside a rule's heading: the Iowa Code it is made under."""
    out = []
    for part in inside.split(","):
        part = part.strip()
        if re.fullmatch(r"\d+[A-Z]*", part):
            out.append(f"Iowa Code ch. {part}")
        elif re.fullmatch(r"\d+[A-Z]*\.\d+[A-Z]*", part):
            out.append(f"Iowa Code § {part}")
    return tuple(out)


def parse_chapter(payload: bytes, agency: str, chapter: str) -> tuple[str | None, list[Rule]]:
    """(heading, rules) of one chapter file."""
    paragraphs = [p.text for p in docx.paragraphs(payload)]
    heading = None
    named = False
    for i, text in enumerate(paragraphs[:10]):
        if re.fullmatch(rf"CHAPTER\s+{chapter}", text):
            named = True
            if i + 1 < len(paragraphs) and not _RULE.match(paragraphs[i + 1]):
                heading = paragraphs[i + 1]
            break
    if not named:
        raise IaParseError(f"not chapter {chapter}")
    found: list[dict[str, Any]] = []
    current: dict[str, Any] | None = None
    for text in paragraphs:
        m = _RULE.match(text)
        if m and m.group(1) == agency and m.group(2) == chapter:
            rest = m.group(5)
            end = _TITLE_END.search(rest)
            title = rest[: end.start() + 1] if end else rest
            body = rest[end.end() :] if end else ""
            current = {
                "number": f"{agency}-{chapter}.{m.group(3)}",
                "title": title.strip().rstrip("."),
                "body": [body] if body else [],
                "history": [],
                "authority": authority_cites(m.group(4)),
            }
            found.append(current)
        elif _AFTER.match(text):
            current = None
        elif current is not None:
            (current["history"] if text.startswith("[ARC") else current["body"]).append(text)
    if not found:
        raise IaParseError("no rules")
    rules = []
    for r in found:
        body = scrub_body("\n".join(r["body"]))
        history = "\n".join(r["history"]) or None
        repealed = body if len(r["body"]) <= 1 and body.startswith("Rescinded") else None
        rules.append(Rule(r["number"], scrub(r["title"]), body, history, r["authority"], repealed))
    return (scrub(heading) if heading else None), rules


def load_code(ctx: state.Context) -> None:
    raw = state.fetch(ctx, AGENCIES)
    found = state.parsed(ctx, AGENCIES, parse_agencies, raw)
    if found is None:
        return
    published, agencies = found
    currency = int(f"{published:%Y%m%d}")
    ctx.run.counts["published"] = currency
    loaded, last = store.last_complete_walk(ctx.conn, CODE.adapter)
    ctx.conn.commit()
    if loaded and last == currency and not (ctx.force or ctx.dry_run or ctx.partial):
        ctx.run.counts["walk_skipped"] = 1
        ctx.run.counts["walk_complete"] = 1
        return
    listed_titles: set[str] = set()
    for number, name in agencies:
        title = state.Node("title", f"IAC {number}", None, AGENCIES, 0)
        listed_titles.add(title.cite)
        if ctx.titles is None or number in ctx.titles:
            _load_agency(ctx, title, number, name, published)
    state.remove_titles(ctx, CODE, listed_titles)


def _load_agency(
    ctx: state.Context, title: state.Node, number: str, name: str, published: date
) -> None:
    url = f"{SITE}/law/administrativeRules/chapters?agency={number}&pubDate={published:%m-%d-%Y}"
    raw = state.fetch(ctx, url)
    chapters = state.parsed(ctx, url, lambda b: parse_chapters(b, number, published), raw)
    if chapters is None:
        return
    listed: set[str] = set()
    for chapter_number, file_url in chapters:
        chapter = state.Node("chapter", f"IAC {number}-{chapter_number}", title.cite, file_url, 1)
        listed.add(chapter.cite)
        if ctx.chapters is None or chapter_number in ctx.chapters:
            _load_chapter(ctx, title, name, chapter, number, chapter_number, file_url)
    # parse_chapters returns no chapter only for a list that shows it has none.
    state.remove_children(ctx, CODE, title.cite, listed, empty_proven=True)


def _load_chapter(
    ctx: state.Context,
    title: state.Node,
    name: str,
    chapter: state.Node,
    agency: str,
    number: str,
    url: str,
) -> None:
    if ctx.dry_run:
        ctx.run.counts["would_fetch"] += 1
        return
    raw = state.fetch(ctx, url)
    if raw is None:
        return
    stamp = state.short_hash(raw.payload)
    have = ctx.known.get(chapter.cite)
    if not ctx.force and have is not None and have[0] == stamp and not have[2]:
        ctx.run.counts["chapters_unchanged"] += 1
        return
    found = state.parsed(ctx, url, lambda b: parse_chapter(b, agency, number), raw)
    if found is None or raw is None:
        return
    heading, rules = found
    sections = []
    for r in rules:
        node = state.Node("section", f"IAC {r.number}", chapter.cite, url, 2)
        sections.append(
            state.Sec(
                node,
                r.title or None,
                r.body,
                url,
                raw.id,
                history=r.history,
                refs=frozenset((c, "authority") for c in r.authority),
                repealed=r.repealed,
            )
        )
    listed = {s.node.cite for s in sections}
    state.write_unit(
        ctx,
        CODE,
        state.Unit(chapter, heading, url, stamp, [(title, name)], sections, listed),
    )


# --- the bulletin ------------------------------------------------------------------------------


def parse_bulletins(payload: bytes) -> list[state.Issue]:
    """Each bulletin's publication date, from the links to its PDF."""
    out = {}
    for m in re.finditer(r"/docs/aco/bulletin/(\d\d)-(\d\d)-(\d{4})\.pdf", _page(payload)):
        month, day, year = (int(g) for g in m.groups())
        number = f"{m.group(3)}-{m.group(1)}-{m.group(2)}"
        printed = f"{m.group(1)}-{m.group(2)}-{m.group(3)}"
        url = f"{SITE}/law/administrativeRules/ruleMaking?pubDate={printed}"
        out[number] = state.Issue(number, date(year, month, day), url)
    if not out:
        raise IaParseError("no bulletins")
    return list(out.values())


@dataclass(frozen=True)
class Row:
    number: str  # 'ARC 0827D' or 'RA 26-414'
    agency: str
    type: str
    title: str
    url: str


def parse_documents(payload: bytes, published: date) -> list[Row]:
    """The documents with a Word file in the list of the bulletin published on that day."""
    out = []
    heading = f"Published Rulemaking Documents - {published:%m/%d/%Y}"
    for cells in _rows(_list(_page(payload), heading)):
        if len(cells) < 6:
            continue
        number = _plain(cells[0])
        file = next(
            (m.group(1) for c in cells[4:] for m in re.finditer(r'href="([^"]+\.rtf)"', c)), None
        )
        if not number or file is None:
            continue
        if not number.startswith(("RA ", "ARC ")):
            number = f"ARC {number}"
        agency = re.sub(r"\s*\[\d+\]$", "", _plain(cells[1]))
        url = SITE + quote(html.unescape(file), safe="/._-")
        out.append(Row(number, agency, _plain(cells[2]), _plain(cells[3]), url))
    return state.some(out, "documents in the bulletin")


def kind_of(type_: str) -> str:
    low = type_.lower()
    if "terminat" in low or "withdr" in low:
        return "withdrawal"
    if "emergency" in low:
        return "emergency"
    if "amended notice" in low:
        return "supplemental"
    if "notice of intended action" in low:
        return "proposed"
    if low.startswith("adopted"):
        return "final"
    if "regulatory analysis" in low:
        return "preproposal"
    return "other"


_HEADINGS = (
    "Legal Authority for Rulemaking",
    "State or Federal Law Implemented",
    "Purpose and Summary",
    "Public Comment and Changes to Rulemaking",
    "Adoption of Rulemaking",
    "Regulatory Analysis",
    "Public Comment",
    "Public Hearing",
    "Effective Date",
    "Fiscal Impact",
    "Jobs Impact",
    "Waivers",
    "Review by Administrative Rules Review Committee",
)


def _sections_of(paragraphs: list[str]) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    heading = None
    for p in paragraphs:
        if p in _HEADINGS:
            heading = p
            out.setdefault(heading, [])
        elif p.startswith(("The following rulemaking action", "ITEM ", "[Filed")):
            heading = None
        elif heading:
            out[heading].append(p)
    return out


def iowa_cites(text: str) -> list[str]:
    """'Iowa Code section 257.11B' and 'Iowa Code chapters 8A and 22'."""
    found: dict[str, None] = {}
    for m in re.finditer(
        r"Iowa Code (sections?|chapters?)\s+((?:\d+[A-Z]*(?:\.\d+[A-Z]*)?(?:\([^)]*\))*"
        r"(?:\s*,\s*(?:and\s+)?|\s+and\s+)?)+)",
        text,
    ):
        for number in re.findall(r"(?<![\w.(])\d+[A-Z]*(?:\.\d+[A-Z]*)?(?![\w)])", m.group(2)):
            chapter = m.group(1).startswith("chapter")
            found[f"Iowa Code ch. {number}" if chapter else f"Iowa Code § {number}"] = None
    return list(found)


def cited_rules(paragraphs: list[str]) -> list[tuple[str, str, str | None]]:
    """(cite, action, caption) from each ITEM line: the rule or chapter it names. A bare
    'subrule 20.4(3)' is in the agency the document's heading numbers."""
    out: dict[tuple[str, str], None] = {}
    agency = re.search(r"\[(\d+)\]", "\n".join(paragraphs[:4]))
    for p in paragraphs:
        m = re.match(r"ITEM\s+\d+\.\s+(.*)$", p)
        if not m:
            continue
        line = m.group(1)
        low = line.lower()
        if low.startswith("amend"):
            action = "amends"
        elif low.startswith("adopt"):
            action = "adds"
        elif low.startswith("rescind"):
            action = "amends" if "adopt" in low else "repeals"
        else:
            continue
        cites = [f"IAC {a}-{c}" for a, c in re.findall(r"(\d+)—Chapters?\s+(\d+)", line)]
        cites += [f"IAC {a}-{r}" for a, r in re.findall(r"(\d+)—(\d+\.\d+[A-Z]?)", line)]
        if not cites and agency:
            cites = [
                f"IAC {agency.group(1)}-{r}" for r in re.findall(r"\b(\d+\.\d+[A-Z]?)\(", line)
            ]
        for cite in cites:
            out[(cite, action)] = None
    return [(c, a, None) for c, a in out]


_HELD = re.compile(
    r"^(?:January|February|March|April|May|June|July|August|September|October|November|December)"
    r"\s+\d{1,2},\s*\d{4}"
)


def _start(text: str) -> time | None:
    """A hearing's start: '8 to 9 a.m.' starts at 8 in the morning."""
    m = re.search(r"\b(\d{1,2}(?::\d\d)?)\s*(?:to|-|–)\s*\d{1,2}(?::\d\d)?\s*([ap])\.?m", text)
    if m:
        start = written_time(f"{m.group(1)} {m.group(2)}.m.")
        end = written_time(text)
        if start is not None and end is not None and start > end:
            return written_time(f"{m.group(1)} a.m.")  # '11 to 12 noon', '11 to 1 p.m.'
        return start
    return written_time(text)


def _hearings(paragraphs: list[str]) -> tuple[state.Hearing, ...]:
    """Each date in the hearing table, with the room beside or below it."""
    out: list[state.Hearing] = []
    for i, p in enumerate(paragraphs):
        if not _HELD.match(p):
            continue
        when, _, where = p.partition(" | ")
        if not where and i + 1 < len(paragraphs) and not _HELD.match(paragraphs[i + 1]):
            where = paragraphs[i + 1]
        if where.startswith("Persons "):
            where = ""
        place = re.split(r"\s*(?:Via |Dial|Phone|https?:|meet\.)", where)[0].strip(" |")
        if (on := first_date(p)) is not None:
            out.append(state.Hearing(on, _start(when), scrub(place) or None))
    return tuple(out)


def parse_document(payload: bytes, row: Row, issue: state.Issue) -> state.Filing:
    paragraphs = [p.text for p in docx.paragraphs(payload)]
    if (
        not paragraphs
        or not any(row.number.split()[1] in p for p in paragraphs[:5])
        and (not row.number.startswith("RA "))
    ):
        raise IaParseError(f"not {row.number}")
    found = _sections_of(paragraphs)
    everything = "\n".join(paragraphs)
    kind = kind_of(row.type)
    filed = re.search(r"\[Filed\s+([\d/]+)", everything)
    published = re.search(r"\[Published\s+([\d/]+)", everything)
    effective = re.search(
        r"(?:will become|is|becomes?) effective (?:on )?([A-Z][a-z]+ \d{1,2}, \d{4})", everything
    )
    comment = " ".join(found.get("Public Comment", []))
    deadlines = written_dates(comment.split("Public hearing")[0])
    priors = list(dict.fromkeys(f"ARC {n}" for n in re.findall(r"as ARC (\d{4}[A-Z])", everything)))
    statutes = [
        (c, "authority")
        for c in iowa_cites(" ".join(found.get("Legal Authority for Rulemaking", [])))
    ] + [
        (c, "implements")
        for c in iowa_cites(" ".join(found.get("State or Federal Law Implemented", [])))
    ]
    summary = " ".join(found.get("Purpose and Summary", [])) or None
    return state.Filing(
        number=row.number,
        issue=issue.number,
        kind=kind,
        source_kind=row.type,
        url=row.url,
        agency=row.agency,
        title=scrub(row.title) or None,
        summary=scrub(summary) if summary else None,
        filed_on=state.slash_day(filed.group(1)) if filed else None,
        published_on=(state.slash_day(published.group(1)) if published else None)
        or issue.published_on,
        comments_close_on=max(deadlines) if deadlines else None,
        effective_on=first_date(effective.group(1)) if effective else None,
        sections=tuple(cited_rules(paragraphs)),
        statutes=tuple(statutes),
        hearings=_hearings(found.get("Public Hearing", [])),
        chain=tuple([*[p for p in priors if p != row.number], row.number]),
    )


def load_register(ctx: state.Context) -> None:
    raw = state.fetch(ctx, BULLETINS)
    issues = state.parsed(ctx, BULLETINS, parse_bulletins, raw)
    if issues is None:
        return
    cursor = state.read_cursor(ctx, REGISTER)
    before = dict(cursor)
    agencies = store.Agencies(ctx.conn, REGISTER.jurisdiction_id, ctx.run.id)
    ctx.conn.commit()
    for issue in state.due_issues(ctx, issues, cursor):
        if issue.published_on is not None and issue.published_on > ctx.as_of:
            continue
        if _load_issue(ctx, issue, agencies):
            state.mark_issue(cursor, issue.number)
            state.write_cursor(ctx, REGISTER, cursor, before)
            before = dict(cursor)
    state.finish_register(ctx)


def _load_issue(ctx: state.Context, issue: state.Issue, agencies: Any) -> bool:
    raw = state.fetch(ctx, issue.url)
    on = issue.published_on
    assert on is not None  # parse_bulletins dates every bulletin
    rows = state.parsed(ctx, issue.url, functools.partial(parse_documents, published=on), raw)
    if rows is None:
        return False
    stored = set() if ctx.force else state.stored_filings(ctx, REGISTER, [r.number for r in rows])
    due = [r for r in rows if r.number not in stored]
    if ctx.dry_run:
        ctx.run.counts["would_fetch"] += len(due)
        return False
    ok = True
    fetched = []
    for row in due:
        file = state.fetch(ctx, row.url)
        filing = state.parsed(
            ctx, row.url, functools.partial(parse_document, row=row, issue=issue), file
        )
        if filing is None or file is None:
            ok = False
        else:
            fetched.append((filing, file.id))
    for filing, raw_id in fetched:
        ok &= state.write_filing(ctx, REGISTER, filing, raw_id, agencies)
    ctx.conn.commit()
    return ok
