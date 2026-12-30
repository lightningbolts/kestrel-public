"""K-356: Maryland's reprinted House tally sheets (decision 0427).

A reprinted sheet carries a "- COPY -" stamp. On some House sheets pypdf hands the stamp over
joined to the closing line ("COPY - * Indicates Vote Change"); the parser took that line for one
more name under the last section, the names did not add up, and the roll call was stored with
its counts only. The fixtures (tests/fixtures/md_mgaleg_k356) were recorded once from
mgaleg.maryland.gov; no test calls the source (rule 14). `--fill-casts` reads the stored sheets
again as a backfill.
"""

from __future__ import annotations

import gzip
import json
import lzma
import re
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pytest
from fast import md_kit
from fast.kit import Recorded, count, run_events, run_kind
from kestrel_ingest.adapters.md_mgaleg import endpoints, fill, live, votes
from kestrel_ingest.adapters.md_mgaleg.history import parse_history, vote_links
from kestrel_ingest.adapters.md_mgaleg.votes import parse_floor
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from wa_wslws import conftest as wa_db

# The scratch database fixtures of the Washington tests.
conn, scratch_db, store = wa_db.conn, wa_db.scratch_db, wa_db.store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "md_mgaleg_k356"
SHEET = "/2026RS/votes/house/1050.pdf"
OUT = datetime(2026, 11, 20, 15, 0, tzinfo=UTC)  # after sine die: out of session


def sheet(number: str) -> bytes:
    return lzma.decompress((FIXTURES / f"2026RS/votes/house/{number}.pdf.xz").read_bytes())


def page() -> bytes:
    """SB 323's recorded page, linking House sheet 1050 only: every other roll call link is
    turned to its plain text."""
    html = gzip.decompress((FIXTURES / "2026RS/SB0323/details.html.gz").read_bytes()).decode()
    link = re.compile(r'<a href="(/2026RS/votes(?:_comm)?/[^"]+)"[^>]*>([^<]*)</a>')
    return link.sub(lambda m: m[0] if m[1] == SHEET else m[2], html).encode()


# --- the parser ------------------------------------------------------------------------------


@pytest.mark.parametrize("number", ["1049", "1050", "1400"])
def test_a_stamp_joined_to_the_closing_line_ends_the_names(number: str) -> None:
    s = parse_floor(sheet(number))
    assert not s.count_failed and s.chamber == "house"
    assert Counter(c.position for c in s.casts) == {k: v for k, v in s.counts.items() if v}
    assert sum(s.counts.values()) == len(s.casts) == 141
    assert not any("COPY" in c.name or "Indicates" in c.name for c in s.casts)


def test_sheet_1050_names_its_six_absent_members() -> None:
    s = parse_floor(sheet("1050"))
    assert s.counts == {"aye": 38, "nay": 89, "not_voting": 8, "excused": 0, "absent": 6}
    absent = sorted(c.name for c in s.casts if c.position == "absent")
    assert absent == ["Amprey", "Anderson", "Feldmark", "Jones, A.", "Reilly", "Szeliga"]


def test_the_trimmed_page_links_one_sheet() -> None:
    assert vote_links(parse_history(page())) == [SHEET]


# --- --fill-casts against a scratch database -----------------------------------------------------


def source() -> md_kit.MarylandHttp:
    records = [r for r in md_kit.full_master() if r["BillNumber"] == "SB0323"]
    routes = {
        md_kit.master_url(): Recorded(json.dumps(records).encode(), etag='"list-1"'),
        endpoints.details("SB0323", md_kit.CODE): Recorded(page(), "text/html"),
        endpoints.absolute(SHEET): Recorded(sheet("1050"), "application/pdf"),
    }
    for chamber in endpoints.CHAMBERS:
        routes[endpoints.proceedings(chamber)] = Recorded(b"", "text/html", status=500)
    return md_kit.MarylandHttp(routes, checks=md_kit.recorded_checks())


def casts(conn: Any) -> int:
    return count(conn, "select count(*) from core.vote_casts")


def castless(conn: Any) -> int:
    return count(
        conn,
        "select count(*) from core.votes v where v.removed_at is null and not exists"
        " (select 1 from core.vote_casts c where c.vote_id = v.id)",
    )


def test_fill_casts_reads_the_stored_sheet_silently_and_once(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Production as it stood: the backfill read sheet 1050 with the parser that took the
    # stamped closing line for a name, so the roll call was stored with its counts only.
    with monkeypatch.context() as m:
        m.setattr(votes, "_STAMPED_END", re.compile(r"(?!)"))
        first = live.run_live(conn, source(), store, now=OUT)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert castless(conn) == 1 and casts(conn) == 0
    events = count(conn, "select count(*) from core.bill_events")

    dry = fill.run_fill(conn, store, dry_run=True)
    assert dry.counts["votes_filled"] == 1 and casts(conn) == 0

    result = fill.run_fill(conn, store)
    assert result.status == "succeeded", result.errors
    assert run_kind(conn, result.run_id) == "backfill"
    assert result.counts["votes_filled"] == 1 and result.counts["casts_added"] == 141
    assert castless(conn) == 0 and casts(conn) == 141
    assert count(conn, "select count(*) from core.votes where counts_match is not true") == 0
    # Silent (rule 5): no event, so no delivery.
    assert run_events(conn, result.run_id) == []
    assert count(conn, "select count(*) from core.bill_events") == events

    again = fill.run_fill(conn, store)
    assert again.status == "succeeded"
    assert again.counts["votes_without_casts"] == 0 and casts(conn) == 141
    assert run_events(conn, again.run_id) == []


def test_fill_casts_makes_no_request(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The fill reads the raw store only (rule 3): it takes no client at all, and a store that
    lost the sheet is an error for that roll call, not a fetch."""
    with monkeypatch.context() as m:
        m.setattr(votes, "_STAMPED_END", re.compile(r"(?!)"))
        live.run_live(conn, source(), store, now=OUT)
    empty = LocalRawStore(store.root.parent / "empty")
    result = fill.run_fill(conn, empty)
    assert result.status == "partial" and castless(conn) == 1
    assert [e["ref"] for e in result.errors] == ["2026RS/votes/house/1050"]


def test_the_live_runner_now_stores_the_casts(conn: Any, store: LocalRawStore) -> None:
    first = live.run_live(conn, source(), store, now=OUT)
    assert first is not None and first.status == "succeeded", first and first.errors
    assert castless(conn) == 0 and casts(conn) == 141


def test_the_command_line_takes_only_a_dry_run() -> None:
    assert live.main(["--fill-casts", "extra"]) == 2
    assert live.main(["--fill-casts", "--dry-run", "extra"]) == 2
