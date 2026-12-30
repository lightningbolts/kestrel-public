"""Virginia: the Administrative Code from the Law Library's JSON API, and the Virginia Register of
Regulations from its RSS feed, issue contents, and notice pages (K-973, decision 0870).

The API has no change stamp, and law.lis.virginia.gov asks for 10 seconds between requests
(robots.txt, which `PoliteClient` obeys), so a section is not read again just to compare it. A
chapter's sections are read when its section list changed, or when a stored final or emergency
filing that names it has taken effect since. `--force` reads everything.

Virginia numbers a rule title-agency-chapter-section: '1VAC7-10-20'. Its tree is title '1VAC',
agency '1VAC7', chapter '1VAC7-10'.
"""

from __future__ import annotations

import functools
import html
import json
import re
from datetime import datetime
from typing import Any
from urllib.parse import quote

from kestrel_ingest.rules import state, store
from kestrel_ingest.rules.text import first_date, lines, scrub, scrub_body, written_time

CODE = state.Code(
    code="vac",
    jurisdiction_id=state.jurisdiction("va"),
    name="Virginia Administrative Code",
    short="VAC",
    adapter="va-vac",
    zone="America/New_York",
    home="https://law.lis.virginia.gov/admincode",
)
REGISTER = state.Code(
    code="vac",
    jurisdiction_id=state.jurisdiction("va"),
    name=CODE.name,
    short=CODE.short,
    adapter="va-register",
    zone=CODE.zone,
    home=CODE.home,
)
API = "https://law.lis.virginia.gov/api/"
PAGES = "https://law.lis.virginia.gov/admincode/"
FEED = "https://register.dls.virginia.gov/rss.aspx"
SITE = "https://register.dls.virginia.gov/"
JSON = {"Accept": "application/json"}


class VaParseError(ValueError):
    pass


def _named(value: dict[str, Any], field_: str, asked: tuple[str, ...]) -> None:
    """An answer names the title, agency, and chapter it is for. `asked` is those numbers."""
    at = ("TitleNumber", "AgencyNumber", "ChapterNumber").index(field_)
    if at < len(asked) and str(value[field_]) != asked[at]:
        raise VaParseError(f"not {field_} {asked[at]}: {value[field_]!r}")


def _entries(payload: bytes, asked: tuple[str, ...], *path: str) -> list[dict[str, Any]]:
    """The list at the end of an API answer: AgencyList[0].ChapterList and so on, from an
    answer for the numbers asked."""
    value: Any = json.loads(payload)
    _named(value, "TitleNumber", asked)
    for key in path:
        if key == "[0]":
            if len(value) != 1:
                raise VaParseError("not one entry")
            value = value[0]
            _named(value, "AgencyNumber" if "AgencyNumber" in value else "ChapterNumber", asked)
        else:
            value = value[key]
    if not isinstance(value, list):
        raise VaParseError(f"no {'.'.join(path)} list")
    found: list[dict[str, Any]] = value
    return found


def _field(value: str | None) -> str:
    return scrub_body("\n".join(lines((value or "").encode("utf-8"))))


def parse_section(
    payload: bytes, numbers: tuple[str, str, str], section: str
) -> tuple[str, str, str | None, str]:
    """(title, body, history, authority) of the details of the section asked for."""
    found = _entries(payload, numbers, "AgencyList", "[0]", "ChapterList", "[0]", "Sections")
    if len(found) != 1:
        raise VaParseError("not one section")
    s = found[0]
    if _number(str(s["SectionNumber"])) != _number(section):
        raise VaParseError(f"not section {section}: {s['SectionNumber']!r}")
    title = scrub(" ".join(lines((s.get("SectionTitle") or "").encode("utf-8"))))
    body = _field(s.get("Body"))
    if not title and not body:
        raise VaParseError("an empty section")
    return title, body, _field(s.get("HistoricalNote")) or None, _field(s.get("Authority"))


_CODE_SECTION = r"\d+(?:\.\d+)?-\d+(?:\.\d+)*(?::\d+)?"


def code_cites(text: str) -> list[str]:
    """The Code of Virginia sections an authority line names. A clause about another law (a
    federal act, the Acts of Assembly) is not read."""
    found: dict[str, None] = {}
    for clause in text.split(";"):
        if "§" not in clause or re.search(r"\b(U\.?S\.?C|federal|Act)\b", clause, re.I):
            if "Code of Virginia" not in clause:
                continue
        for number in re.findall(rf"(?<![-.\w]){_CODE_SECTION}", clause):
            found[f"Va. Code § {number}"] = None
    return list(found)


def _url(*parts: str) -> str:
    return API + "/".join(quote(p, safe=".:") for p in parts)


def _page(title: str, agency: str | None = None, chapter: str | None = None) -> str:
    url = f"{PAGES}title{title}/"
    if agency:
        url += f"agency{agency}/"
    if chapter:
        url += f"chapter{chapter}/"
    return url


def _number(section: str) -> tuple[str, str, str]:
    """'20' -> ('20', '0', '0'); '20.1' and '20:1' fill the point or colon part."""
    m = re.fullmatch(r"([0-9A-Za-z]+)(?:\.([0-9A-Za-z]+))?(?::([0-9A-Za-z]+))?", section)
    if not m:
        raise VaParseError(f"section number {section!r}")
    return m.group(1), m.group(2) or "0", m.group(3) or "0"


def _get_list(
    ctx: state.Context, url: str, asked: tuple[str, ...], *path: str
) -> list[dict[str, Any]] | None:
    raw = state.fetch(ctx, url, JSON)
    found: list[dict[str, Any]] | None = state.parsed(
        ctx, url, lambda b: _entries(b, asked, *path), raw
    )
    return found


def _effective(ctx: state.Context) -> dict[str, str]:
    """Each chapter's newest effective date in a stored final or emergency filing."""
    cur = ctx.conn.cursor()
    cur.execute(
        "select s.cite, max(f.effective_on) from core.rule_filing_sections s"
        " join core.rule_filings f on f.id = s.filing_id"
        " where s.code = %s and f.jurisdiction_id = %s and f.kind in ('final', 'emergency')"
        " and f.effective_on <= %s group by s.cite",
        (CODE.code, CODE.jurisdiction_id, ctx.as_of),
    )
    out: dict[str, str] = {}
    for cite, on in cur.fetchall():
        chapter = "-".join(cite.split("-")[:2])
        out[chapter] = max(out.get(chapter, ""), on.isoformat())
    ctx.conn.commit()
    return out


def load_code(ctx: state.Context) -> None:
    url = _url("AdministrativeCodeGetTitleListOfJson", "")
    titles = _get_list(ctx, url, ())  # the list itself: it names no number
    if titles is None:
        return
    effective = _effective(ctx)
    listed_titles: set[str] = set()
    for t in titles:
        number = str(t["TitleNumber"])
        title = state.Node("title", f"{number}VAC", None, _page(number), 0)
        listed_titles.add(title.cite)
        if ctx.titles is None or number in ctx.titles:
            _load_title(ctx, title, number, str(t["TitleName"]), effective)
    state.remove_titles(ctx, CODE, listed_titles)


def _load_title(
    ctx: state.Context,
    title: state.Node,
    number: str,
    title_name: str,
    effective: dict[str, str],
) -> None:
    url = _url("AdministrativeCodeGetAgencyListOfJson", number)
    agencies = _get_list(ctx, url, (number,), "AgencyList")
    if agencies is None:
        return
    listed: set[str] = set()
    for a in agencies:
        agency_number = str(a["AgencyNumber"])
        agency = state.Node(
            "chapter",
            f"{title.cite}{agency_number}",
            title.cite,
            _page(number, agency_number),
            1,
        )
        chapters = _get_list(
            ctx,
            _url("AdministrativeCodeChapterListOfJson", number, agency_number),
            (number, agency_number),
            "AgencyList",
            "[0]",
            "ChapterList",
        )
        listed.add(agency.cite)
        if chapters is None:
            continue
        parents = [(title, title_name), (agency, str(a["AgencyName"]))]
        _load_agency(ctx, parents, number, agency_number, chapters, effective)
    state.remove_children(ctx, CODE, title.cite, listed)


def _load_agency(
    ctx: state.Context,
    parents: list[tuple[state.Node, str]],
    title: str,
    agency: str,
    chapters: list[dict[str, Any]],
    effective: dict[str, str],
) -> None:
    parent = parents[-1][0]
    listed: set[str] = set()
    for c in chapters:
        number = str(c["ChapterNumber"])
        if number.lower() == "preface":
            continue
        chapter = state.Node(
            "chapter", f"{parent.cite}-{number}", parent.cite, _page(title, agency, number), 2
        )
        listed.add(chapter.cite)
        if ctx.chapters is None or number in ctx.chapters:
            _load_chapter(
                ctx, parents, chapter, (title, agency, number), str(c["ChapterName"]), effective
            )
    state.remove_children(ctx, CODE, parent.cite, listed)


def _load_chapter(
    ctx: state.Context,
    parents: list[tuple[state.Node, str]],
    chapter: state.Node,
    numbers: tuple[str, str, str],
    heading: str,
    effective: dict[str, str],
) -> None:
    url = _url("AdministrativeCodeGetSectionListOfJson", *numbers)
    listed_sections = _get_list(
        ctx, url, numbers, "AgencyList", "[0]", "ChapterList", "[0]", "Sections"
    )
    if listed_sections is None:
        return
    rows = [(str(s["SectionNumber"]), s.get("SectionTitle") or "") for s in listed_sections]
    stamp = state.short_hash(json.dumps([heading, rows]).encode())
    stamp = f"{stamp}:{effective.get(chapter.cite, '')}"
    have = ctx.known.get(chapter.cite)
    if not ctx.force and have is not None and have[0] == stamp and not have[2]:
        ctx.run.counts["chapters_unchanged"] += 1
        return
    if ctx.dry_run:
        ctx.run.counts["would_fetch"] += len(rows)
        return
    sections: list[state.Sec] = []
    failed = False
    for number, listed_title in rows:
        cite = f"{chapter.cite}-{number}"
        try:
            parts = _number(number)
        except VaParseError as err:
            ctx.fail(url, str(err))
            failed = True
            continue
        section_url = _url("AdministrativeCodeGetSectionDetailsJson", *numbers, *parts)
        raw = state.fetch(ctx, section_url, JSON)
        found = state.parsed(
            ctx, section_url, functools.partial(parse_section, numbers=numbers, section=number), raw
        )
        if found is None or raw is None:
            failed = True
            continue
        title, body, history, authority = found
        official = f"{chapter.official_url}section{number}/"
        node = state.Node("section", cite, chapter.cite, official, 3)
        repealed = None
        if re.search(r"\(Repealed\.?\)", title or listed_title, re.I) or body == "Repealed.":
            repealed = history or "Repealed."
        refs = frozenset((c, "authority") for c in code_cites(authority))
        sections.append(
            state.Sec(
                node,
                title or None,
                body,
                official,
                raw.id,
                history=history,
                refs=refs,
                repealed=repealed,
            )
        )
    if failed:
        return
    listed = {f"{chapter.cite}-{number}" for number, _ in rows}
    state.write_unit(
        ctx,
        CODE,
        state.Unit(chapter, heading, chapter.official_url, stamp, list(parents), sections, listed),
    )


# --- the register ------------------------------------------------------------------------------

_ISSUE = re.compile(r"Volume\s+(\d+),\s*Issue\s+(\d+)\s*-\s*\w+,\s*(\d{1,2}\s+\w{3}\s+\d{4})")


def parse_feed(payload: bytes) -> list[state.Issue]:
    out = []
    for m in _ISSUE.finditer(payload.decode("utf-8", "replace")):
        number = f"{int(m.group(1))}:{int(m.group(2)):02d}"
        on = datetime.strptime(m.group(3), "%d %b %Y").date()
        out.append(state.Issue(number, on, f"{SITE}toc.aspx?voliss={number}"))
    if not out:
        raise VaParseError("no issues in the feed")
    return out


def parse_contents(payload: bytes, issue: str) -> list[str]:
    """The ids of the notice pages that the contents of `issue` lists. The page names its own
    volume and issue."""
    text = payload.decode("utf-8", "replace")
    if "</html>" not in text.lower():
        raise VaParseError("contents cut off")
    named = re.search(r'id="ContentPlaceHolder1_VolIss" value="(\d+):(\d+)"', text)
    if not named or f"{int(named.group(1))}:{int(named.group(2)):02d}" != issue:
        raise VaParseError(f"not the contents of {issue}")
    ids = list(dict.fromkeys(re.findall(r"details\.aspx\?id=(\d+)", text)))
    return state.some(ids, "notices in the contents")


def _plain(fragment: str) -> str:
    return " ".join(html.unescape(re.sub(r"<[^>]+>", " ", fragment)).split())


def _div(text: str, name: str) -> str:
    m = re.search(rf'id="ContentPlaceHolder1_{name}"[^>]*>(.*?)</div>', text, re.S)
    return _plain(m.group(1)) if m else ""


def _kind(status: str) -> str:
    low = status.lower()
    if "withdr" in low:
        return "withdrawal"
    if "emergency" in low:
        return "emergency"
    if "intended regulatory action" in low:
        return "preproposal"
    if "fast" in low:
        return "expedited"
    if "reproposed" in low or "re-proposed" in low:
        return "supplemental"
    if low == "proposed" or low.startswith("proposed"):
        return "proposed"
    if low.startswith("final"):
        return "final"
    return "other"


_LABELS = (
    "Title of Regulation",
    "Titles of Regulations",
    "Statutory Authority",
    "Public Hearing Information",
    "Public Comment Deadline",
    "Effective Date",
    "Agency Contact",
    "Summary",
    "Basis",
    "Purpose",
    "Substance",
    "Issues",
)
_LABEL = re.compile(rf"^({'|'.join(_LABELS)})s?:\s*(.*)$", re.S)
_VAC = r"\d+VAC\d+-\d+(?:-\d+(?:[.:]\d+)*)?"
_ACTIONS = {"amending": "amends", "adding": "adds", "repealing": "repeals"}


def _paragraphs(text: str) -> list[str]:
    start = text.find("ContentPlaceHolder1_divDetails")
    end = text.find("ContentPlaceHolder1_divViewTOCFooter", start)
    if start < 0 or end < 0:
        raise VaParseError("not a notice page")
    found = re.findall(r"<p\b[^>]*>(.*?)</p>", text[start:end], re.S)
    return [p for p in (_plain(x) for x in found) if p]


def _labelled(paragraphs: list[str]) -> dict[str, list[str]]:
    """The paragraphs under each label, up to the next label or the rule text."""
    out: dict[str, list[str]] = {}
    label = None
    for p in paragraphs:
        m = _LABEL.match(p)
        if m:
            label = m.group(1).replace("Titles of Regulations", "Title of Regulation")
            out.setdefault(label, [])
            if m.group(2):
                out[label].append(m.group(2))
        elif re.match(rf"^{_VAC}\.", p):
            label = None
        elif label:
            out[label].append(p)
    return out


def cited_sections(titles: list[str]) -> list[tuple[str, str, str | None]]:
    """(cite, action, caption) from 'Title of Regulation' lines: the chapter, then each section
    under amending, adding, or repealing. A range gives its two ends."""
    out: dict[tuple[str, str], str | None] = {}
    for line in titles:
        head = re.match(rf"\s*({_VAC})\.\s*([^(]*)", line)
        if not head:
            continue
        chapter, caption = head.group(1), scrub(head.group(2).strip().rstrip(".")) or None
        parts = re.split(r"\b(amending|adding|repealing)\b", line[head.end() :])
        for word, segment in zip(parts[1::2], parts[2::2], strict=False):
            for cite in re.findall(_VAC, segment):
                out.setdefault((cite, _ACTIONS[word]), None)
        if not any(c.startswith(chapter) for c, _ in out):
            out[(chapter, "amends")] = caption
    return [(cite, action, caption) for (cite, action), caption in out.items()]


def _hearings(found: list[str]) -> tuple[state.Hearing, ...]:
    out = []
    for p in found:
        on = first_date(p)
        if on is None:
            continue
        place = re.split(r"\s+-\s+", p)
        where = scrub(" - ".join(place[2:])).rstrip(".") if len(place) > 2 else None
        out.append(state.Hearing(on, written_time(p), where or None))
    return tuple(out)


def title_case(name: str) -> str:
    """'DEPARTMENT OF HEALTH' -> 'Department of Health'."""
    words = name.title().split()
    small = {"Of", "And", "The", "For", "On", "In"}
    return " ".join(w.lower() if i and w in small else w for i, w in enumerate(words))


def parse_notice(payload: bytes, page_id: str, issue: state.Issue) -> state.Filing:
    text = payload.decode("utf-8", "replace")
    status = _div(text, "divStatus")
    agency = _div(text, "divDescription")
    act = _div(text, "divActNo")
    paragraphs = _paragraphs(text)
    if not status or not paragraphs:
        raise VaParseError("no status or text")
    found = _labelled(paragraphs)
    kind = _kind(status)
    titles = found.get("Title of Regulation", [])
    sections = cited_sections(titles)
    title = None
    if titles:
        m = re.match(rf"\s*({_VAC}\.\s*[^(]*)", titles[0])
        title = m.group(1).strip() if m else titles[0]
    if not title:
        page = re.search(r"<title>(.*?)</title>", text, re.S)
        heading = _plain(page.group(1)) if page else ""
        m = re.search(rf"\)\s*({_VAC}, .*?)\s+\w+ \d{{1,2}}, \d{{4}}$", heading)
        title = m.group(1) if m else None
    if not sections:
        sections = [(c, "mentions", None) for c in dict.fromkeys(re.findall(_VAC, title or ""))]
    summary = " ".join(found.get("Summary", [])) or None
    if summary is None and kind == "preproposal":
        summary = next((p for p in paragraphs if p.startswith("Notice is hereby given")), None)
    docket = re.search(r"VA\.R\. Doc\. No\.\s*(R\d+-\d+)", act)
    filed = re.search(r"Filed\s+(.+)$", act)
    comments = " ".join(found.get("Public Comment Deadline", []))
    effective = " ".join(found.get("Effective Date", []))
    return state.Filing(
        number=f"{issue.number}-{page_id}",
        issue=issue.number,
        kind=kind,
        source_kind=status,
        url=f"{SITE}details.aspx?id={page_id}",
        agency=title_case(agency) if agency else None,
        title=scrub(title) if title else None,
        summary=scrub(summary) if summary else None,
        filed_on=first_date(filed.group(1)) if filed else None,
        published_on=issue.published_on,
        comments_close_on=first_date(comments),
        effective_on=first_date(effective),
        sections=tuple(sections),
        statutes=tuple(
            (c, "authority") for c in code_cites(" ".join(found.get("Statutory Authority", [])))
        ),
        hearings=_hearings(found.get("Public Hearing Information", [])),
        chain=(docket.group(1),) if docket else (),
    )


def load_register(ctx: state.Context) -> None:
    raw = state.fetch(ctx, FEED)
    issues = state.parsed(ctx, FEED, parse_feed, raw)
    if issues is None:
        return
    cursor = state.read_cursor(ctx, REGISTER)
    before = dict(cursor)
    agencies = store.Agencies(ctx.conn, REGISTER.jurisdiction_id, ctx.run.id)
    ctx.conn.commit()
    for issue in state.due_issues(ctx, issues, cursor):
        if _load_issue(ctx, issue, agencies):
            state.mark_issue(cursor, issue.number)
            state.write_cursor(ctx, REGISTER, cursor, before)
            before = dict(cursor)
    state.finish_register(ctx)


def _load_issue(ctx: state.Context, issue: state.Issue, agencies: Any) -> bool:
    raw = state.fetch(ctx, issue.url)
    ids = state.parsed(ctx, issue.url, functools.partial(parse_contents, issue=issue.number), raw)
    if ids is None:
        return False
    numbers = {f"{issue.number}-{i}": i for i in ids}
    stored = set() if ctx.force else state.stored_filings(ctx, REGISTER, numbers)
    due = [(n, i) for n, i in numbers.items() if n not in stored]
    if ctx.dry_run:
        ctx.run.counts["would_fetch"] += len(due)
        return False
    ok = True
    fetched = []
    for _, page_id in due:
        url = f"{SITE}details.aspx?id={page_id}"
        page = state.fetch(ctx, url)
        filing = state.parsed(
            ctx, url, functools.partial(parse_notice, page_id=page_id, issue=issue), page
        )
        if filing is None or page is None:
            ok = False
        else:
            fetched.append((filing, page.id))
    for filing, raw_id in fetched:
        ok &= state.write_filing(ctx, REGISTER, filing, raw_id, agencies)
    ctx.conn.commit()
    return ok
