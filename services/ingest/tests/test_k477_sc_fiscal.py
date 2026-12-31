"""K-477: South Carolina's fiscal impact statements, read from each bill's listing page
(decision 0529).

The status activity report the adapter reads links a bill's `fiscalimpact.php` page for some
measures only, so a runner reads that page per bill and writes each statement as a link-only
package. The fixtures are the recorded listing pages (fixtures/sc_statehouse/fiscal-*.html) and
the adapter's recorded reports and bill pages; no test calls the live source (rule 14).
"""

from __future__ import annotations

import gzip
import runpy
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fast import sc_fixtures as sc
from fast.kit import Recorded, ReplayHttp, count, run_events, run_kind
from fast.test_k133_sc_db import MAY7, backfill
from kestrel_ingest.adapters.sc_statehouse import fiscal
from kestrel_ingest.adapters.sc_statehouse.fiscal import fiscal_links, fiscal_url
from kestrel_ingest.adapters.sc_statehouse.live import run_live
from kestrel_ingest.adapters.sc_statehouse.parse import ShapeChanged
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.snapshot import FiscalLinkSnap
from wa_wslws.conftest import HOST, conn, scratch_db, store  # noqa: F401  (pytest fixtures)

FIXTURES = Path(__file__).parent / "fixtures" / "sc_statehouse"
FIS = "https://www.scstatehouse.gov/sess126_2025-2026/fiscalimpactstatements"
RECORDED = ("H3021", "H4086", "H4813", "H5641", "H5668", "S1043", "S26")
LATER = MAY7 + timedelta(days=1)


def listing(code: str) -> bytes:
    return gzip.decompress((FIXTURES / f"fiscal-{code}.html.gz").read_bytes())


def statement(file: str, label: str, posted: date) -> FiscalLinkSnap:
    return FiscalLinkSnap(
        source="sc-rfa",
        source_key=f"126/{file}",
        title="Statement of Estimated Fiscal Impact",
        url=f"{FIS}/{file.replace(' ', '%20')}.pdf",
        version_key=label,
        published_on=posted,
    )


def test_listing_pages_name_every_statement() -> None:
    assert fiscal_links(listing("H3021")) == (
        statement("H3021 2026-04-29 amended", "Amended 2026-04-29", date(2026, 5, 5)),
        statement("H3021 2024-01-14 introduced", "Introduced 2024-01-14", date(2025, 2, 3)),
    )
    assert fiscal_links(listing("S26")) == (
        statement("S0026 2025-01-14 updated", "Updated 2025-01-14", date(2025, 2, 10)),
        statement("S0026 2025-01-14 introduced", "Introduced 2025-01-14", date(2025, 1, 28)),
    )
    assert fiscal_links(listing("S1043")) == (
        statement("S1043 2026-03-24 introduced", "Introduced 2026-03-24", date(2026, 4, 30)),
    )


def test_a_bill_without_a_statement_has_none_and_other_pages_are_refused() -> None:
    for code in ("H5641", "H5668", "H4086"):
        assert fiscal_links(listing(code)) == ()
    # The printer-friendly link and the site's menus are not statements.
    assert b"pdffiscalimpact.php" in listing("H3021")
    with pytest.raises(ShapeChanged):
        fiscal_links(sc.raw("page-S26.html"))  # a bill page, not a listing
    cut = listing("H3021").replace(b"found 2", b"found 3")
    with pytest.raises(ShapeChanged):
        fiscal_links(cut)


def test_the_report_links_the_listing_for_some_measures_only() -> None:
    """Why the runner reads each bill's listing: H 4813 and S 1043 have statements, and the
    May 2026 reports, which list both, do not link them."""
    report = sc.raw("report-H-05-05-2026-05-07-2026.html") + sc.raw(
        "report-S-05-05-2026-05-07-2026.html"
    )
    assert b"bill_number=3021" in report and fiscal_url(2025, 3021).encode() in report
    for number in (4813, 1043):
        assert f"bills/{number}.htm".encode() in report
        assert fiscal_url(2025, number).encode() not in report
        assert fiscal_links(listing(f"{'H' if number > 2000 else 'S'}{number}")) != ()


def site() -> ReplayHttp:
    return ReplayHttp(
        {fiscal_url(2025, int(c[1:])): Recorded(listing(c), "text/html") for c in RECORDED}
    )


def packages(db: Any) -> list[tuple[Any, ...]]:
    cur = db.cursor()
    cur.execute(
        "select source, source_key, parse_status, removed_at is null from core.fiscal_note_packages"
        " order by source_key"
    )
    rows = [tuple(r) for r in cur.fetchall()]
    db.commit()
    return rows


EXPECTED = [
    ("sc-rfa", "126/H4813 2026-01-13 introduced", "link_only", True),
    ("sc-rfa", "126/S0026 2025-01-14 introduced", "link_only", True),
    ("sc-rfa", "126/S0026 2025-01-14 updated", "link_only", True),
    ("sc-rfa", "126/S1043 2026-03-24 introduced", "link_only", True),
]


def test_the_runner_links_each_bill_s_statements_silently_and_once(
    conn: Any,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
) -> None:
    first = backfill(conn, store)
    assert first is not None and first.status == "succeeded", first and first.errors
    bills = count(conn, "select count(*) from core.bills where jurisdiction_id = %s", fiscal.SC)
    events = count(conn, "select count(*) from core.bill_events")

    dry = fiscal.run(conn, None, store, now=LATER, dry_run=True)
    assert dry.status == "dry_run" and dry.counts["due"] == bills
    assert packages(conn) == []

    http = site()
    result = fiscal.run(conn, http, store, now=LATER)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert result.counts["fetched"] == bills and len(http.urls) == bills
    assert packages(conn) == EXPECTED
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events
    # Every listing page was stored raw before it was read (rule 3).
    sql = "select count(*) from ingest.raw_objects where source = %s and url like %s"
    assert count(conn, sql, fiscal.ADAPTER, "%fiscalimpact.php%") == bills

    # Nothing changed and nothing is a week old: nothing is due, and the run is live now.
    again = fiscal.run(conn, site(), store, now=LATER + timedelta(hours=1))
    assert again.status == "succeeded" and again.counts["due"] == 0
    assert run_kind(conn, again.run_id) == "live" and packages(conn) == EXPECTED

    # The bill adapter's own commits leave the runner's links alone.
    live = run_live(conn, sc.Site(date(2026, 5, 7)), store, now=MAY7)
    assert live is not None and live.status == "succeeded", live and live.errors
    assert packages(conn) == EXPECTED


@pytest.mark.filterwarnings("ignore:.*found in sys.modules:RuntimeWarning")
def test_the_command_line_runs_as_production_does(
    conn: Any,  # noqa: F811
    scratch_db: str,  # noqa: F811
    store: LocalRawStore,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    backfill(conn, store)
    monkeypatch.setenv(
        "KESTREL_NORMALIZER_DATABASE_URL",
        f"postgres://kestrel_normalizer:kestrel_normalizer@{HOST}:5432/{scratch_db}",
    )
    monkeypatch.delenv("R2_ACCOUNT_ID", raising=False)
    monkeypatch.setenv("KESTREL_RAW_DIR", str(store.root))
    monkeypatch.setenv("KESTREL_BOT_DOMAIN", "example.test")
    monkeypatch.setenv("SCRAPER_CONTACT_EMAIL", "bot@example.test")
    monkeypatch.setattr("kestrel_ingest.http.PoliteClient", lambda agent: site())
    # The biennium the fixtures recorded, whatever today's date (the module reads it from today).
    monkeypatch.setattr(fiscal, "session_year", lambda today: 2025)

    for argv in (["--dry-run"], []):
        monkeypatch.setattr("sys.argv", [fiscal.MODULE, *argv])
        with pytest.raises(SystemExit) as done:
            runpy.run_module(fiscal.MODULE, run_name="__main__")
        assert done.value.code == 0, capsys.readouterr()
    out = capsys.readouterr().out
    assert "dry run sc-rfa-fiscal-notes: dry_run" in out
    assert "sc-rfa-fiscal-notes: succeeded" in out
    assert [p[1] for p in packages(conn)] == [p[1] for p in EXPECTED]


@pytest.mark.skipif(
    not (Path(__file__).resolve().parents[3] / "infra/cron").exists(),
    reason="open-core mode: requires infra/cron",
)
def test_the_worker_runs_it_daily_through_the_shared_slots() -> None:
    crontab = (Path(__file__).resolve().parents[3] / "infra" / "cron" / "crontab").read_text()
    line = next(x for x in crontab.splitlines() if x.endswith("fiscal-sc.log 2>&1"))
    assert line.startswith("33 13 * * * flock -n /tmp/kestrel-fiscal-sc.lock ")
    assert "/srv/kestrel/infra/worker/slot.sh " in line
    assert f"python -m {fiscal.MODULE} >>" in line
