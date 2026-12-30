"""K-131 Iowa parsers on fixtures recorded once from legis.iowa.gov (decision 0162, rule 14).

The fixtures are the 2026 special session day, October 2: HF 2801 passed both chambers and was
signed, SF 2508 (its companion) was withdrawn, and HSB 785 was the study bill renumbered as
HF 2801. See tests/fixtures/ia_legis/README.md.
"""

from __future__ import annotations

import gzip
from collections import Counter
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ia_legis import parse as p
from kestrel_ingest.pipeline.commit import counts_match

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ia_legis"
OCT2 = date(2026, 10, 2)


def page(name: str) -> bytes:
    return gzip.decompress((FIXTURES / name).read_bytes())


def test_general_assembly_and_session() -> None:
    assert p.general_assembly(date(2025, 1, 13)) == 91
    assert p.general_assembly(OCT2) == 91
    assert p.general_assembly(date(2027, 1, 11)) == 92
    assert p.session_identifier(91) == "2025-2026"  # Open States' name (decision 0144)
    assert p.session_identifier(92) == "2027-2028"


def test_the_session_daily_url_passes_every_action_code() -> None:
    url = p.session_daily_url(OCT2, 91)
    assert url.endswith("date=10/02/2026&ga=91&dailyAction=1,2,3,4,5,6,7,8,9")
    assert "layout=false" in url


def test_bill_names() -> None:
    assert p.bill_name("HF2801").identifier == "HF 2801"
    assert p.bill_name("HSB 785").chamber_id == "ia-lower"
    assert p.bill_name("S.F. 2508").chamber_id == "ia-upper"
    with pytest.raises(p.NotABill):
        p.bill_name("5362DP")  # a Legislative Services Bureau draft (decision 0144)


def test_session_daily_lists_every_line() -> None:
    entries, skipped = p.parse_session_daily(page("daily-20261002.html.gz"))
    assert skipped == []
    assert [(e.section, e.bill.name) for e in entries] == [
        ("Voted out of Senate", "HF2801"),
        ("Voted out of House", "HF2801"),
        ("Voted out of Senate Committee", "SF2508"),
        ("Voted out of House Committee", "HSB785"),
        ("Withdrawn", "SF2508"),
        ("Signed by Governor", "HF2801"),
    ]
    assert entries[0].status.endswith("Passed Senate, yeas 28, nays 19. S.J. 1046.")
    assert len({e.digest(OCT2) for e in entries}) == 6


def test_a_day_with_nothing_filed_is_empty() -> None:
    assert p.parse_session_daily(page("daily-20261001.html.gz")) == ([], [])


def test_a_page_that_is_not_the_fragment_raises() -> None:
    with pytest.raises(ValueError):
        p.parse_session_daily(b"<html>maintenance</html>")


def test_history_in_the_open_states_form() -> None:
    bill = p.bill_name("HF2801")
    h = p.parse_history(page("history-HF2801.html.gz"), bill)
    assert h.title == (
        "A bill for an act modifying the major economic growth attraction program, and "
        "including effective date provisions."
    )
    assert [(s.name_raw, s.kind) for s in h.sponsors] == [
        ("COMMITTEE ON WAYS AND MEANS", "primary")
    ]
    assert h.signed_url == (
        "https://www.legis.iowa.gov/docs/publications/LGE/91/Attachments/HF2801_GovLetter.pdf"
    )
    rows = [
        (a.acted_on.isoformat(), a.chamber_id, a.description, a.classification) for a in h.actions
    ]
    assert rows == [
        ("2026-10-02", "ia-lower", "Introduced, placed on Ways and Means calendar.", ()),
        ("2026-10-02", "ia-lower", "Passed House, yeas 75, nays 17.", ("passage",)),
        ("2026-10-05", "ia-lower", "Explanation of vote.", ()),
        ("2026-10-02", "ia-lower", "Immediate message.", ()),
        ("2026-10-02", "ia-upper", "Message from House.", ()),
        ("2026-10-05", "ia-upper", "Read first time, attached to SF 2508.", ("reading-1",)),
        ("2026-10-02", "ia-upper", "Substituted for SF 2508.", ()),
        ("2026-10-02", "ia-upper", "Passed Senate, yeas 28, nays 19.", ("passage",)),
        ("2026-10-02", "ia-upper", "Immediate message.", ()),
        ("2026-10-02", "ia-lower", "Message from Senate.", ()),
        (
            "2026-10-02",
            "ia-lower",
            "Reported correctly enrolled, signed by Speaker and President, and sent to Governor.",
            (),
        ),
        ("2026-10-02", "ia-lower", "Signed by Governor.", ("executive-signature",)),
        ("2026-10-02", "ia-joint", "Fiscal note.", ()),
        ("2026-11-02", "ia-joint", "Fiscal note.", ()),
    ]


def test_history_reads_only_the_bills_own_table() -> None:
    """The HF 2801 page also prints HSB 785's history; none of its rows are HF 2801's."""
    h = p.parse_history(page("history-HF2801.html.gz"), p.bill_name("HF2801"))
    assert not any("renumbered" in a.description for a in h.actions)


def test_member_sponsors_and_joint_actions() -> None:
    h = p.parse_history(page("history-SF2508.html.gz"), p.bill_name("SF2508"))
    assert [s.name_raw for s in h.sponsors] == ["Reichman"]
    assert ("ia-joint", "other") == (h.actions[2].chamber_id, h.actions[2].actor)
    assert h.actions[2].description == "Subcommittee recommends passage."
    assert h.actions[-2].classification == ("withdrawal",)


def test_versions_from_the_billbook() -> None:
    bill = p.bill_name("HF2801")
    versions = p.parse_versions(page("billbook-HF2801.html.gz"), 91, bill)
    assert [(v.source_version_key, v.version_label, v.url) for v in versions] == [
        (
            "eg/html",
            "Enrolled with Governor's Action",
            "https://www.legis.iowa.gov/docs/publications/LGE/91/attachments/HF2801.html",
        ),
        (
            "eg/pdf",
            "Enrolled with Governor's Action",
            "https://www.legis.iowa.gov/docs/publications/LGE/91/HF2801.pdf",
        ),
        (
            "i/html",
            "Introduced",
            "https://www.legis.iowa.gov/docs/publications/LGI/91/attachments/HF2801.html",
        ),
        ("i/pdf", "Introduced", "https://www.legis.iowa.gov/docs/publications/LGI/91/HF2801.pdf"),
    ]


def test_snapshot_keys_like_open_states() -> None:
    bill = p.bill_name("HSB785")
    h = p.parse_history(page("history-HSB785.html.gz"), bill)
    snap = p.snapshot(h, p.parse_versions(page("billbook-HSB785.html.gz"), 91, bill), 91)
    assert (snap.jurisdiction_id, snap.session_identifier) == (p.IA, "2025-2026")
    assert (snap.bill_type, snap.base_number, snap.identifier) == ("HSB", 785, "HSB 785")
    assert snap.origin_chamber_id == "ia-lower"
    assert snap.classification == ("proposed bill",)
    assert snap.introduced_on == OCT2
    assert snap.source_key == "91/HSB785"


def _roll_calls(name: str, chamber: str) -> list[p.RollCall]:
    return p.parse_journal((FIXTURES / name).read_bytes(), chamber, OCT2)


def test_house_journal_roll_call() -> None:
    [rc] = _roll_calls("hjnl-20261002.pdf", p.LOWER)
    assert (rc.bill.name, rc.question, rc.result) == ("HF2801", "Shall the bill pass?", "pass")
    assert rc.counts == {"aye": 75, "nay": 17, "not voting": 8}
    names = [c.name_raw for c in rc.casts]
    assert "Speaker Grassley" in names  # a name wrapped onto the next line
    assert "Kniff McCulla" in names and "Johnson, C." in names
    assert rc.source_key == "HJNL/20261002/HF2801/1"


def test_senate_journal_roll_calls_across_a_page_break() -> None:
    rcs = _roll_calls("sjnl-20261002.pdf", p.UPPER)
    assert [(r.source_key, r.counts, r.result) for r in rcs] == [
        ("SJNL/20261002/SF2508/1", {"aye": 16, "nay": 29, "absent": 4}, "fail"),
        ("SJNL/20261002/SF2508/2", {"aye": 16, "nay": 29, "absent": 4}, "fail"),
        ("SJNL/20261002/HF2801/1", {"aye": 28, "nay": 19, "absent": 2}, "pass"),
    ]
    passage = rcs[2]
    assert "Trone Garriott" in [c.name_raw for c in passage.casts]  # two words, one member
    assert p.motion_kind(rcs[0].question) == "amendment"
    assert p.motion_kind(passage.question) == "passage"


@pytest.mark.parametrize(
    ("name", "chamber"), [("hjnl-20261002.pdf", p.LOWER), ("sjnl-20261002.pdf", p.UPPER)]
)
def test_vote_sums(name: str, chamber: str) -> None:
    """Casts by position equal the printed counts for every roll call (AGENTS.md section 6)."""
    for rc in _roll_calls(name, chamber):
        vote = p.vote_snap(rc)
        assert not rc.count_failed
        assert counts_match(vote) is True
        assert Counter(c.position for c in vote.casts)["aye"] == rc.counts["aye"]


def test_a_roll_call_that_does_not_add_up_keeps_counts_and_drops_casts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    body = (FIXTURES / "hjnl-20261002.pdf").read_bytes()
    lines = p.journal_lines(body)
    # The same journal with the first name of the ayes list cut, as a misprint would.
    i = next(k for k, line in enumerate(lines) if "The ayes were, 75" in line)
    j = next(k for k in range(i + 1, len(lines)) if lines[k].strip())
    lines[j] = "  ".join(lines[j].split("  ")[1:]).lstrip()
    monkeypatch.setattr(p, "journal_lines", lambda _: lines)
    [rc] = p.parse_journal(body, p.LOWER, OCT2)
    assert rc.count_failed and rc.casts == ()
    assert rc.counts == {"aye": 75, "nay": 17, "not voting": 8}
    assert counts_match(p.vote_snap(rc)) is False
