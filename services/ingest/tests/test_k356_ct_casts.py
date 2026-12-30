"""K-356: Connecticut Senate roll calls with an absent member (decision 0427).

The Senate's roll call PDFs mark a member absent and not voting with `A` before the district
number. The parser read only Y, N and X, so each absent member's name ran on into the cast
before it, the casts did not add up, and the roll call was stored with its counts only. The
fixtures (tests/fixtures/ct_cga_k356) were recorded once from `ftp.cga.ct.gov`; no test calls
the server (rule 14). `--fill-casts` reads the stored PDFs again as a backfill.
"""

from __future__ import annotations

import gzip
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from fast import kit
from fast import test_k146_ct_db as ct
from fast.kit import FakeFtp
from kestrel_ingest.adapters.ct_cga import fill, live
from kestrel_ingest.adapters.ct_cga import parse as p
from kestrel_ingest.adapters.ct_cga.parse import (
    CT,
    SOURCE,
    parse_roll_call,
    pdf_text,
    vote_file,
    vote_snap,
)
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import load_cursor
from wa_wslws import conftest as wa_db

# The scratch database fixtures of the Washington tests.
conn, scratch_db, store = wa_db.conn, wa_db.scratch_db, wa_db.store

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ct_cga_k356"
SV25 = "/2026/vote/s/pdf/2026SV-00025-R00SJ00016-SV.PDF"
SV175 = "/2026/vote/s/pdf/2026SV-00175-R00SJ00048-SV.PDF"
BILLS = {"SJ00016", "SJ00048"}


def pdf(path: str) -> bytes:
    return gzip.decompress((FIXTURES / (path.rsplit("/", 1)[-1] + ".gz")).read_bytes())


def snap(path: str) -> Any:
    vf = vote_file(path)
    assert vf is not None
    return vote_snap(vf, parse_roll_call(pdf_text(pdf(path)), vf))


# --- the parser ------------------------------------------------------------------------------


def test_three_absent_senators_are_read_and_the_casts_add_up() -> None:
    s = snap(SV25)
    assert s.reported_counts == {"aye": 33, "nay": 0, "not voting": 3}
    assert not s.count_failed and len(s.casts) == 36
    assert Counter(c.position for c in s.casts) == {"aye": 33, "not_voting": 3}
    absent = sorted(c.name_raw for c in s.casts if c.position == "not_voting")
    assert absent == ["CHRISTINE COHEN", "JULIE KUSHNER", "MAE FLEXER"]
    names = {c.name_raw for c in s.casts}
    assert "RICK LOPES" in names and "MARTIN M. LOONEY" in names  # no name runs on


def test_an_absent_mark_after_a_name_on_the_same_line() -> None:
    s = snap(SV175)
    assert not s.count_failed and len(s.casts) == 36
    by = {c.name_raw: c.position for c in s.casts}
    assert by["HEATHER S. SOMERS"] == "aye" and by["RYAN FAZIO"] == "not_voting"


def test_a_bare_initial_a_with_no_district_after_it_is_part_of_the_name() -> None:
    assert p._casts(" Y  7 JOHN A KISSEL  A  25 BOB DUFF ") == [
        ("JOHN A KISSEL", "aye"),
        ("BOB DUFF", "not_voting"),
    ]


# --- --fill-casts against a scratch database -----------------------------------------------------


def served() -> FakeFtp:
    """The recorded files for SJ 16 and SJ 48, and their two Senate roll calls."""
    files: dict[str, tuple[bytes, str]] = {
        f"/pub/data/{name}": (ct.subset(name, BILLS), ct.STAMP) for name in p.DATA_FILES
    }
    for path in (SV25, SV175):
        files[path] = (pdf(path), ct.STAMP)
    return FakeFtp(files)


def stored_as_before(conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch) -> FakeFtp:
    """Production as it stood: the first run read both roll calls with the parser that did not
    know `A`, so each was stored with its counts only."""
    ct.session_2026(conn)
    fake = served()
    with monkeypatch.context() as m:
        m.setattr(p, "_SENATE_ABSENT", "\0")
        first = live.run_live(conn, ct.client(fake), store, now=ct.MAY5)
    assert first is not None and first.counts["votes"] == 2
    assert first.counts["count_failed"] == 2
    return fake


def casts(conn: Any) -> int:
    return kit.count(conn, "select count(*) from core.vote_casts")


def castless(conn: Any) -> int:
    return kit.count(
        conn,
        "select count(*) from core.votes v where v.removed_at is null and not exists"
        " (select 1 from core.vote_casts c where c.vote_id = v.id)",
    )


def test_fill_casts_reads_the_stored_pdfs_silently_and_once(
    conn: Any, store: LocalRawStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    fake = stored_as_before(conn, store, monkeypatch)
    assert castless(conn) == 2 and casts(conn) == 0
    recheck = load_cursor(conn, SOURCE, CT).value["vote_recheck"]
    assert set(recheck) == {SV25, SV175}
    commands = len(fake.commands)
    events = kit.count(conn, "select count(*) from core.bill_events")

    dry = fill.run_fill(conn, store, dry_run=True)
    assert dry.counts["votes_filled"] == 2 and casts(conn) == 0

    result = fill.run_fill(conn, store)
    assert result.status == "succeeded", result.errors
    assert kit.run_kind(conn, result.run_id) == "backfill"
    assert result.counts["votes_filled"] == 2 and result.counts["casts_added"] == 72
    assert castless(conn) == 0 and casts(conn) == 72
    # Silent (rule 5): no event, so no delivery; and no request to the CGA (rule 3).
    assert kit.run_events(conn, result.run_id) == []
    assert kit.count(conn, "select count(*) from core.bill_events") == events
    assert len(fake.commands) == commands
    # The roll calls now add up, and leave the live runner's recheck rotation.
    assert kit.count(conn, "select count(*) from core.votes where counts_match is not true") == 0
    assert load_cursor(conn, SOURCE, CT).value["vote_recheck"] == {}

    again = fill.run_fill(conn, store)
    assert again.status == "succeeded"
    assert again.counts["votes_without_casts"] == 0 and casts(conn) == 72
    assert kit.run_events(conn, again.run_id) == []


def test_the_live_runner_now_stores_the_casts(conn: Any, store: LocalRawStore) -> None:
    ct.session_2026(conn)
    first = live.run_live(conn, ct.client(served()), store, now=ct.MAY5)
    assert first is not None and first.counts["count_failed"] == 0
    assert castless(conn) == 0 and casts(conn) == 72


def test_the_command_line_takes_only_a_dry_run() -> None:
    assert live.main(["--fill-casts", "extra"]) == 2
    assert live.main(["--fill-casts", "--dry-run", "extra"]) == 2
