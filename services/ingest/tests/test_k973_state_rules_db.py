"""The state rule loads in the database (K-973, decision 0870): first loads, unchanged second
runs, before and after pairs, repeals, malformed files, and what is never stored.

Every load goes through `states.run_source` with the real `load.LiveGetter` and a fake HTTP
client that answers from the recorded files (fixtures/k973_state_rules), trimmed to what was
recorded. Each test runs on its own copy of the migrated database.
"""

from __future__ import annotations

import io
import json
import re
import uuid
import zipfile
from collections.abc import Iterator
from datetime import date
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.backfill.rawstore import DirStore
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.http import Response
from kestrel_ingest.rules import load, state, state_ia, state_il, state_la, state_va, states
from test_k07_live_db import DB, HOST, admin_sql

from scripts.testing import scratch_db as scratch_dbs

FIXTURES = Path(__file__).parent / "fixtures" / "k973_state_rules"
DAY = date(2026, 12, 23)
MODIFIED = "Fri, 14 Aug 2026 17:49:22 GMT"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


class FakeClient:
    def __init__(self, files: dict[str, bytes]) -> None:
        self.files = files
        self.modified: dict[str, str] = {}
        self.requests: list[str] = []
        self.heads: list[str] = []

    def get(self, url: str, *, headers: dict[str, str] | None = None) -> Response:
        self.requests.append(url)
        body = self.files.get(url)
        if body is None:
            return Response(url, 404, "text/html", b"<html>Not Found</html>")
        return Response(url, 200, "application/octet-stream", body)

    def head(self, url: str) -> Response:
        self.heads.append(url)
        return Response(url, 200, "text/html", b"", last_modified=self.modified.get(url, MODIFIED))


# --- the recorded sources, trimmed to what was recorded -----------------------------------------


def _api(*parts: str) -> str:
    return state_va.API + "/".join(parts)


def _va_entries(name: str, keep: int | None = None) -> bytes:
    data = json.loads(fixture(name))
    if keep is not None:
        chapter = data["AgencyList"][0]["ChapterList"][0]
        chapter["Sections"] = chapter["Sections"][:keep]
    return json.dumps(data).encode()


def va_code() -> dict[str, bytes]:
    titles = json.loads(fixture("va-titles.json"))[:1]
    agencies = json.loads(fixture("va-agencies-1.json"))
    agencies["AgencyList"] = agencies["AgencyList"][:1]
    files = {
        _api("AdministrativeCodeGetTitleListOfJson", ""): json.dumps(titles).encode(),
        _api("AdministrativeCodeGetAgencyListOfJson", "1"): json.dumps(agencies).encode(),
        _api("AdministrativeCodeChapterListOfJson", "1", "7"): _va_entries("va-chapters-1-7.json"),
        _api("AdministrativeCodeGetSectionListOfJson", "1", "7", "10"): _va_entries(
            "va-sections-1-7-10.json", keep=3
        ),
    }
    for n in ("10", "20", "30"):
        url = _api("AdministrativeCodeGetSectionDetailsJson", "1", "7", "10", n, "0", "0")
        files[url] = fixture(f"va-section-{n}.json")
    return files


def va_register() -> dict[str, bytes]:
    feed = fixture("va-register-rss.xml").decode()
    items = re.findall(r"(?s)<item>.*?</item>", feed)
    kept = next(i for i in items if "43:08" in i)
    ids = ("12602", "12603", "12611", "12615")
    toc = "".join(f'<a href="details.aspx?id={i}">x</a>' for i in ids)
    volume = '<input type="hidden" id="ContentPlaceHolder1_VolIss" value="43:08" />'
    files = {
        state_va.FEED: f"<rss><channel>{kept}</channel></rss>".encode(),
        f"{state_va.SITE}toc.aspx?voliss=43:08": f"<html>{volume}{toc}</html>".encode(),
    }
    for i in ids:
        files[f"{state_va.SITE}details.aspx?id={i}"] = fixture(f"va-filing-{i}.html")
    return files


_IA_CHAPTER = f"{state_ia.SITE}/docs/iac/chapter/12-23-2026.11.4.rtf"


def _ia_rows(name: str, keep: str) -> bytes:
    text = fixture(name).decode()
    return re.sub(
        r"(?s)<tr[^>]*>.*?</tr>",
        lambda m: m.group(0) if re.search(keep, m.group(0)) or "<th" in m.group(0) else "",
        text,
    ).encode()


def ia_code() -> dict[str, bytes]:
    chapters = f"{state_ia.SITE}/law/administrativeRules/chapters?agency=11&pubDate=12-23-2026"
    return {
        state_ia.AGENCIES: _ia_rows("ia-agencies.html", r"agency=11&"),
        chapters: _ia_rows("ia-chapters-11.html", r"11\.4\.rtf"),
        _IA_CHAPTER: fixture("ia-chapter-11-4.docx"),
    }


def ia_register() -> dict[str, bytes]:
    page = f"{state_ia.SITE}/law/administrativeRules/ruleMaking?pubDate=12-09-2026"
    arc = f"{state_ia.SITE}/docs/aco/arc/"
    return {
        state_ia.BULLETINS: b'<html><a href="/docs/aco/bulletin/12-09-2026.pdf">x</a></html>',
        page: _ia_rows("ia-rulemaking-12-09.html", r"0826D|0827D"),
        arc + "0826D.rtf": fixture("ia-arc-0826D.docx"),
        arc + "0827D.rtf": fixture("ia-arc-0827D.docx"),
    }


_IL_FILES = (
    "001001000A01000R.html",
    "001001000A01100R.html",
    "00100100ZZ9996aaR.html",
    "00100100ZZ9996abR.html",
    "001002300000010R.html",
)


def _iis(path: str, entries: list[tuple[str, str]]) -> bytes:
    """A listing as IIS prints it: the folder's own path heads it."""
    body = "".join(f'{stamp} <A HREF="{href}">{href}</A><br>' for href, stamp in entries)
    return f"<html><body><H1>ftp.ilga.gov - {path}</H1><hr><pre>{body}</pre></body></html>".encode()


def il_code(stamps: dict[str, str] | None = None) -> dict[str, bytes]:
    stamps = stamps or {}
    base = f"{state_il.ROOT}001/"
    files = {
        state_il.ROOT: _iis(
            "/JCAR/AdminCode/",
            [("/JCAR/AdminCode/001/", "7/1/2025  7:45 AM        &lt;dir&gt;")],
        ),
        state_il.TITLES: fixture("il-titles.html"),
        base: _iis(
            "/JCAR/AdminCode/001/",
            [
                (f"/JCAR/AdminCode/001/{n}", stamps.get(n, "4/14/2023 10:00 PM         2360"))
                for n in _IL_FILES
            ],
        ),
    }
    for n in _IL_FILES:
        files[base + n] = fixture(f"il-{n}")
    return files


_LA_FILE = "https://www.doa.la.gov/media/5drkgqoj/01v01-03.docx"
_LA_ISSUE = "https://www.doa.la.gov/media/1lrkr4q4/2608.docx"


def la_code() -> dict[str, bytes]:
    return {
        state_la.CODE.home: b'<html><a href="/media/5drkgqoj/01v01-03.docx">1</a></html>',
        _LA_FILE: fixture("la-title-01.docx"),
    }


def la_register() -> dict[str, bytes]:
    return {
        state_la.REGISTER_PAGE: b'<html><a href="/media/1lrkr4q4/2608.docx">August</a></html>',
        _LA_ISSUE: fixture("la-register-2608.docx"),
    }


CODES = {"va-vac": va_code, "ia-iac": ia_code, "il-admin": il_code, "la-lac": la_code}
REGISTERS = {
    "va-register": ("va-vac", va_register),
    "ia-bulletin": ("ia-iac", ia_register),
    "la-register": ("la-lac", la_register),
}


def rewrite_docx(payload: bytes, old: str, new: str) -> bytes:
    """The Word file with one piece of its document text replaced."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(payload)) as src, zipfile.ZipFile(out, "w") as dst:
        for name in src.namelist():
            data = src.read(name)
            if name == "word/document.xml":
                assert old.encode() in data, old
                data = data.replace(old.encode(), new.encode(), 1)
            dst.writestr(name, data)
    return out.getvalue()


# --- the database ------------------------------------------------------------------------------


@pytest.fixture
def conn() -> Iterator[Any]:
    name = f"{DB}_t{uuid.uuid4().hex[:8]}"
    admin_sql(f'create database "{name}" template "{DB}"')
    c = pg8000.dbapi.connect(
        host=HOST, database=name, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        for abbr, fips in (("va", "51"), ("ia", "19"), ("il", "17"), ("la", "22")):
            c.cursor().execute(
                "insert into core.jurisdictions (id, kind, name, abbr, fips, timezone,"
                " legislature_name) values (%s, 'state', %s, %s, %s, 'America/Chicago', 'x')"
                " on conflict do nothing",
                (state.jurisdiction(abbr), abbr, abbr, fips),
            )
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(name)


def rows(conn: Any, sql: str, *args: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, args)
    out = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return out


TABLES = (
    "core.rule_codes",
    "core.rule_nodes",
    "core.rule_texts",
    "core.rule_statute_refs",
    "core.agencies",
    "core.rulemakings",
    "core.rule_filings",
    "core.rule_filing_sections",
    "core.rule_filing_statutes",
    "core.rule_hearings",
    "core.rule_events",
    "ingest.cursors",
)


def versions(conn: Any) -> dict[str, list[tuple[Any, ...]]]:
    """Every row's version: any write, even of the same values, changes it."""
    return {t: sorted(rows(conn, f"select ctid::text, xmin::text from {t}")) for t in TABLES}


def events(conn: Any) -> list[tuple[str, str]]:
    return sorted(rows(conn, "select type, subject from core.rule_events"))


def run(
    conn: Any,
    tmp: Path,
    client: FakeClient,
    adapter: str,
    *,
    errors: bool = False,
    **options: Any,
) -> Run:
    kind = states.kind(conn, adapter, False)
    run = Run(conn, adapter, kind, states.SOURCES[adapter].code.jurisdiction_id)
    conn.commit()
    get = load.LiveGetter(conn, DirStore(tmp), run, adapter, client)
    states.run_source(
        conn, run, get, states.last_modified(run, client), adapter, today=DAY, **options
    )
    run.finish()
    conn.commit()
    assert bool(run.errors) is errors, run.errors
    return run


# --- first loads -------------------------------------------------------------------------------


@pytest.mark.parametrize("adapter", sorted(CODES))
def test_first_load_then_an_unchanged_run_writes_nothing(
    conn: Any, tmp_path: Path, adapter: str
) -> None:
    client = FakeClient(CODES[adapter]())
    first = run(conn, tmp_path, client, adapter)
    assert first.kind == "backfill" and first.counts["texts_added"] > 0
    assert events(conn) == []  # rule 5
    code = states.SOURCES[adapter].code.code
    (count,) = rows(conn, "select section_count from core.rule_codes where code = %s", code)
    (live,) = rows(
        conn,
        "select count(*) from core.rule_nodes where code = %s and level = 'section'"
        " and status = 'current' and removed_at is null",
        code,
    )
    assert count == live and live[0] > 0
    (top,) = rows(
        conn,
        "select sum(section_count) from core.rule_nodes where code = %s and depth = 0",
        code,
    )
    assert top[0] == live[0]
    before = versions(conn)
    second = run(conn, tmp_path, client, adapter)
    assert second.kind == "live"
    assert versions(conn) == before
    assert second.counts["texts_added"] == 0 and second.counts["walk_complete"] == 1


@pytest.mark.parametrize("adapter", sorted(REGISTERS))
def test_a_register_needs_its_code_then_loads_once(conn: Any, tmp_path: Path, adapter: str) -> None:
    code_adapter, files = REGISTERS[adapter]
    client = FakeClient({**CODES[code_adapter](), **files()})
    skipped = run(conn, tmp_path, client, adapter)
    assert skipped.counts["skipped_no_code"] == 1 and client.requests == []
    code = states.SOURCES[adapter].code.code
    assert rows(conn, "select count(*) from core.rule_codes where code = %s", code) == [(0,)]

    run(conn, tmp_path, client, code_adapter)
    first = run(conn, tmp_path, client, adapter)
    assert first.kind == "backfill" and first.counts["filings_added"] >= 2
    assert events(conn) == []
    before = versions(conn)
    requests = len(client.requests)
    second = run(conn, tmp_path, client, adapter)
    assert versions(conn) == before
    # The read issue is in the cursor, so only the list of issues is asked for.
    assert len(client.requests) == requests + 1
    assert second.counts["filings_added"] == 0


def test_register_filings_keep_their_kinds_dates_and_links(conn: Any, tmp_path: Path) -> None:
    client = FakeClient({**va_code(), **va_register(), **ia_code(), **ia_register()})
    for adapter in ("va-vac", "va-register", "ia-iac", "ia-bulletin"):
        run(conn, tmp_path, client, adapter)
    assert rows(
        conn,
        "select document_number, kind, filed_on, effective_on from core.rule_filings"
        " where document_number in ('43:08-12603', 'ARC 0826D') order by 1",
    ) == [
        ("43:08-12603", "final", date(2026, 11, 4), date(2026, 12, 1)),
        ("ARC 0826D", "final", date(2026, 11, 18), date(2027, 1, 13)),
    ]
    assert rows(
        conn,
        "select r.key, r.stage, r.filing_count from core.rulemakings r"
        " where r.key in ('R27-8765', 'ARC 0642D') order by 1",
    ) == [("ARC 0642D", "final", 1), ("R27-8765", "final", 1)]
    assert rows(
        conn,
        "select s.cite, s.kind from core.rule_filing_statutes s join core.rule_filings f"
        " on f.id = s.filing_id where f.document_number = '43:08-12603' order by 1",
    ) == [("Va. Code § 4.1-103", "authority"), ("Va. Code § 4.1-111", "authority")]


# --- before and after --------------------------------------------------------------------------


def test_virginia_changes_write_exactly_their_events(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(va_code())
    run(conn, tmp_path, client, "va-vac")
    listing = _api("AdministrativeCodeGetSectionListOfJson", "1", "7", "10")
    detail = _api("AdministrativeCodeGetSectionDetailsJson", "1", "7", "10", "20", "0", "0")
    changed = json.loads(client.files[detail])
    section = changed["AgencyList"][0]["ChapterList"][0]["Sections"][0]
    section["Body"] = "<p>Days are counted as calendar days.</p>"
    client.files[detail] = json.dumps(changed).encode()

    # No sign of the change: the section list is the same, so no section is read.
    requests = len(client.requests)
    run(conn, tmp_path, client, "va-vac")
    assert events(conn) == [] and detail not in client.requests[requests:]

    listed = json.loads(client.files[listing])
    listed["AgencyList"][0]["ChapterList"][0]["Sections"][1]["SectionTitle"] = "Time"
    client.files[listing] = json.dumps(listed).encode()
    run(conn, tmp_path, client, "va-vac")
    assert events(conn) == [("section.changed", "1VAC7-10-20")]


def test_a_virginia_final_rule_in_effect_reads_its_chapter_again(conn: Any, tmp_path: Path) -> None:
    client = FakeClient({**va_code(), **va_register()})
    run(conn, tmp_path, client, "va-vac")
    final = client.files[f"{state_va.SITE}details.aspx?id=12603"].decode()
    final = final.replace("3VAC5-10-30", "1VAC7-10-30").replace("3VAC5-10.", "1VAC7-10.")
    client.files[f"{state_va.SITE}details.aspx?id=12603"] = final.encode()
    run(conn, tmp_path, client, "va-register")
    detail = _api("AdministrativeCodeGetSectionDetailsJson", "1", "7", "10", "30", "0", "0")
    requests = len(client.requests)
    run(conn, tmp_path, client, "va-vac")
    assert detail in client.requests[requests:]


def test_iowa_change_repeal_and_new_rule(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(ia_code())
    run(conn, tmp_path, client, "ia-iac")
    assert rows(
        conn,
        "select status, disposition is not null from core.rule_nodes where cite = 'IAC 11-4.2'",
    ) == [("repealed", True)]
    assert rows(conn, "select count(*) from core.rule_texts where cite = 'IAC 11-4.2'") == [(0,)]

    payload = rewrite_docx(client.files[_IA_CHAPTER], "As used in this chapter", "In this chapter")
    client.files[_IA_CHAPTER] = payload
    # The same publication date: the walk stops after the agency list.
    requests = len(client.requests)
    skipped = run(conn, tmp_path, client, "ia-iac")
    assert skipped.counts["walk_skipped"] == 1 and len(client.requests) == requests + 1

    run(conn, tmp_path, client, "ia-iac", force=True)
    assert events(conn) == [("section.changed", "IAC 11-4.1")]


def test_iowa_a_rule_rescinded(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(ia_code())
    run(conn, tmp_path, client, "ia-iac")
    rule = state_ia.Rule("11-4.1", "Definitions", "Rescinded.", None, (), "Rescinded.")
    real = state_ia.parse_chapter

    def rescinded(payload: bytes, agency: str, chapter: str) -> Any:
        heading, rules = real(payload, agency, chapter)
        return heading, [rule, *rules[1:]]

    state_ia.parse_chapter = rescinded
    try:
        run(conn, tmp_path, client, "ia-iac", force=True)
    finally:
        state_ia.parse_chapter = real
    assert events(conn) == [("section.repealed", "IAC 11-4.1")]


def test_illinois_reads_only_a_changed_file(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(il_code())
    run(conn, tmp_path, client, "il-admin")
    name = "001001000A01000R.html"
    url = f"{state_il.ROOT}001/{name}"
    client.files = il_code({name: "12/20/2026 10:00 PM         2361"})
    client.files[url] = client.files[url].replace(b"in codified", b"in the codified")
    assert client.files[url] != fixture(f"il-{name}")
    client.requests.clear()
    run(conn, tmp_path, client, "il-admin")
    assert events(conn) == [("section.changed", "1 Ill. Adm. Code 100.100")]
    assert [u for u in client.requests if u.endswith("R.html")] == [url]


def test_louisiana_change_is_found_by_the_files_stamp(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(la_code())
    run(conn, tmp_path, client, "la-lac")
    requests = len(client.requests)
    second = run(conn, tmp_path, client, "la-lac")
    assert second.counts["files_unchanged"] == 1 and len(client.requests) == requests + 1
    client.files[_LA_FILE] = rewrite_docx(
        client.files[_LA_FILE], "official legal codification published", "official code published"
    )
    client.modified[_LA_FILE] = "Wed, 16 Dec 2026 10:00:00 GMT"
    run(conn, tmp_path, client, "la-lac")
    assert events(conn) == [("section.changed", "LAC 1:I.101")]


# --- malformed, removed, never stored ----------------------------------------------------------


@pytest.mark.parametrize(
    "adapter, url",
    [
        ("va-vac", _api("AdministrativeCodeGetSectionDetailsJson", "1/7/10/20/0/0")),
        ("ia-iac", _IA_CHAPTER),
        ("il-admin", f"{state_il.ROOT}001/001001000A01100R.html"),
        ("la-lac", _LA_FILE),
    ],
)
def test_a_malformed_file_leaves_the_chapter_as_it_was(
    conn: Any, tmp_path: Path, adapter: str, url: str
) -> None:
    client = FakeClient(CODES[adapter]())
    run(conn, tmp_path, client, adapter)
    nodes = rows(conn, "select cite, heading, status, removed_at from core.rule_nodes order by 1")
    texts = rows(conn, "select cite, sha256 from core.rule_texts order by 1")
    client.files[url] = client.files[url][:200]
    run(conn, tmp_path, client, adapter, errors=True, force=True)
    assert nodes == rows(
        conn, "select cite, heading, status, removed_at from core.rule_nodes order by 1"
    )
    assert texts == rows(conn, "select cite, sha256 from core.rule_texts order by 1")
    assert events(conn) == []


def test_a_dropped_section_is_removed_and_a_large_drop_is_refused(
    conn: Any, tmp_path: Path
) -> None:
    client = FakeClient(va_code())
    run(conn, tmp_path, client, "va-vac")
    listing = _api("AdministrativeCodeGetSectionListOfJson", "1", "7", "10")
    client.files[listing] = _va_entries("va-sections-1-7-10.json", keep=2)
    run(conn, tmp_path, client, "va-vac")
    assert rows(
        conn, "select cite from core.rule_nodes where removed_at is not null order by 1"
    ) == [("1VAC7-10-30",)]

    client = FakeClient(la_code())
    run(conn, tmp_path, client, "la-lac")
    real = state_la.parse_code

    def cut(payload: bytes, number: int) -> Any:
        title = real(payload, number)
        longest = max(title.chapters, key=lambda c: len(c.sections))
        longest.sections = longest.sections[:1]
        return title

    state_la.parse_code = cut
    try:
        refused = run(conn, tmp_path, client, "la-lac", errors=True, force=True)
    finally:
        state_la.parse_code = real
    assert "refused to remove" in refused.errors[0]["message"]
    assert rows(
        conn,
        "select count(*) from core.rule_nodes where code = 'lac' and removed_at is not null",
    ) == [(0,)]


def test_no_contact_detail_or_louisiana_note_is_stored(conn: Any, tmp_path: Path) -> None:
    sources: dict[str, bytes] = {}
    for files in (va_code, va_register, ia_code, ia_register, la_code, la_register, il_code):
        sources.update(files())
    client = FakeClient(sources)

    def everything() -> set[str]:
        return {
            r[0]
            for table in TABLES[:-1]
            for r in rows(conn, f"select to_jsonb(t)::text from {table} t")
        }

    others = everything()  # a database may hold other rules before this test
    for adapter in states.SOURCES:
        run(conn, tmp_path, client, adapter)
    stored = [
        re.sub(r'"(?:sha256|content_hash|id|filing_id|[a-z_]+_id)": ?"[^"]*"', "", r)
        for r in everything() - others
    ]
    text = "\n".join(stored)
    assert len(stored) > 200
    assert not re.search(r"[\w.+-]+@[\w-]+\.\w+", text)
    assert not re.search(r"(?<![\w.-])(?:\(\d{3}\)\s*|\d{3}[.-])\d{3}[.-]\d{4}(?![\w-])", text)
    for name in ("Katherine Heitz", "Pamela Miles", "Kelli Moss", "Thomas A. Mayes"):
        assert name not in text
    assert "HISTORICAL NOTE" not in text and "AUTHORITY NOTE:" not in text
    assert "<p" not in text and "</" not in text
    assert events(conn) == []


def test_illinois_chapters_names_parts(conn: Any, tmp_path: Path) -> None:
    run(conn, tmp_path, FakeClient(il_code()), "il-admin", chapters={"100"})
    assert rows(
        conn,
        "select cite from core.rule_nodes where code = 'iladm' and level = 'chapter'",
    ) == [("1 Ill. Adm. Code 100",)]


# --- an answer that does not prove it is the page asked for changes nothing ---------------------

_VA_TITLES = _api("AdministrativeCodeGetTitleListOfJson", "")
_VA_AGENCIES = _api("AdministrativeCodeGetAgencyListOfJson", "1")
_VA_CHAPTERS = _api("AdministrativeCodeChapterListOfJson", "1", "7")
_VA_SECTIONS = _api("AdministrativeCodeGetSectionListOfJson", "1", "7", "10")
_MAINTENANCE = b"<html><body><h2>Down for maintenance</h2></body></html>"


def stored_code(conn: Any) -> list[list[tuple[Any, ...]]]:
    return [
        rows(conn, "select cite, heading, status, removed_at from core.rule_nodes order by 1"),
        rows(conn, "select cite, sha256 from core.rule_texts order by 1"),
        rows(conn, "select cite, statute_cite from core.rule_statute_refs order by 1, 2"),
    ]


def _emptied(payload: bytes, key: str) -> bytes:
    data = json.loads(payload)
    node = data
    while key not in node:
        node = (node.get("AgencyList") or node.get("ChapterList"))[0]
    node[key] = []
    return json.dumps(data).encode()


@pytest.mark.parametrize(
    "url, key",
    [
        (_VA_TITLES, None),
        (_VA_AGENCIES, "AgencyList"),
        (_VA_CHAPTERS, "ChapterList"),
        (_VA_SECTIONS, "Sections"),
    ],
)
def test_an_empty_virginia_listing_removes_nothing(
    conn: Any, tmp_path: Path, url: str, key: str | None
) -> None:
    client = FakeClient(va_code())
    run(conn, tmp_path, client, "va-vac")
    before = stored_code(conn)
    client.files[url] = b"[]" if key is None else _emptied(client.files[url], key)
    refused = run(conn, tmp_path, client, "va-vac", errors=True, force=True)
    assert stored_code(conn) == before
    assert "walk_complete" not in refused.counts
    assert events(conn) == []


def test_an_empty_list_on_a_first_load_stores_nothing_for_it(conn: Any, tmp_path: Path) -> None:
    client = FakeClient(va_code())
    client.files[_VA_SECTIONS] = _emptied(client.files[_VA_SECTIONS], "Sections")
    run(conn, tmp_path, client, "va-vac")
    assert rows(conn, "select count(*) from core.rule_nodes where cite = '1VAC7-10'") == [(0,)]
    # The sections arrive later: they are history, not new rules.
    client.files = va_code()
    run(conn, tmp_path, client, "va-vac")
    assert events(conn) == []
    assert rows(conn, "select count(*) from core.rule_texts where code = 'vac'") == [(3,)]


@pytest.mark.parametrize(
    "url", [_VA_AGENCIES, _VA_CHAPTERS, _VA_SECTIONS], ids=["agencies", "chapters", "sections"]
)
def test_a_virginia_listing_of_another_title_changes_nothing(
    conn: Any, tmp_path: Path, url: str
) -> None:
    client = FakeClient(va_code())
    run(conn, tmp_path, client, "va-vac")
    before = stored_code(conn)
    data = json.loads(client.files[url])
    data["TitleNumber"] = "2"
    client.files[url] = json.dumps(data).encode()
    run(conn, tmp_path, client, "va-vac", errors=True, force=True)
    assert stored_code(conn) == before


@pytest.mark.parametrize("other", ["10", "30"])
def test_virginia_details_of_another_section_are_not_stored(
    conn: Any, tmp_path: Path, other: str
) -> None:
    client = FakeClient(va_code())
    run(conn, tmp_path, client, "va-vac")
    before = stored_code(conn)
    detail = _api("AdministrativeCodeGetSectionDetailsJson", "1", "7", "10", "20", "0", "0")
    wrong = json.loads(fixture(f"va-section-{other}.json"))
    wrong["AgencyList"][0]["ChapterList"][0]["Sections"][0]["SectionTitle"] = "X (Repealed)"
    client.files[detail] = json.dumps(wrong).encode()
    run(conn, tmp_path, client, "va-vac", errors=True, force=True)
    assert stored_code(conn) == before
    assert events(conn) == []


_IA_CHAPTER_LIST = f"{state_ia.SITE}/law/administrativeRules/chapters?agency=11&pubDate=12-23-2026"


def _ia_republished(files: dict[str, bytes]) -> dict[str, bytes]:
    """The next publication: every page names the new date."""
    out = {}
    for url, body in files.items():
        if url != _IA_CHAPTER:
            body = body.replace(b"12-23-2026", b"01-06-2027").replace(b"12/23/2026", b"01/06/2027")
        out[url.replace("12-23-2026", "01-06-2027")] = body
    return out


@pytest.mark.parametrize(
    "page",
    [
        _MAINTENANCE,
        b"cut",  # the right page without its list
        b"other-agency",
    ],
)
def test_an_iowa_page_that_is_not_the_chapter_list_removes_nothing(
    conn: Any, tmp_path: Path, page: bytes
) -> None:
    client = FakeClient(ia_code())
    run(conn, tmp_path, client, "ia-iac")
    before = stored_code(conn)
    client.files = _ia_republished(ia_code())
    url = _IA_CHAPTER_LIST.replace("12-23-2026", "01-06-2027")
    real = client.files[url]
    if page == b"cut":
        page = real[: real.index(b"<tbody>")] + b"</html>"
    elif page == b"other-agency":
        page = real.replace(b"[11] |", b"[21] |").replace(b".11.", b".21.")
    client.files[url] = page
    refused = run(conn, tmp_path, client, "ia-iac", errors=True)
    assert stored_code(conn) == before
    assert "walk_complete" not in refused.counts
    # The publication date was not recorded, so the next run reads it again.
    client.files[url] = real
    again = run(conn, tmp_path, client, "ia-iac")
    assert "walk_skipped" not in again.counts and again.counts["walk_complete"] == 1


def test_iowa_a_list_of_only_reserved_chapters_removes_the_last_one(
    conn: Any, tmp_path: Path
) -> None:
    client = FakeClient(ia_code())
    run(conn, tmp_path, client, "ia-iac")
    client.files = _ia_republished(ia_code())
    url = _IA_CHAPTER_LIST.replace("12-23-2026", "01-06-2027")
    client.files[url] = re.sub(
        rb"(?s)<tbody>.*</tbody>",
        b"<tbody><tr><td>Chapter 4 Reserved</td><td></td><td></td><td></td><td></td></tr></tbody>",
        client.files[url],
    )
    run(conn, tmp_path, client, "ia-iac")
    assert rows(
        conn,
        "select count(*) from core.rule_nodes where cite = 'IAC 11-4' and removed_at is not null",
    ) == [(1,)]


@pytest.mark.parametrize("folder", ["/JCAR/AdminCode/001/", "/JCAR/AdminCode/002/"])
def test_an_illinois_listing_that_is_empty_or_of_another_folder_removes_nothing(
    conn: Any, tmp_path: Path, folder: str
) -> None:
    client = FakeClient(il_code())
    run(conn, tmp_path, client, "il-admin")
    before = stored_code(conn)
    client.files[f"{state_il.ROOT}001/"] = _iis(folder, [])
    run(conn, tmp_path, client, "il-admin", errors=True)
    assert stored_code(conn) == before


@pytest.mark.parametrize("force", [False, True])
@pytest.mark.parametrize(
    "name, sibling",
    [
        ("001001000A01100R.html", "001001000A01000R.html"),
        ("001001000A01000R.html", "001001000A01100R.html"),
    ],
    ids=["later-file", "earlier-file"],
)
def test_illinois_a_file_that_takes_a_siblings_number_refuses_the_part(
    conn: Any, tmp_path: Path, name: str, sibling: str, force: bool
) -> None:
    client = FakeClient(il_code())
    run(conn, tmp_path, client, "il-admin")
    before = stored_code(conn)
    client.files = il_code({name: "12/20/2026 10:00 PM         2361"})
    client.files[f"{state_il.ROOT}001/{name}"] = fixture(f"il-{sibling}")
    run(conn, tmp_path, client, "il-admin", errors=True, force=force)
    assert stored_code(conn) == before
    assert events(conn) == []


# --- registers ---------------------------------------------------------------------------------

_VA_TOC = f"{state_va.SITE}toc.aspx?voliss=43:08"
_IA_ISSUE = f"{state_ia.SITE}/law/administrativeRules/ruleMaking?pubDate=12-09-2026"


def _no_log_numbers() -> bytes:
    with zipfile.ZipFile(io.BytesIO(fixture("la-register-2608.docx"))) as src:
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w") as dst:
            for name in src.namelist():
                data = src.read(name)
                if name == "word/document.xml":
                    data = re.sub(rb"(\d{4})#(\d{3})", rb"\1-\2", data)
                dst.writestr(name, data)
    return out.getvalue()


@pytest.mark.parametrize(
    "adapter, url, page",
    [
        ("va-register", _VA_TOC, _MAINTENANCE),
        (
            "va-register",
            _VA_TOC,
            b'<html><input id="ContentPlaceHolder1_VolIss" value="43:07" />'
            b'<a href="details.aspx?id=12602">x</a></html>',
        ),
        ("ia-bulletin", _IA_ISSUE, _MAINTENANCE),
        (
            "ia-bulletin",
            _IA_ISSUE,
            b"<html><h2>Published Rulemaking Documents - 12/09/2026</h2>"
            b'<table id="iacList"><tbody></tbody></table></html>',
        ),
        ("la-register", _LA_ISSUE, b"no-logs"),
    ],
    ids=["va-error", "va-other-issue", "ia-error", "ia-empty", "la-no-logs"],
)
def test_an_unproven_issue_page_leaves_the_issue_to_be_read_again(
    conn: Any, tmp_path: Path, adapter: str, url: str, page: bytes
) -> None:
    code_adapter, files = REGISTERS[adapter]
    client = FakeClient({**CODES[code_adapter](), **files()})
    run(conn, tmp_path, client, code_adapter)
    real = client.files[url]
    client.files[url] = _no_log_numbers() if page == b"no-logs" else page
    refused = run(conn, tmp_path, client, adapter, errors=True)
    assert "walk_complete" not in refused.counts
    assert rows(conn, "select count(*) from ingest.cursors where adapter = %s", adapter) == [(0,)]
    client.files[url] = real
    assert run(conn, tmp_path, client, adapter).counts["filings_added"] > 0
    assert events(conn) == []


def test_a_first_register_run_with_since_does_not_start_events(conn: Any, tmp_path: Path) -> None:
    client = FakeClient({**ia_code(), **ia_register()})
    run(conn, tmp_path, client, "ia-iac")
    restricted = run(conn, tmp_path, client, "ia-bulletin", since=date(2026, 12, 15))
    assert "walk_complete" not in restricted.counts and restricted.counts["filings_added"] == 0
    ordinary = run(conn, tmp_path, client, "ia-bulletin")
    assert ordinary.kind == "backfill" and ordinary.counts["filings_added"] > 0
    assert events(conn) == []


# --- stopped and refused loads -----------------------------------------------------------------


def test_louisiana_keeps_the_old_stamp_when_dropped_chapters_are_refused(
    conn: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient(la_code())
    run(conn, tmp_path, client, "la-lac")
    cursor = rows(conn, "select cursor from ingest.cursors where adapter = 'la-lac'")
    client.modified[_LA_FILE] = "Wed, 16 Dec 2026 10:00:00 GMT"
    real = state_la.parse_code

    def cut(payload: bytes, number: int) -> Any:
        title = real(payload, number)
        parts = [c.part for c in title.chapters]
        dropped = next(c for c in title.chapters if parts.count(c.part) > 1 and c.sections)
        title.chapters = [c for c in title.chapters if c is not dropped]
        return title

    monkeypatch.setattr(state_la, "parse_code", cut)
    # The recorded file is too small to pass the real limit.
    monkeypatch.setattr(load, "MAX_REMOVED", 0)
    monkeypatch.setattr(load, "MAX_REMOVED_SHARE", 0)
    refused = run(conn, tmp_path, client, "la-lac", errors=True)
    assert "refused to remove" in refused.errors[0]["message"]
    assert rows(conn, "select cursor from ingest.cursors where adapter = 'la-lac'") == cursor
    again = run(conn, tmp_path, client, "la-lac", errors=True)
    assert again.counts["files_unchanged"] == 0


def test_louisiana_run_of_one_title_leaves_its_dropped_chapters_to_a_whole_run(
    conn: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = FakeClient(la_code())
    run(conn, tmp_path, client, "la-lac")
    client.modified[_LA_FILE] = "Wed, 16 Dec 2026 10:00:00 GMT"
    real = state_la.parse_code

    def cut(payload: bytes, number: int) -> Any:
        title = real(payload, number)
        parts = [c.part for c in title.chapters]
        dropped = next(c for c in title.chapters if parts.count(c.part) > 1 and c.sections)
        title.chapters = [c for c in title.chapters if c is not dropped]
        return title

    monkeypatch.setattr(state_la, "parse_code", cut)
    assert run(conn, tmp_path, client, "la-lac", titles={"1"}).counts["nodes_removed"] == 0
    whole = run(conn, tmp_path, client, "la-lac")
    assert whole.counts["files_unchanged"] == 0 and whole.counts["nodes_removed"] > 0


@pytest.mark.parametrize("adapter", sorted(CODES))
def test_a_run_after_a_stopped_one_refreshes_the_counts(
    conn: Any, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, adapter: str
) -> None:
    client = FakeClient(CODES[adapter]())
    with monkeypatch.context() as stopped:
        stopped.setattr(state, "finish_code", lambda ctx, code: None)  # stopped before it
        run(conn, tmp_path, client, adapter)
    code = states.SOURCES[adapter].code.code
    assert rows(conn, "select section_count from core.rule_codes where code = %s", code) == [(0,)]
    run(conn, tmp_path, client, adapter)
    assert rows(
        conn,
        "select c.section_count > 0 and c.section_count = (select sum(section_count)"
        " from core.rule_nodes n where n.code = c.code and n.depth = 0)"
        " from core.rule_codes c where c.code = %s",
        code,
    ) == [(True,)]
