"""K-369: a Wisconsin committee record whose heading names a Joint Survey Committee.

The Record of Committee Proceedings for 2025 Assembly Bill 461 (document 1973890) and Senate
Bill 454 (1973891) opens "Joint Survey Committee on Tax Exemptions", a name with words before
"Committee on". The heading pattern took only "Joint Committee on ..." or "... Committee", so
the record raised ShapeChanged and the whole bill was left unread on every pass. Recorded once
on 2026-12-01 (tests/fixtures/k369_wi_legis/README.md); the test never calls the site (rule 14).
"""

from __future__ import annotations

import gzip
from collections import Counter
from pathlib import Path

from kestrel_ingest.adapters.wi_legis import parse

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "k369_wi_legis"
SURVEY = "Joint Survey Committee on Tax Exemptions"


def raw(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def page(code: str) -> parse.Page:
    bill = parse.bill_ref(code)
    assert bill is not None
    return parse.proposal_page(raw(f"{code}.html"), bill)


def test_a_joint_survey_committee_record_names_its_committee() -> None:
    for doc_id in ("1973890", "1973891"):
        record = parse.committee_record(doc_id, raw(f"rocp-{doc_id}.html"))
        assert record.committee == SURVEY


def test_the_joint_survey_vote_has_member_names_that_add_up() -> None:
    p = page("ab461")
    rolls = {v: raw(f"roll-{v}.html") for row in p.history for v in row.votes}
    records = {r.doc_id: raw(f"rocp-{r.doc_id}.html") for r in p.records}
    snap = parse.snapshot(2025, p, rolls, records)
    survey = [
        v
        for v in snap.votes  # type: ignore[attr-defined]
        if "Joint Survey Committee on Tax Exemptions" in v.motion
    ]
    assert len(survey) == 1
    counts = Counter(c.position for c in survey[0].casts)
    assert (counts["aye"], counts["nay"]) == (5, 4)


def test_other_committee_headings_still_parse() -> None:
    for doc_id, committee in (
        ("1963183", "Committee on Ways and Means"),
        ("1973587", "Joint Committee on Finance"),
        ("1973048", "Committee on Agriculture and Revenue"),
    ):
        assert parse.committee_record(doc_id, raw(f"rocp-{doc_id}.html")).committee == committee
