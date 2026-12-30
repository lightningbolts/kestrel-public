"""K-360 (decision 0431): Michigan House roll calls keep the members who did not vote.

A House journal prints a roll call's Yeas and Nays by name and no list of the members who were
excused or did not vote; the bill's history line prints how many ("Roll Call #372 Yeas 101 Nays
2 Excused 0 Not Voting 7"). Open States stored those totals as counts and no casts, so 736 of
749 House roll calls of 2025-2026 failed the vote sums check. Every Michigan roll call comes
from Open States (decision 0161), so the fix is `infra/openstates/patches/
mi-unnamed-house-voters.patch`: the members on the journal's opening roll who are on neither
list are the ones the totals count. The patched scraper runs only in the image build
(`infra/openstates/tests/check_mi_votes.py`, AGENTS.md rule 22) against the `house_bills` of
`fixtures/mi_votes/expected.json`. This test checks that file against the recorded journals and
bill page with no Open States code, runs the roll calls through `openstates.source._vote` and
`counts_match`, and commits them: the correction a re-scrape brings writes no event, as a
backfill or as a live run, and a second run changes nothing.
"""

from __future__ import annotations

import gzip
import json
import os
import re
import time
from collections.abc import Iterator
from datetime import UTC, date, datetime
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pg8000.dbapi
import pytest
from kestrel_ingest.openstates.backfill import ensure_jurisdiction
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import Org, _Chambers, _vote
from kestrel_ingest.pipeline.adapter import RawObject, RawPart, RawRef
from kestrel_ingest.pipeline.commit import commit_snapshot, counts_match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runs import start_run, store_raw
from kestrel_ingest.snapshot import ActionSnap, BillSnapshot, VoteSnap

from scripts.testing import scratch_db as scratch_dbs

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).parent / "fixtures" / "mi_votes"
PATCHES = ROOT / "infra" / "openstates" / "patches"
PATCH = PATCHES / "mi-unnamed-house-voters.patch"
EXPECTED = json.loads((FIXTURES / "expected.json").read_text())
HOUSE = [(case, number) for case in EXPECTED["house_bills"] for number in case["roll_calls"]]
MI = JURISDICTIONS["mi"]

HOST = os.environ.get("KESTREL_DB_HOST", "localhost")
BASE = os.environ.get("KESTREL_DB_NAME", "kestrel")
SCRATCH = f"{BASE}_k360_test"


class _Paragraphs(HTMLParser):
    """The text of each <p> and <h4>, spaces collapsed: the journal's lines."""

    def __init__(self) -> None:
        super().__init__()
        self.lines: list[str] = []
        self._text: list[str] | None = None

    def handle_starttag(self, tag: str, attrs: Any) -> None:
        if tag in ("p", "h4"):
            self._text = []

    def handle_endtag(self, tag: str) -> None:
        if tag in ("p", "h4") and self._text is not None:
            self.lines.append(" ".join("".join(self._text).split()))
            self._text = None

    def handle_data(self, data: str) -> None:
        if self._text is not None:
            self._text.append(data)


def _read(name: str) -> str:
    raw = gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())
    declared = re.search(rb"charset=([\w-]+)", raw[:4096])
    return raw.decode(declared.group(1).decode() if declared else "utf-8")


def _lines(journal: str) -> list[str]:
    parser = _Paragraphs()
    parser.feed(_read(journal))
    return parser.lines


def _roll(lines: list[str]) -> dict[str, str]:
    """The journal's opening roll: every member of the House that day, and their place on it."""
    roll: dict[str, str] = {}
    for line in lines:
        for m in re.finditer(r"((?:\S+ ){0,2}?\S+)—(present|excused|absent)", line):
            roll.setdefault(m.group(1), m.group(2))
    return roll


def _printed(lines: list[str], number: str) -> dict[str, int]:
    """The journal's own totals: a House journal prints only Yeas and Nays."""
    start = next(i for i, line in enumerate(lines) if re.match(rf"Roll Call No\. {number}\b", line))
    totals: dict[str, int] = {}
    for k, line in enumerate(lines[start:]):
        if (k and line.startswith("Roll Call No.")) or line.startswith("In The Chair"):
            break
        for label, n in re.findall(r"(Yeas|Nays|Excused|Not Voting)—(\d+)", line):
            totals.setdefault(label, int(n))
    return totals


def _history(page: str, number: str) -> dict[str, int]:
    """The totals the bill's history line prints (the House's form: "Roll Call #372")."""
    match = re.search(
        rf"Roll Call #{number} Yeas (\d+) Nays (\d+) Excused (\d+) Not Voting (\d+)", _read(page)
    )
    assert match, f"no history line for roll call {number} in {page}"
    yeas, nays, excused, not_voting = (int(g) for g in match.groups())
    return {"Yeas": yeas, "Nays": nays, "Excused": excused, "Not Voting": not_voting}


def _snapshot(
    roll: dict[str, Any], key: str = "ocd-vote/k360", *, drop: tuple[str, ...] = ()
) -> VoteSnap:
    """The roll call as the os reader builds it from the rows the scraper imports; `drop`
    leaves out the casts of those options, as the unpatched scraper did."""
    chambers = _Chambers(MI, {"org-lower": Org("org-lower", "House", "lower", None)})
    casts = [
        (f"cast-{i}", name, option, None)
        for i, (option, name) in enumerate(
            (option, name)
            for option, names in roll["casts"].items()
            if option not in drop
            for name in names
        )
    ]
    return _vote(
        MI,
        chambers,
        key,
        "roll call Roll Call",
        ["passage"],
        "2026-09-22",
        "pass",
        "org-lower",
        roll["counts"],
        casts,
        {},
    )


def _rc(number: str) -> dict[str, Any]:
    return next(c["roll_calls"][number] for c, n in HOUSE if n == number)


# --- the fixtures and the patch ----------------------------------------------------------------


def test_the_patch_touches_only_the_michigan_scraper_and_applies_after_the_senate_one() -> None:
    lines = PATCH.read_text().splitlines()
    assert [line.split()[-1] for line in lines if line.startswith("+++ ")] == [
        "b/scrapers/mi/bills.py"
    ]
    added = "\n".join(line[1:] for line in lines if line.startswith("+") and line[1:2] != "+")
    assert "def unnamed_voters(self, results, printed):" in added
    assert "for option, name in self.unnamed_voters(results, printed):" in added
    # The image applies the patches in name order, and this one's context is the Senate
    # patch's output.
    names = sorted(p.name for p in PATCHES.glob("*.patch"))
    assert names.index("mi-senate-vote-names.patch") < names.index(PATCH.name)


@pytest.mark.parametrize(("case", "number"), HOUSE, ids=[f"rc{n}" for _, n in HOUSE])
def test_every_house_member_is_on_the_roll_call_once(case: dict[str, Any], number: str) -> None:
    roll = case["roll_calls"][number]
    lines = _lines(roll["source"])
    members = _roll(lines)
    assert len(members) == 110  # the Michigan House's seats
    printed = _printed(lines, number)
    history = _history(case["page"], number)
    assert set(printed) == {"Yeas", "Nays"}  # the journal names no one else
    assert (printed["Yeas"], printed["Nays"]) == (history["Yeas"], history["Nays"])
    casts = roll["casts"]
    names = [name for names in casts.values() for name in names]
    assert len(names) == len(set(names)) and set(names) == set(members)
    assert len(casts["yes"]) == history["Yeas"] and len(casts["no"]) == history["Nays"]
    assert len(casts.get("not voting", [])) == history["Not Voting"]
    assert len(casts.get("excused", [])) == history["Excused"]
    counts = roll["counts"]
    assert counts["yes"] == history["Yeas"] and counts["no"] == history["Nays"]
    assert counts["excused"] == history["Excused"]
    assert counts["not voting"] == history["Not Voting"]


def test_the_seven_who_did_not_vote_on_roll_call_372() -> None:
    """The task's example: 101 to 2, 7 not voting. Five were excused at the opening roll and two
    were present; the House counts all seven as not voting, and so does the cast."""
    roll = _rc("372")
    assert roll["counts"] == {"yes": 101, "no": 2, "other": 0, "excused": 0, "not voting": 7}
    not_voting = roll["casts"]["not voting"]
    assert sorted(not_voting) == sorted(
        ["Scott", "Thompson", "Carter, B.", "Cavitt", "Whitsett", "Wilson", "Wooden"]
    )
    members = _roll(_lines(roll["source"]))
    assert {members[n] for n in not_voting} == {"present", "excused"}


@pytest.mark.parametrize("number", ["372", "143"])
def test_the_vote_sums_check_passes_with_the_members_who_did_not_vote(number: str) -> None:
    roll = _rc(number)
    snap = _snapshot(roll)
    assert sum(1 for c in snap.casts if c.position == "not_voting") == roll["counts"]["not voting"]
    assert counts_match(snap) is True
    before = _snapshot(roll, drop=("not voting", "excused"))
    assert counts_match(before) is False  # what production holds today


# --- committing the correction ----------------------------------------------------------------


def _admin(sql: str) -> None:
    conn = pg8000.dbapi.connect(host=HOST, database="postgres", user="kestrel", password="kestrel")
    conn.autocommit = True
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()


def _query(conn: Any, sql: str, *params: Any) -> list[tuple[Any, ...]]:
    cur = conn.cursor()
    cur.execute(sql, params)
    rows = [tuple(r) for r in cur.fetchall()]
    conn.commit()
    return rows


@pytest.fixture(scope="module")
def conn() -> Iterator[Any]:
    _admin(f"drop database if exists {SCRATCH} with (force)")
    for attempt in range(10):  # the template must have no open connections
        try:
            _admin(f"create database {SCRATCH} template {BASE}")
            break
        except pg8000.dbapi.DatabaseError:
            if attempt == 9:
                raise
            time.sleep(0.5)
    # Local development passwords: docs/decisions/0001-k01-local-database.md
    c = pg8000.dbapi.connect(
        host=HOST, database=SCRATCH, user="kestrel_normalizer", password="kestrel_normalizer"
    )
    try:
        ensure_jurisdiction(c, MI, {})
        c.cursor().execute(
            "insert into core.sessions (jurisdiction_id, identifier, name, kind, bill_numbering,"
            " start_date, end_date) values (%s, '2025-2026', '103rd Legislature',"
            " 'biennium', true, '2025-01-08', '2026-12-31') on conflict do nothing",
            (MI.id,),
        )
        c.commit()
        yield c
    finally:
        c.close()
        scratch_dbs.release(SCRATCH)


@pytest.fixture(scope="module")
def store(tmp_path_factory: pytest.TempPathFactory) -> LocalRawStore:
    return LocalRawStore(tmp_path_factory.mktemp("raw"))


def _bill(number: int, vote: VoteSnap) -> BillSnapshot:
    return BillSnapshot(
        source="openstates",
        source_key=f"ocd-bill/k360-{number}",
        jurisdiction_id=MI.id,
        session_identifier="2025-2026",
        bill_type="HB",
        base_number=number,
        identifier=f"HB {number}",
        origin_chamber_id="mi-lower",
        title="Health care",
        introduced_on=date(2025, 2, 20),
        actions=(
            ActionSnap(
                acted_on=date(2025, 2, 20),
                chamber_id="mi-lower",
                description="introduced by Representative Kelly",
                classification=("introduction",),
            ),
        ),
        votes=(vote,),
    )


def _commit(conn: Any, store: LocalRawStore, snap: BillSnapshot, kind: str) -> int:
    """One run of Open States for the bill, with the payload stored first (rule 3); returns
    the run id. The payload is the snapshot itself, so the same scrape is the same bytes."""
    run_id = start_run(conn, snap.source, MI.id, kind)
    raw = RawObject(
        RawRef(snap.source, snap.source_key),
        (
            RawPart(
                name="body",
                url=f"openstates-scrape://mi/bills#{snap.source_key}",
                fetched_at=datetime.now(UTC),
                http_status=200,
                media_type="application/json",
                body=snap.model_dump_json().encode(),
            ),
        ),
    )
    raw_id = store_raw(conn, store, run_id, raw)["body"]
    conn.commit()
    commit_snapshot(
        conn, snap, run_id=run_id, run_kind=kind, raw_object_id=raw_id, timezone=MI.timezone
    )
    return run_id


def _stored(conn: Any, key: str) -> tuple[Any, dict[str, int], tuple[str, ...]]:
    """The vote's counts_match, its casts by position, and its cast rows' ids."""
    ((vote_id, matched),) = _query(
        conn,
        "select id::text, counts_match from core.votes where source_key = %s"
        " and removed_at is null",
        key,
    )
    by = dict(
        _query(
            conn,
            "select position, count(*)::int from core.vote_casts where vote_id = %s"
            " group by position",
            vote_id,
        )
    )
    casts = tuple(
        r[0]
        for r in _query(
            conn, "select id::text from core.vote_casts where vote_id = %s order by id", vote_id
        )
    )
    return matched, by, casts


def _events(conn: Any, run_id: int) -> int:
    return _query(conn, "select count(*)::int from core.bill_events where run_id = %s", run_id)[0][
        0
    ]


def _bill_events(conn: Any, number: int) -> int:
    """Every event of the bill, from any run: an alert is only ever sent for one."""
    return _query(
        conn,
        "select count(*)::int from core.bill_events e join core.bills b on b.id = e.bill_id"
        " where b.jurisdiction_id = %s and b.base_number = %s",
        MI.id,
        number,
    )[0][0]


def test_the_baseline_stores_the_seven_and_writes_no_event(conn: Any, store: LocalRawStore) -> None:
    """Decision 0376's baseline: Open States' first Michigan run is a backfill. Over the stored
    copy without the seven, it stores them, counts_match turns true, and nothing is announced;
    the next run of the same scrape changes nothing."""
    key = "ocd-vote/k360-baseline"
    roll = _rc("372")
    old = _commit(conn, store, _bill(4135, _snapshot(roll, key, drop=("not voting",))), "backfill")
    assert _events(conn, old) == 0
    matched, by, _ = _stored(conn, key)
    assert matched is False and by == {"aye": 101, "nay": 2}

    fixed = _commit(conn, store, _bill(4135, _snapshot(roll, key)), "backfill")
    assert _events(conn, fixed) == 0
    matched, by, casts = _stored(conn, key)
    assert matched is True and by == {"aye": 101, "nay": 2, "not_voting": 7}

    again = _commit(conn, store, _bill(4135, _snapshot(roll, key)), "live")
    assert _events(conn, again) == 0
    assert _stored(conn, key) == (True, by, casts)
    assert _bill_events(conn, 4135) == 0


def test_a_live_rescrape_corrects_the_vote_without_announcing_it(
    conn: Any, store: LocalRawStore
) -> None:
    """After the baseline, Open States re-scrapes the session every 6 hours and updates a vote
    in place under its id. The stored vote takes the seven; an updated vote is not news, so the
    run writes no event, and the next run changes nothing."""
    key = "ocd-vote/k360-live"
    roll = _rc("143")
    _commit(conn, store, _bill(4136, _snapshot(roll, key, drop=("not voting",))), "backfill")
    fixed = _commit(conn, store, _bill(4136, _snapshot(roll, key)), "live")
    matched, by, casts = _stored(conn, key)
    assert matched is True and by == {"aye": 104, "nay": 2, "not_voting": 4}
    assert _events(conn, fixed) == 0
    again = _commit(conn, store, _bill(4136, _snapshot(roll, key)), "live")
    assert _events(conn, again) == 0
    assert _stored(conn, key) == (True, by, casts)
    assert _bill_events(conn, 4136) == 0
