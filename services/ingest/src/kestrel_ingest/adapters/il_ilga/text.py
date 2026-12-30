"""Illinois version text from the General Assembly's file repository (K-248, decision 0323).

    python -m kestrel_ingest.adapters.il_ilga.text [--minutes 55] [--assembly 104 ...]

Every Illinois version Kestrel holds links its printed PDF
(`https://ilga.gov/documents/legislation/104/HB/PDF/10400HB1016ham001.pdf`, on `ilga.gov`,
`www.ilga.gov` or `beta.ilga.gov`). The repository at `ftp.ilga.gov` (served over HTTPS) holds
the same document as HTML, one directory per assembly and bill type
(`/Legislation/104/HB/10400HB1016ham001.htm`). The HTML carries the PDF's own pages and margin
line numbers, so `read_html` gives the text with the same page and line table the PDF reading
gives; only the line breaks inside a paragraph differ, and diffs treat those as equal. Both hosts'
robots.txt ask for 10 seconds between requests, which `PoliteClient` keeps (rule 12).

* **Matching.** A file's name is the version's (`10400HB1016ham001`). It fills the versions whose
  PDF URL names the same assembly and document; the bill's type and number must equal the file
  name's (rule 6). A "latest version" link (`...lv.pdf`) names no document and matches nothing.
* **Listing.** Each run lists the newest assembly's directories, and an older assembly's only
  while one of its versions has no text. A listing row's time and size is the file's marker.
* **Reading.** A run reads the versions with no text, and the versions with text only of the
  bills whose files are new or changed in a listing (K-312, decision 0385).
* **Writing.** `text.bulk`, as for Texas: raw first (rule 3), `publish_texts`, jobs settled, a
  changed file replaces a text that differs, and no event (rules 4 and 5).
"""

from __future__ import annotations

import re
import sys
from collections import Counter
from collections.abc import Sequence
from datetime import UTC, datetime
from html.parser import HTMLParser
from typing import Any

from kestrel_ingest.adapters.il_ilga import parse
from kestrel_ingest.adapters.il_ilga.parse import FTP, IL
from kestrel_ingest.pipeline.adapter import Cursor
from kestrel_ingest.pipeline.runs import finish_run, load_cursor, save_cursor, start_run
from kestrel_ingest.text import bulk
from kestrel_ingest.text.fetch import TextStore
from kestrel_ingest.text.pdf_lines import BillText, PrintedLine

SOURCE = "il-ilga-text"

# `.../documents/legislation/104/HB/PDF/10400HB1016ham001.pdf`, any host.
_URL = re.compile(r"/documents/legislation/(\d+)/([A-Z]+)/PDF/(\d+00[A-Z]+\d{4}\w*)\.pdf$", re.I)
_FILE = re.compile(r"^(\d+)00([A-Z]+)(\d{4})(\w*)$", re.I)
_SUFFIX = re.compile(r"^(?:|eng|enr|[hs]am\d{3})$")
# '  1/9/2025  4:35 PM        13868 <A HREF="/Legislation/104/HB/10400HB1016.htm">10400HB...'
_ROW = re.compile(
    r"(\d{1,2}/\d{1,2}/\d{4})\s+(\d{1,2}:\d{2} [AP]M)\s+(\d+|&lt;dir&gt;)\s+"
    r'<A HREF="[^"]*">([^<]+)</A>',
    re.I,
)
_HEADING = re.compile(r"^(SEC\.|SECTION) \d")
_SPACES = re.compile(r"\s+")


def stem(name: str) -> str | None:
    """A document name in one spelling ('10400HB1016ham001'), or None for a name that is not a
    version's (a 'latest version' link, a public act)."""
    f = _FILE.match(name)
    if f is None or not _SUFFIX.match(f[4].lower()):
        return None
    return f"{f[1]}00{f[2].upper()}{f[3]}{f[4].lower()}"


def key(url: str) -> str | None:
    """The repository file a version URL names: '104/10400HB1016ham001'."""
    m = _URL.search(url)
    if m is None:
        return None
    s = stem(m[3])
    f = _FILE.match(m[3])
    if s is None or f is None or f[1] != m[1] or f[2].upper() != m[2].upper():
        return None
    return f"{m[1]}/{s}"


def listing(body: bytes) -> dict[str, str]:
    """A directory listing: file name -> marker (listed time and size)."""
    text = parse.decode(body)
    if "[To Parent Directory]" not in text:
        raise ValueError("not an ftp.ilga.gov directory listing")
    return {name: f"{d} {t} {size}" for d, t, size, name in _ROW.findall(text)}


def identity(found: Sequence[bulk.Target], doc: str) -> tuple[list[bulk.Target], int]:
    """The versions whose bill is the one the file names (rule 6), and how many were not."""
    m = _FILE.match(doc)
    if m is None:
        return [], len(found)
    ok = [t for t in found if t.bill_type == m[2].upper() and t.number == int(m[3])]
    return ok, len(found) - len(ok)


class _Pages(HTMLParser):
    """The numbered rows of each printed page. A page is a top-level `<table width="578">`; a
    numbered row is `<td class="number">N</td><td class="junk"></td><td class="xsl">...</td>`."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.depth = 0
        self.page = 0
        self.synopsis = False  # a bill's first page is its synopsis, with no numbered lines
        self.row: list[tuple[str, list[str], list[bool]]] | None = None
        self.cell: tuple[str, list[str], list[bool]] | None = None
        self.lines: list[tuple[int, int, str, bool]] = []  # page, number, raw text, centered

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        a = dict(attrs)
        if tag == "table":
            self.depth += 1
            if self.depth == 1 and a.get("width") == "578":
                self.page += 1
        elif tag == "tr" and self.depth == 1:
            self.row = []
        elif tag == "td" and self.depth == 1 and self.row is not None:
            if a.get("class") == "synopsis":
                self.synopsis = True
            self.cell = (a.get("class") or "", [], [False])
            self.row.append(self.cell)
        elif tag == "td" and a.get("class") == "synopsis":
            self.synopsis = True
        elif tag == "center" and self.cell is not None:
            self.cell[2][0] = True
        elif tag == "br" and self.cell is not None:
            self.cell[1].append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag == "table":
            if self.depth == 1:
                self._end_row()  # the last row of a file may not be closed
            self.depth -= 1
        elif tag == "td" and self.depth == 1:
            self.cell = None
        elif tag == "tr" and self.depth == 1:
            self._end_row()

    def handle_data(self, data: str) -> None:
        if self.cell is not None:
            self.cell[1].append(data)

    def _end_row(self) -> None:
        self.cell = None
        row, self.row = self.row, None
        if row and len(row) >= 3 and row[0][0] == "number":
            number = "".join(row[0][1]).strip()
            if number.isdigit():
                self.lines.append((self.page, int(number), "".join(row[2][1]), row[2][2][0]))


def read_html(body: bytes) -> BillText:
    """The text of a repository HTML file, with the printed PDF's pages and line numbers. A
    line starts a paragraph when it is indented, centered, follows a centered line, or is a
    section heading; otherwise it continues the last line as `pdf_lines.extract` joins them."""
    pages = _Pages()
    pages.feed(parse.decode(body))
    pages.close()
    shift = 1 if pages.synopsis else 0  # the PDF's cover page is not in the HTML's page tables
    parts: list[str] = []
    lines: list[PrintedLine] = []
    pos = 0
    after_center = False
    for page, number, raw, centered in pages.lines:
        first = raw.split("\n", 1)[0]
        text = _SPACES.sub(" ", raw.replace("\xa0", " ")).strip()
        if not text:
            continue
        if parts:
            new = (
                first.startswith(("\xa0\xa0", "  "))
                or centered
                or after_center
                or bool(_HEADING.match(text))
            )
            sep = "\n" if new else ("" if parts[-1].endswith("-") else " ")
            parts.append(sep)
            pos += len(sep)
        parts.append(text)
        lines.append(PrintedLine(page + shift, number, text, pos, pos + len(text)))
        pos += len(text)
        after_center = centered
    if not lines:
        raise ValueError("no numbered lines")
    return BillText("".join(parts), tuple(lines), pages.page + shift)


class Loader:
    """One run over the repository, on one paced client."""

    def __init__(
        self,
        conn: Any,
        store: TextStore,
        client: Any,
        run_id: int,
        counts: Counter[str],
        deadline: bulk.Deadline,
    ) -> None:
        self.conn, self.store, self.client, self.run_id = conn, store, client, run_id
        self.counts, self.deadline = counts, deadline
        self.errors: list[dict[str, str]] = []
        self.queue: list[tuple[bulk.Fetched, str]] = []  # (payload, marker)
        self.files: dict[str, str] = {}

    def assembly(
        self, ga: str, mine: dict[str, list[bulk.Target]], sessions: Sequence[str] = ()
    ) -> None:
        """List each bill type's directory of one assembly and fetch what it needs. `mine` holds
        the assembly's versions with no text; `sessions` are its session ids, whose versions with
        text are read for new or changed files only."""
        self.files = bulk.seen(self.conn, SOURCE, f"{FTP}/Legislation/{ga}/")
        held = {t.bill_type for ts in mine.values() for t in ts}
        types = sorted((held | bulk.types(self.conn, sessions, parse.TYPES)) & set(parse.TYPES))
        for bill_type in types:
            if self.deadline.passed():
                self.counts["stopped_at_deadline"] = 1
                return
            url = f"{FTP}/Legislation/{ga}/{bill_type}/"
            resp = self.client.get(url)
            if resp.status != 200:
                self.errors.append({"ref": url, "error": f"HTTP {resp.status}"})
                continue
            bulk.store_listing(
                self.conn, self.store, self.run_id, SOURCE, url, datetime.now(UTC), resp.body
            )
            self.counts["listings"] += 1
            self.directory(url, listing(resp.body), mine, ga, sessions)

    def directory(
        self,
        url: str,
        rows: dict[str, str],
        mine: dict[str, list[bulk.Target]],
        ga: str = "",
        sessions: Sequence[str] = (),
    ) -> None:
        mine = self.with_text(url, rows, mine, ga, sessions)
        known: dict[str, str] = {}
        for name, marker in sorted(rows.items()):
            if not name.lower().endswith(".htm"):
                continue
            doc = stem(name[:-4])
            if doc is None:
                continue
            found, wrong = identity(mine.get(doc, []), doc)
            self.counts["identity_mismatch"] += wrong
            if not found:
                continue
            file_url = url + name
            fetch, changed = bulk.wanted(found, marker, self.files.get(file_url))
            if not fetch:
                if self.files.get(file_url) != marker:
                    known[file_url] = marker
                continue
            if self.deadline.passed():
                self.counts["stopped_at_deadline"] = 1
                break
            resp = self.client.get(file_url)
            if resp.status != 200:
                self.counts["missing"] += 1
                self.errors.append({"ref": file_url, "error": f"HTTP {resp.status}"})
                continue
            self.counts["fetched"] += 1
            payload = bulk.Fetched(
                tuple(fetch),
                file_url,
                datetime.now(UTC),
                "text/html",
                resp.body,
                read_html,
                replace=changed,
            )
            self.queue.append((payload, marker))
            if len(self.queue) >= bulk.BATCH:
                self.flush()
        bulk.remember(self.conn, SOURCE, known)
        self.files.update(known)
        self.flush()

    def with_text(
        self,
        url: str,
        rows: dict[str, str],
        mine: dict[str, list[bulk.Target]],
        ga: str,
        sessions: Sequence[str],
    ) -> dict[str, list[bulk.Target]]:
        """`mine` with the versions that have text of the files new or changed in this listing:
        only those can be fetched again (`bulk.wanted`) or remembered."""
        bills: set[tuple[str, int]] = set()
        for name, marker in rows.items():
            doc = stem(name[:-4]) if name.lower().endswith(".htm") else None
            m = _FILE.match(doc) if doc else None
            if m is not None and self.files.get(url + name) != marker:
                bills.add((m[2].upper(), int(m[3])))
        extra = bulk.with_text(self.conn, IL, key, sessions, bills)
        if not extra:
            return mine
        out = {k: list(v) for k, v in mine.items()}
        for k, ts in extra.items():
            g, doc = k.split("/", 1)
            if g == ga:
                out.setdefault(doc, []).extend(ts)
        return out

    def flush(self) -> None:
        if not self.queue:
            return
        queue, self.queue = self.queue, []
        out = bulk.publish(
            self.conn,
            self.store,
            self.run_id,
            SOURCE,
            [f for f, _ in queue],
            self.counts,
            note=f"text from {SOURCE}",
        )
        self.errors += out.errors
        done = {f.source_url: m for f, m in queue if f.source_url not in out.failed}
        bulk.remember(self.conn, SOURCE, done)
        self.files.update(done)


def assemblies(found: dict[str, list[bulk.Target]]) -> dict[str, dict[str, list[bulk.Target]]]:
    """The targets by assembly ('104'), then by document ('10400HB1016ham001')."""
    out: dict[str, dict[str, list[bulk.Target]]] = {}
    for k, ts in found.items():
        ga, stem = k.split("/", 1)
        out.setdefault(ga, {}).setdefault(stem, []).extend(ts)
    return out


def assembly_sessions(sessions: Sequence[bulk.Session]) -> dict[str, list[str]]:
    """Session ids by assembly ('104th' and its special sessions are '104')."""
    out: dict[str, list[str]] = {}
    for s in sessions:
        m = re.match(r"\d+", s.identifier)
        if m is not None:
            out.setdefault(m[0], []).append(s.id)
    return out


def run(
    conn: Any,
    store: TextStore,
    client: Any,
    *,
    minutes: float = 55,
    only: Sequence[str] = (),
    deadline: bulk.Deadline | None = None,
) -> tuple[int, Counter[str], list[dict[str, str]]]:
    """One run. Returns the run id, its counts and its errors."""
    cursor = load_cursor(conn, SOURCE, IL).value
    run_id = start_run(conn, SOURCE, IL, "live" if cursor.get("runs") else "backfill")
    counts: Counter[str] = Counter()
    loader = Loader(conn, store, client, run_id, counts, deadline or bulk.Deadline(minutes))
    try:
        by_ga = assemblies(bulk.targets(conn, IL, key))
        sessions = assembly_sessions(bulk.sessions(conn, IL))
        order = sorted(set(by_ga) | set(sessions), key=int, reverse=True)
        for i, ga in enumerate(order):
            if only and ga not in only:
                continue
            mine = by_ga.get(ga, {})
            if i > 0 and not only and not mine:
                continue  # an older assembly is walked only while a version lacks text
            if loader.deadline.passed():
                counts["stopped_at_deadline"] = 1
                break
            loader.assembly(ga, mine, sessions.get(ga, []))
        loader.flush()
        cursor["runs"] = int(cursor.get("runs", 0)) + 1
        save_cursor(conn, SOURCE, IL, Cursor(cursor))
    except Exception as e:
        conn.rollback()
        finish_run(
            conn, run_id, "failed", dict(counts), [*loader.errors, {"ref": "run", "error": str(e)}]
        )
        raise
    finish_run(
        conn, run_id, "partial" if loader.errors else "succeeded", dict(counts), loader.errors
    )
    return run_id, counts, loader.errors


def main(argv: list[str]) -> int:
    args = list(argv)
    minutes = 55.0
    if "--minutes" in args:
        i = args.index("--minutes")
        minutes = float(args[i + 1])
        del args[i : i + 2]
    only = []
    while "--assembly" in args:
        i = args.index("--assembly")
        only.append(args[i + 1])
        del args[i : i + 2]
    if args:
        print(__doc__, file=sys.stderr)
        return 2
    from kestrel_ingest.db import connect
    from kestrel_ingest.fast.live import normalizer_url, raw_store
    from kestrel_ingest.http import PoliteClient, live_user_agent

    conn = connect(normalizer_url())
    try:
        run_id, counts, errors = run(
            conn, raw_store(), PoliteClient(live_user_agent()), minutes=minutes, only=only
        )
    finally:
        conn.close()
    print(f"run {run_id} {SOURCE}: {dict(counts)}")
    for error in errors[:50]:
        print(f"  {error['ref']}: {error['error']}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
