"""Illinois: the Illinois Administrative Code from the Joint Committee on Administrative Rules'
files on ftp.ilga.gov (K-973, decision 0870). The Illinois Register is not read: its official
site refuses robots, and JCAR's summaries of it are PDFs.

The server is a plain IIS tree, one folder per title and one `.html` file per section, with each
file's date and size in the listing, so only changed files are read again. A Part (the unit a
rule is adopted in) is the chapter here. ilga.gov's robots.txt asks for 10 seconds between
requests, on this host too, which `PoliteClient` obeys.

A file is named title (3 digits), part (5 digits), then the section; 'R' ends it.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

from kestrel_ingest.rules import state
from kestrel_ingest.rules.text import lines, scrub, scrub_body
from kestrel_ingest.statutes.wa_rcw import Entry, parse_listing

CODE = state.Code(
    code="iladm",
    jurisdiction_id=state.jurisdiction("il"),
    name="Illinois Administrative Code",
    short="Ill. Adm. Code",
    adapter="il-admin",
    zone="America/Chicago",
    home="https://www.ilga.gov/agencies/JCAR/AdminCode",
)
ROOT = "https://ftp.ilga.gov/JCAR/AdminCode/"
TITLES = f"{ROOT}titles.html"
_FILE = re.compile(r"^(\d{3})(\d{5})[0-9A-Za-z]+R\.html$")


class IlParseError(ValueError):
    pass


def _listing(ctx: state.Context, url: str) -> list[Entry] | None:
    """A directory listing, or None when it failed, was cut off (a missing line would read
    as a file the source dropped), or is headed by another folder's path."""
    raw = state.fetch(ctx, url)
    if raw is None:
        return None
    if b"</pre>" not in raw.payload.lower():
        ctx.fail(url, "listing cut off: no end of listing")
        return None
    if not _names_folder(raw.payload, url):
        ctx.fail(url, "not the listing of this folder")
        return None
    found: list[Entry] | None = state.parsed(ctx, url, lambda b: parse_listing(b, url), raw)
    return found


def _names_folder(payload: bytes, url: str) -> bool:
    """Whether the heading IIS prints ('ftp.ilga.gov - /JCAR/AdminCode/001/') is the folder
    asked for."""
    m = re.search(r"<h1>(.*?)</h1>", payload.decode("cp1252", "replace"), re.I | re.S)
    if m is None:
        return False
    named = unquote(html.unescape(m.group(1).partition(" - ")[2])).strip()
    return named.rstrip("/").lower() == unquote(urlsplit(url).path).rstrip("/").lower()


def parse_titles(payload: bytes) -> dict[int, str]:
    """Each title's name from titles.html."""
    text = html.unescape(re.sub(r"<[^>]+>", "\n", payload.decode("cp1252", "replace")))
    out = {}
    for line in text.split("\n"):
        m = re.match(r"\s*TITLE\s+(\d+):\s*(.+?)\s*$", line)
        if m:
            out[int(m.group(1))] = m.group(2)
    if not out:
        raise IlParseError("no titles")
    return out


@dataclass(frozen=True)
class Page:
    title: int
    part: str  # '100'
    part_name: str
    number: str  # '100.110' or '100.APPENDIX A'
    heading: str
    body: str
    history: str | None


_NUMBER = r"\d+(?:\.\d+)?\.(?:(?:APPENDIX|ILLUSTRATION|TABLE|EXHIBIT)\s+[0-9A-Z]+|[0-9]+[A-Za-z]?)"
_PIECE = re.compile(
    r"Section\s+\d+(?:\.\d+)?\.(ILLUSTRATION|EXHIBIT|TABLE)\s+([0-9A-Z]+)\b\s*(.*)$", re.I
)
_HEADING = re.compile(
    rf"TITLE\s+(\d+):.*?\bPART\s+(\d+(?:\.\d+)?)\s*(.*?)\s*SECTION\s+({_NUMBER})\s*(.*)$"
)
_HEAD_BLOCK = re.compile(r"<div[^>]*class=[\"']?heading[^>]*>(.*?)</div>", re.S | re.I)


def parse_page(payload: bytes) -> Page:
    text = payload.decode("cp1252", "replace")
    if "</html>" not in text.lower():
        raise IlParseError("page cut off")
    # Word wraps its source lines inside a paragraph: only tags end one.
    text = re.sub(r"[\r\n]+", " ", text)
    blocks = list(_HEAD_BLOCK.finditer(text))
    inside = " ".join(b.group(1) for b in blocks)
    head = _HEADING.search(" ".join(html.unescape(re.sub(r"<[^>]+>", " ", inside)).split()))
    if head is None:
        raise IlParseError("no title, part, and section heading")
    title, part, name, section, caps = head.groups()
    # The whole page sits in one layout cell, so only what follows the heading is read: the
    # cell's opening tags are left behind and its paragraphs stay apart.
    rest = lines(text[blocks[-1].end() :].encode("utf-8"))
    heading = caps
    # The body repeats the heading in the source's own capitals.
    if rest and (m := re.match(rf"(?:Section\s+)?{re.escape(section)}\b\s*(.*)$", rest[0], re.I)):
        rest = rest[1:]
        if m.group(1):
            heading = m.group(1)
        elif rest:
            heading, rest = rest[0], rest[1:]
        if "(" in caps and caps.rstrip().endswith(")") and not heading.rstrip().endswith(")"):
            heading = f"{heading} {caps[caps.rindex('(') :].title()}"
    # An appendix is published one illustration, exhibit, or table to a file, each under the
    # appendix's heading: the body's next line says which one it is.
    if "APPENDIX" in section and rest and (m := _PIECE.match(rest[0])):
        section = f"{section} {m.group(1).upper()} {m.group(2)}"
        heading, rest = m.group(3) or heading, rest[1:]
    history = [line for line in rest if line.startswith("(Source:")]
    body = [line for line in rest if not line.startswith("(Source:")]
    return Page(
        int(title),
        part,
        scrub(name),
        section,
        scrub(heading),
        scrub_body("\n".join(body)),
        "\n".join(history) or None,
    )


def statute_cites(text: str) -> list[str]:
    """'[5 ILCS 100]' and '[105 ILCS 5/2-3.64a-5]': the act a text names."""
    named = re.finditer(r"\[(\d+) ILCS (\d+)", text)
    found = {f"{m.group(1)} ILCS {m.group(2)}": None for m in named}
    return list(found)


def load_code(ctx: state.Context) -> None:
    root = _listing(ctx, ROOT)
    if root is None:
        return
    raw = state.fetch(ctx, TITLES)
    names = state.parsed(ctx, TITLES, parse_titles, raw)
    if names is None:
        return
    stored = _stored_files(ctx)
    listed: set[str] = set()
    for entry in root:
        if not entry.is_dir or not entry.name.isdigit():
            continue
        number = int(entry.name)
        title = state.Node("title", f"{number} Ill. Adm. Code", None, CODE.home, 0)
        listed.add(title.cite)
        if ctx.titles is None or str(number) in ctx.titles:
            _load_title(ctx, title, entry, names.get(number), stored)
    state.remove_titles(ctx, CODE, listed)


def _stored_files(ctx: state.Context) -> dict[str, tuple[str, str | None]]:
    """The live sections of the code, by their file's URL: (cite, stamp). Read once a run."""
    cur = ctx.conn.cursor()
    cur.execute(
        "select source_url, cite, source_stamp from core.rule_nodes where code = %s"
        " and level = 'section' and removed_at is null",
        (CODE.code,),
    )
    out = {r[0]: (r[1], r[2]) for r in cur.fetchall()}
    ctx.conn.commit()
    return out


def _load_title(
    ctx: state.Context,
    title: state.Node,
    entry: Entry,
    name: str | None,
    stored: dict[str, tuple[str, str | None]],
) -> None:
    files = _listing(ctx, entry.url)
    if files is None:
        return
    parts: dict[str, list[tuple[str, Entry]]] = {}
    for f in files:
        filename = f.url.rsplit("/", 1)[-1]
        m = _FILE.match(filename)
        if m and not f.is_dir:
            parts.setdefault(m.group(2), []).append((filename, f))
    listed_parts: set[str] = set()
    for key, members in sorted(parts.items()):
        cite = _load_part(ctx, title, name, key, members, stored)
        if cite:
            listed_parts.add(cite)
        else:
            ctx.failed = True
    if not ctx.failed:
        state.remove_children(ctx, CODE, title.cite, listed_parts)


def _part_of(cite: str) -> str:
    """'1 Ill. Adm. Code 100.110' -> '1 Ill. Adm. Code 100'."""
    head, _, number = cite.rpartition(" Code ")
    m = re.match(r"(\d+(?:\.\d+(?=\.))?)\.", number)
    return f"{head} Code {m.group(1)}" if m else cite


def _load_part(
    ctx: state.Context,
    title: state.Node,
    title_name: str | None,
    key: str,
    members: list[tuple[str, Entry]],
    stored: dict[str, tuple[str, str | None]],
) -> str | None:
    """Read and write one Part's changed files. Returns the Part's cite, or None when it could
    not be read."""
    stamp = state.short_hash("\n".join(f"{n} {f.stamp}" for n, f in sorted(members)).encode())
    due = [
        (n, f)
        for n, f in members
        if ctx.force or f.url not in stored or stored[f.url][1] != f.stamp
    ]
    kept = [stored[f.url][0] for _, f in members if f.url in stored]
    part_cite = _part_of(kept[0]) if kept else None
    have = ctx.known.get(part_cite) if part_cite else None
    if not ctx.force and not due and have is not None and have[0] == stamp and not have[2]:
        return part_cite
    if ctx.chapters is not None and str(int(key)) not in ctx.chapters:
        return part_cite or key
    if ctx.dry_run:
        ctx.run.counts["would_fetch"] += len(due)
        return part_cite or key
    pages: list[tuple[Entry, int, Page]] = []
    failed = False
    for _, f in due:
        raw = state.fetch(ctx, f.url)
        page = state.parsed(ctx, f.url, parse_page, raw)
        if page is None or raw is None:
            failed = True
        else:
            pages.append((f, raw.id, page))
    if failed:
        return None
    base = title.cite
    # Two files under one number would overwrite each other, and which of them is wrong is not
    # known, so the whole Part is refused. A file not read again holds its stored number.
    read = {f.url for f, _, _ in pages}
    numbered = {
        stored[f.url][0]: f.url for _, f in members if f.url in stored and f.url not in read
    }
    for f, _, page in pages:
        other = numbered.setdefault(f"{base} {page.number}", f.url)
        if other != f.url:
            ctx.fail(f.url, f"{page.number} is also in {other}")
            return None
    if pages:
        part_cite = f"{base} {pages[0][2].part}"
    if part_cite is None:
        ctx.fail(members[0][1].url, f"part {key} has no readable section")
        return None
    chapter = state.Node("chapter", part_cite, title.cite, members[0][1].url, 1)
    heading = pages[0][2].part_name if pages else None
    sections = []
    for f, raw_id, page in pages:
        cite = f"{base} {page.number}"
        node = state.Node("section", cite, part_cite, f.url, 2)
        repealed = None
        if re.search(r"\((?:REPEALED|RENUMBERED)\)\s*$", page.heading, re.I):
            repealed = page.history or page.heading
        refs = frozenset((c, "cites") for c in statute_cites(page.body))
        sections.append(
            state.Sec(
                node,
                page.heading or None,
                page.body,
                f.url,
                raw_id,
                history=page.history,
                refs=refs,
                stamp=f.stamp,
                repealed=repealed,
            )
        )
    listed = {s.node.cite for s in sections} | {
        stored[f.url][0] for _, f in members if f.url in stored and f.url not in read
    }
    ok = state.write_unit(
        ctx,
        CODE,
        state.Unit(chapter, heading, ROOT, stamp, [(title, title_name)], sections, listed),
    )
    return part_cite if ok else None
