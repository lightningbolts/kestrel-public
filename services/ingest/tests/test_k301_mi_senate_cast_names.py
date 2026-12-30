"""K-301 (decision 0376): Michigan roll calls name one member per cast and carry the printed
totals.

Production held Senate casts like "Albert Bellino Bumstead Daley", one cast for four
senators, from Open States rows scraped before upstream's fix (#5830). The pinned scraper
splits those rows; `infra/openstates/patches/mi-senate-vote-names.patch` fixes the two faults
it left. The patched scraper runs only in the image build (`infra/openstates/tests/
check_mi_votes.py`, AGENTS.md rule 22), against the same recorded journals and the same
`expected.json` as here. This test checks that file against the chamber's record, with no Open
States code: every cast is one member the journal itself lists that day, the counts are the
totals the bill's history line and the journal print, and Kestrel's vote sums check
(`_vote`, then `counts_match`, AGENTS.md section 6) passes on every roll call whose names
match, and holds the one the journal prints out of order.
"""

from __future__ import annotations

import gzip
import json
import re
from collections import Counter
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

import pytest
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS
from kestrel_ingest.openstates.source import Org, _Chambers, _vote
from kestrel_ingest.pipeline.commit import counts_match

ROOT = Path(__file__).resolve().parents[3]
FIXTURES = Path(__file__).parent / "fixtures" / "mi_votes"
MIRROR = ROOT / "infra" / "openstates" / "tests" / "mi_votes"
PATCH = ROOT / "infra" / "openstates" / "patches" / "mi-senate-vote-names.patch"
EXPECTED = json.loads((FIXTURES / "expected.json").read_text())
SENATE = [(case, number) for case in EXPECTED["bills"] for number in case["roll_calls"]]
# Rows production stored as one cast (2026-06-23, and the House on 2024-12-13).
RUN_TOGETHER = {"Geiss Greene Hertel", "McCann McMorrow Moss", "Witwer Xiong Young"}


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
    """A fixture in the charset it declares: most journals are utf-8, a few (exported from
    Word) windows-1252."""
    raw = gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())
    declared = re.search(rb"charset=([\w-]+)", raw[:4096])
    return raw.decode(declared.group(1).decode() if declared else "utf-8")


def _lines(journal: str) -> list[str]:
    parser = _Paragraphs()
    parser.feed(_read(journal))
    return parser.lines


def _members(lines: list[str]) -> set[str]:
    """Every member the journal lists at the start of the day, two to a line in some."""
    return {
        m.group(1)
        for line in lines
        for m in re.finditer(r"((?:\S+ ){0,2}?\S+)—(?:present|excused|absent)", line)
    }


def _printed(lines: list[str], number: str) -> dict[str, int]:
    """The journal's own totals from 'Roll Call No. <number>' (the House prints "Yeas—56" on
    that line) up to the next roll call."""
    start = next(i for i, line in enumerate(lines) if re.match(rf"Roll Call No\. {number}\b", line))
    totals: dict[str, int] = {}
    for k, line in enumerate(lines[start:]):
        if (k and line.startswith("Roll Call No.")) or line.startswith("In The Chair"):
            break
        for label, n in re.findall(r"(Yeas|Nays|Excused|Not Voting)—(\d+)", line):
            totals.setdefault(label, int(n))
    return totals


def _history(page: str, number: str) -> dict[str, int]:
    """The totals the bill's history line prints for the roll call."""
    match = re.search(
        rf"ROLL CALL # {number} YEAS (\d+) NAYS (\d+) EXCUSED (\d+) NOT VOTING (\d+)", _read(page)
    )
    assert match, f"no history line for roll call {number} in {page}"
    yeas, nays, excused, not_voting = (int(g) for g in match.groups())
    return {"Yeas": yeas, "Nays": nays, "Excused": excused, "Not Voting": not_voting}


def _snapshot(roll: dict[str, Any]) -> Any:
    """The roll call as the os reader builds it, from the rows the scraper imports."""
    j = JURISDICTIONS["mi"]
    chambers = _Chambers(j, {"org-upper": Org("org-upper", "Senate", "upper", None)})
    casts = [
        (f"cast-{i}", name, option, None)
        for i, (option, name) in enumerate(
            (option, name) for option, names in roll["casts"].items() for name in names
        )
    ]
    return _vote(
        j,
        chambers,
        "ocd-vote/k301",
        "PASSED ROLL CALL",
        ["passage"],
        "2026-06-23",
        "pass",
        "org-upper",
        roll["counts"],
        casts,
        {},
    )


def test_the_image_check_reads_the_same_fixtures() -> None:
    """The image's build context is infra/openstates/ alone, so its check reads a copy."""
    names = sorted(p.name for p in FIXTURES.iterdir() if p.name != "README.md")
    assert names == sorted(p.name for p in MIRROR.iterdir())
    for name in names:
        assert (MIRROR / name).read_bytes() == (FIXTURES / name).read_bytes(), name


def test_the_patch_touches_only_the_michigan_scraper_and_the_image_checks_it() -> None:
    lines = PATCH.read_text().splitlines()
    assert [line.split()[-1] for line in lines if line.startswith("+++ ")] == [
        "b/scrapers/mi/bills.py"
    ]
    added = "\n".join(line[1:] for line in lines if line.startswith("+") and line[1:2] != "+")
    assert "re.finditer(" in added
    assert 'vote.set_count("yes", printed.get("yeas", len(results["yes"])))' in added
    dockerfile = (ROOT / "infra" / "openstates" / "Dockerfile").read_text()
    assert "RUN python /opt/kestrel/tests/check_mi_votes.py" in dockerfile
    assert dockerfile.index("patch -p1 --forward --fuzz=0") < dockerfile.index("check_mi_votes")


@pytest.mark.parametrize(("case", "number"), SENATE, ids=[f"rc{n}" for _, n in SENATE])
def test_each_senate_cast_is_one_member_and_the_counts_are_printed(
    case: dict[str, Any], number: str
) -> None:
    roll = case["roll_calls"][number]
    lines = _lines(roll["source"])
    members = _members(lines)
    names = [name for names in roll["casts"].values() for name in names]
    assert names and set(names) <= members  # no run-together row, no stray line
    assert len(names) == len(set(names))
    assert not RUN_TOGETHER & set(names)
    printed = _printed(lines, number)
    assert printed == _history(case["page"], number)
    counts = roll["counts"]
    assert counts["yes"] == printed["Yeas"] and counts["no"] == printed["Nays"]
    assert counts.get("other", 0) + counts.get("excused", 0) + counts.get("not voting", 0) == (
        printed["Excused"] + printed["Not Voting"]
    )


@pytest.mark.parametrize("number", ["151", "152", "130"])
def test_a_roll_read_name_for_name_passes_the_vote_sums_check(number: str) -> None:
    """151 and 152 are the rows production stored run together; 130 has no stray lines."""
    case, roll = next((c, c["roll_calls"][n]) for c, n in SENATE if n == number)
    printed = _printed(_lines(roll["source"]), number)
    by_option = Counter({option: len(names) for option, names in roll["casts"].items()})
    assert by_option["yes"] == printed["Yeas"] and by_option["no"] == printed["Nays"]
    assert by_option["other"] == printed["Excused"] + printed["Not Voting"]
    snap = _snapshot(roll)
    assert len(snap.casts) == sum(printed.values())
    assert counts_match(snap) is True


def test_a_roll_the_journal_prints_out_of_order_is_held() -> None:
    """Roll call 159 of 2026-06-25 prints a Nays header in the middle of a table row, so one
    name reads as a nay. The counts are the printed 35 to 0, not the 34 to 1 read, so the vote
    sums check fails and the vote is held instead of stored as matching."""
    roll = next(c["roll_calls"]["159"] for c, n in SENATE if n == "159")
    assert roll["counts"]["yes"] == 35 and roll["counts"]["no"] == 0
    assert (len(roll["casts"]["yes"]), len(roll["casts"]["no"])) == (34, 1)
    assert counts_match(_snapshot(roll)) is False


def test_the_house_row_production_ran_together_is_three_members() -> None:
    house = EXPECTED["house"]
    lines = _lines(house["journal"])
    yeas = house["casts"]["yes"]
    assert set(house["casts"]) == {"yes"}
    assert len(yeas) == len(set(yeas)) == _printed(lines, house["roll_call"])["Yeas"] == 56
    assert set(yeas) <= _members(lines)
    assert {"Witwer", "Xiong", "Young", "Puri", "Rheingans", "Rogers"} <= set(yeas)
