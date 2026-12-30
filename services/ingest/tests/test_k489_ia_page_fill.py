"""K-489: the Iowa bills Open States wrote get the fiscal notes their history pages name
(decision 0541).

Production holds every Iowa bill from Open States (source 'openstates'), and the ia-legis adapter
has stored no history page, so `link_fill ia-legis` found nothing. The page fill maps the held
bills by session and identifier to the site's bill names, fetches each current bill's history page
once, and links its notes to the bill already held. The fixtures are the recorded pages
(fixtures/ia_legis); no test calls the live source (rule 14).
"""

from __future__ import annotations

import gzip
import runpy
from pathlib import Path
from typing import Any

import pytest
from fast.k478_kit import hold, packages
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from fast.test_k131_ia_legis_db import prepare
from kestrel_ingest.adapters.ia_legis import fiscal as ia_fiscal
from kestrel_ingest.adapters.ia_legis.parse import (
    BILL_TYPES,
    IA,
    SOURCE,
    TZ,
    bill_name,
    history_url,
    parse_history,
    session_identifier,
    snapshot,
)
from kestrel_ingest.adapters.ia_legis.reference import ensure_ia
from kestrel_ingest.fiscal import link_fill, page_fill
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import BillSnapshot
from wa_wslws.conftest import conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "ia_legis"
BILLS = ("HF2801", "HSB785", "SF2508")
NOTES = [  # HF 2801 links two notes, SF 2508 one, HSB 785 none
    ("ia-lsa", "91/FN/1616829", "link_only"),
    ("ia-lsa", "91/FN/1616835", "link_only"),
    ("ia-lsa", "91/FN/1616857", "link_only"),
]


CHALLENGE = gzip.decompress((FIXTURES / "challenge-20261204.html.gz").read_bytes())


def history(bill: str) -> bytes:
    return gzip.decompress((FIXTURES / f"history-{bill}.html.gz").read_bytes())


def as_openstates(bill: str, ga: int = 91, *, as_type: str | None = None) -> BillSnapshot:
    """The bill as Open States wrote it: its own source and key, no ia-legis key. `as_type`
    renames it (a resolution, cut from a recorded bill)."""
    name = bill_name(bill)
    snap = snapshot(parse_history(history(bill), name), (), 91)
    update: dict[str, Any] = {
        "source": "openstates",
        "source_key": f"ocd-bill/ia-{ga}-{as_type or ''}{bill.lower()}",
        "session_identifier": session_identifier(ga),
    }
    if as_type:
        update |= {"bill_type": as_type, "identifier": f"{as_type} {name.number}"}
    return snap.model_copy(update=update)


def held(db: Any, raw: LocalRawStore, *, others: bool = False) -> None:
    """Production before K-489: Open States' bills, no history page stored. With `others`, also
    HF 2801 of the 90th General Assembly (2023-2024) and a simple resolution, which the fill
    leaves alone."""
    prepare(db)
    snaps: list[tuple[BillSnapshot, str, bytes | None]] = [
        (as_openstates(b), "", None) for b in BILLS
    ]
    if others:
        ensure_ia(db, "2023-2024")
        db.cursor().execute(
            "update core.sessions set start_date = '2023-01-09' where identifier = '2023-2024'"
        )
        db.commit()
        snaps.append((as_openstates("HF2801", 90), "", None))
        snaps.append((as_openstates("HSB785", as_type="HR"), "", None))
        # A later special session must not hide the regular one.
        db.cursor().execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date) values (%s, '2026S1', '2026 Special Session', 'special', true,"
            " '2026-06-01')",
            (IA,),
        )
        db.commit()
        special = as_openstates("SF2508").model_copy(
            update={"session_identifier": "2026S1", "source_key": "ocd-bill/ia-2026s1-sf2508"}
        )
        snaps.append((special, "", None))
    hold(db, raw, snaps, timezone=TZ)


def site() -> ReplayHttp:
    return ReplayHttp(
        {history_url(91, b): Recorded(history(b), "text/html; charset=UTF-8") for b in BILLS}
    )


def raw_urls(db: Any) -> list[str]:
    cur = db.cursor()
    cur.execute("select url from ingest.raw_objects where source = %s order by url", (SOURCE,))
    rows = [str(r[0]) for r in cur.fetchall()]
    db.commit()
    return rows


# --- the bill names ------------------------------------------------------------------------------


def test_sessions_map_to_general_assemblies() -> None:
    assert ia_fiscal.ga_of("2025-2026") == 91
    assert ia_fiscal.ga_of("2023-2024") == 90
    assert ia_fiscal.ga_of("2027-2028") == 92
    assert [ia_fiscal.ga_of(s) for s in ("2026-2027", "2025", "2025-2027", "91")] == [None] * 4
    assert all(ia_fiscal.ga_of(session_identifier(ga)) == ga for ga in range(85, 100))


@pytest.mark.parametrize(
    "identifier",
    # Every bill type in production's core.bills for Iowa (both assemblies, 2026-12-04).
    ["HF 2801", "HJR 2011", "HCR 106", "HR 116", "HSB 785", "SF 2508", "SJR 2012", "SCR 104"]
    + ["SR 121", "SSB 3199"],
)
def test_open_states_bills_get_the_adapters_own_key(identifier: str) -> None:
    name = bill_name(identifier)
    key = ia_fiscal.open_states_key("2025-2026", name.bill_type, name.number)
    assert key == f"91/{name.name}"  # as the adapter keys it: live.IowaAdapter.ref
    assert name.identifier == identifier


def test_only_types_with_notes_are_covered() -> None:
    assert ia_fiscal.NOTE_TYPES <= set(BILL_TYPES)
    assert set(BILL_TYPES) - ia_fiscal.NOTE_TYPES == {"HR", "SR", "HCR", "SCR"}
    assert ia_fiscal.open_states_key("2026", "HF", 1) is None


def test_held_bills_map_by_session_and_identity(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    held(conn, store, others=True)
    cur = conn.cursor()
    assert link_fill.current_session(cur, IA) == "2025-2026"
    conn.commit()
    # The current session's bills only, and no resolution.
    keys = [k for _, k in link_fill.held(conn, ia_fiscal.READER)]
    assert keys == ["91/HF2801", "91/HSB785", "91/SF2508"]
    assert ia_fiscal.pages(conn) == [(f"91/{b}", history_url(91, b)) for b in BILLS]


# --- the page fill -------------------------------------------------------------------------------


def test_the_page_fill_links_open_states_bills_once_and_silently(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    held(conn, store, others=True)
    events = count(conn, "select count(*) from core.bill_events")
    # Before: the K-468 fill finds no bill of its own, as in production.
    assert link_fill.run_fill(conn, store, SOURCE, dry_run=True).counts["bills_with_payload"] == 0

    http = site()
    dry = page_fill.run_page_fill(conn, http, store, SOURCE, dry_run=True)
    assert dry.status == "dry_run" and dry.counts["pages_missing"] == 3
    assert http.urls == [] and raw_urls(conn) == [] and packages(conn) == []

    first = page_fill.run_page_fill(conn, http, store, SOURCE, limit=2)
    assert first.status == "succeeded", first.errors
    assert first.counts["pages_fetched"] == 2 and first.counts["requests"] == 2
    assert run_kind(conn, first.run_id) == "backfill"
    assert http.urls == [history_url(91, b) for b in BILLS[:2]]

    rest = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert rest.status == "succeeded", rest.errors
    assert rest.counts["pages_fetched"] == 1 and len(http.urls) == 3
    assert raw_urls(conn) == sorted(history_url(91, b) for b in BILLS)
    assert [p[:3] for p in packages(conn)] == NOTES
    assert run_events(conn, first.run_id) == run_events(conn, rest.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    # The notes hang on the bills Open States wrote; no bill is added.
    assert count(conn, "select count(*) from core.bills") == 6
    assert count(conn, "select count(*) from core.bill_source_ids where source = 'ia-legis'") == 0
    cur = conn.cursor()
    cur.execute(
        "select b.identifier, count(*) from core.fiscal_note_packages p"
        " join core.bills b on b.id = p.bill_id group by 1 order by 1"
    )
    assert [tuple(r) for r in cur.fetchall()] == [("HF 2801", 2), ("SF 2508", 1)]
    conn.commit()

    again = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert again.status == "succeeded", again.errors
    assert again.counts["pages_fetched"] == 0 and len(http.urls) == 3
    assert again.counts["packages_written"] == 0 and len(packages(conn)) == 3

    # The K-468 reader now finds the stored pages for the Open States bills too.
    fill = link_fill.run_fill(conn, store, SOURCE, dry_run=True)
    assert fill.counts["bills_with_payload"] == 3 and fill.counts["bills_with_note"] == 2


def test_a_missing_or_bad_page_fails_only_that_bill(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    held(conn, store)
    http = site()
    http.routes[history_url(91, "SF2508")] = Recorded(b"gone", "text/html", status=404)
    # The 200 bot-check page the legislature's firewall answers in place of a page (decision
    # 0542), as production stored it.
    http.routes[history_url(91, "HSB785")] = Recorded(CHALLENGE, "text/html")
    result = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert result.status == "partial"
    errors = {e["ref"]: e["error"] for e in result.errors}
    assert sorted(errors) == ["91/HSB785", "91/SF2508"]
    assert "HTTP 404" in errors["91/SF2508"]
    assert "not a bill history" in errors["91/HSB785"]
    assert [p[1] for p in packages(conn)] == ["91/FN/1616835", "91/FN/1616857"]
    # The bot-check page is stored raw (rule 3); both bills are asked for again next run.
    assert raw_urls(conn) == [history_url(91, "HF2801"), history_url(91, "HSB785")]
    assert (
        page_fill.run_page_fill(conn, http, store, SOURCE, dry_run=True).counts["pages_missing"]
        == 2
    )
    http.routes[history_url(91, "SF2508")] = Recorded(history("SF2508"), "text/html")
    http.routes[history_url(91, "HSB785")] = Recorded(history("HSB785"), "text/html")
    after = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert after.status == "succeeded", after.errors
    assert after.counts["pages_fetched"] == 2 and len(packages(conn)) == 3
    again = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert again.counts["pages_fetched"] == 0


def test_no_bill_held_fetches_nothing(conn: Any, store: LocalRawStore) -> None:  # noqa: F811
    prepare(conn)
    http = site()
    result = page_fill.run_page_fill(conn, http, store, SOURCE)
    assert result.status == "succeeded" and http.urls == [] and packages(conn) == []


def test_the_command_line_runs_as_written(
    conn: Any,  # noqa: F811
    scratch_db: str,  # noqa: F811
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """`python -m kestrel_ingest.fiscal.page_fill ia-legis --dry-run`, as the PR's production
    command runs it: `__main__` hands off to the imported module."""
    held(conn, LocalRawStore(tmp_path / "raw"))
    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL",
        f"postgres://kestrel_normalizer:kestrel_normalizer@localhost:5432/{scratch_db}",
    )
    monkeypatch.setenv("KESTREL_RAW_DIR", str(tmp_path / "raw"))
    monkeypatch.setenv("KESTREL_BOT_DOMAIN", "kestrel.example")
    monkeypatch.setenv("SCRAPER_CONTACT_EMAIL", "bot@kestrel.example")
    monkeypatch.delenv("R2_ACCOUNT_ID", raising=False)
    monkeypatch.setattr("sys.argv", ["page_fill", "ia-legis", "--dry-run"])
    with pytest.raises(SystemExit) as done:
        runpy.run_module(page_fill.MODULE, run_name="__main__")
    assert done.value.code == 0
    out = capsys.readouterr().out
    assert "dry run ia-legis fiscal page fill: dry_run" in out and "'pages_missing': 3" in out
