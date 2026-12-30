"""K-254: a Colorado voice vote that tags an excused member, and a vote page that cannot be read.

HB26-1325 and its 17 vote pages were recorded once from leg.colorado.gov (fixtures/co_leg/
README.md, rule 14). Five of its committee votes passed "without objection": every member is
tagged `voice-vote` but one, tagged `Excused`. The parser took that tag for a recorded vote,
raised "a vote page mixes voice and recorded votes", and so dropped the whole bill.
"""

from __future__ import annotations

from collections import Counter
from datetime import date
from typing import Any

import pytest
from kestrel_ingest.adapters.co_leg import live, parse
from kestrel_ingest.adapters.co_leg.adapter import ColoradoAdapter, snapshot
from kestrel_ingest.backfill.seed import ensure_state
from kestrel_ingest.pipeline.commit import counts_match
from kestrel_ingest.pipeline.raw_store import LocalRawStore
from kestrel_ingest.pipeline.runner import run_refs
from kestrel_ingest.pipeline.runs import finish_run, start_run

from . import kit
from .co_leg_fixtures import body, raw_bill
from .kit import Recorded, ReplayHttp

TODAY = date(2026, 11, 26)
BILL = "HB26-1325"
EXCUSED = "https://leg.colorado.gov/committee_meeting_hearing_items/29947/votes/44261"
VOICE_EXCUSED = [
    "https://leg.colorado.gov/committee_meeting_hearing_items/29947/votes/44261",
    "https://leg.colorado.gov/committee_meeting_hearing_items/29947/votes/44262",
    "https://leg.colorado.gov/committee_meeting_hearing_items/29947/votes/44263",
    "https://leg.colorado.gov/committee_meeting_hearing_items/29947/votes/44264",
    "https://leg.colorado.gov/committee_meeting_hearing_items/29947/votes/44265",
    "https://leg.colorado.gov/committee_meeting_hearing_items/30964/votes/45736",
    "https://leg.colorado.gov/committee_meeting_hearing_items/30964/votes/45737",
    "https://leg.colorado.gov/committee_meeting_hearing_items/30964/votes/45738",
]


def test_the_recorded_page_is_a_voice_vote_with_an_excused_member() -> None:
    page = body(EXCUSED).decode()
    tags = Counter(t for t in parse.re.findall(r'class="vote-tag ([^"]+)"', page))
    assert tags == {"voice-vote": 12, "Excused": 1}
    assert parse._COUNT.findall(page) == []  # no counts: nobody's vote was recorded


@pytest.mark.parametrize("url", VOICE_EXCUSED)
def test_a_voice_vote_with_an_excused_member_is_a_voice_vote(url: str) -> None:
    vote, committee = parse.parse_committee_vote(body(url), url)
    assert committee.startswith(("House ", "Senate "))
    assert vote is not None
    assert (vote.record_kind, vote.result) == ("voice", "pass")
    # Attendance is not a vote: a voice vote stores no casts and no counts, like the other
    # Colorado voice votes (K-122).
    assert vote.casts == () and vote.reported_counts == {}


def test_a_page_with_recorded_and_voice_votes_still_fails() -> None:
    """A Yes or No beside voice-vote tags is a real mix the parser cannot split: it fails."""
    page = body(EXCUSED).replace(b'vote-tag Excused"', b'vote-tag Yes"')
    with pytest.raises(parse.ShapeChanged, match="mixes voice and recorded"):
        parse.parse_committee_vote(page, EXCUSED)


def test_the_bill_parses_with_every_vote() -> None:
    snap = snapshot(raw_bill(BILL), TODAY)
    assert snap.identifier == "HB 1325"
    assert len(snap.votes) == 17
    assert snap.votes_unread == ()
    kinds = Counter(v.record_kind for v in snap.votes)
    assert kinds == {"voice": 9, "roll_call": 8}
    for vote in snap.votes:
        if vote.record_kind == "voice":
            assert vote.casts == () and vote.reported_counts == {}
            continue
        # Vote sums (section 6): casts by position equal the reported counts.
        assert counts_match(vote) is True, vote.source_key
        tally = Counter(c.position for c in vote.casts)
        assert {k: v for k, v in vote.reported_counts.items() if v} == dict(tally)
        assert {c.position for c in vote.casts} <= set(parse.POSITION.values())


def _broken(raw: Any, url: str) -> Any:
    parts = tuple(
        p if p.url != url else p.__class__(p.name, p.url, p.fetched_at, 200, p.media_type, b"")
        for p in raw.parts
    )
    return raw.__class__(raw.ref, parts)


def test_a_vote_page_that_cannot_be_read_fails_only_that_vote() -> None:
    url = "https://leg.colorado.gov/bill_votes/30020"
    skipped: list[str] = []
    snap = snapshot(_broken(raw_bill(BILL), url), TODAY, skipped)
    assert len(snap.votes) == 16
    assert snap.votes_unread == ("co-leg:bill_votes:30020",)
    assert len(skipped) == 1 and skipped[0].startswith(f"{BILL} {url}: ShapeChanged")
    assert snap.actions  # the rest of the bill is kept


@pytest.fixture
def co(conn: Any) -> Any:
    ensure_state(conn, "co")
    live.ensure_regular_session(conn, 2026)
    conn.commit()
    return conn


def _routes(broken: str | None = None) -> dict[str, Recorded]:
    raw = raw_bill(BILL)
    return {p.url: Recorded(b"" if p.url == broken else p.body, "text/html") for p in raw.parts}


def _commit(conn: Any, store: LocalRawStore, routes: dict[str, Recorded]) -> Any:
    adapter = ColoradoAdapter(ReplayHttp(routes), TODAY)
    run_id = start_run(conn, parse.SOURCE, parse.CO, "backfill")
    result = run_refs(
        conn, adapter, store, run_id, "backfill", [adapter.ref(BILL)], timezone=parse.TZ
    )
    finish_run(conn, run_id, "succeeded", dict(result.counts), result.errors)
    return result


def test_an_unreadable_vote_page_keeps_the_stored_vote(co: Any, store: LocalRawStore) -> None:
    first = _commit(co, store, _routes())
    assert first.errors == [] and first.counts["changed"] == 1
    votes = "select count(*) from core.votes where removed_at is null"
    assert kit.count(co, votes) == 17
    assert kit.count(co, "select count(*) from core.votes where record_kind = 'voice'") == 9
    assert (
        kit.count(
            co,
            "select count(*) from core.vote_casts c join core.votes v"
            " on v.id = c.vote_id where v.record_kind = 'voice'",
        )
        == 0
    )

    url = "https://leg.colorado.gov/bill_votes/30020"
    later = _commit(co, store, _routes(broken=url))
    assert later.errors == []  # the bill is not failed
    assert later.counts["skipped"] == 1
    assert kit.count(co, votes) == 17  # and its stored roll call is not removed
    assert (
        kit.count(
            co,
            "select count(*) from core.votes where source_key = %s and removed_at is null",
            "co-leg:bill_votes:30020",
        )
        == 1
    )
