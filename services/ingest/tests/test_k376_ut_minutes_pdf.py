"""K-376: a Utah minutes link to the PDF copy is read as its HTML copy (decision 0446).

After K-375, the 2026GS fill still failed H.B. 491, H.B. 561 and S.B. 172 on every pass with
`ShapeChanged: not a committee minutes page`. All three were heard by House Transportation on
2026-02-25, whose agenda entry links `minutesURL: "/interim/2026/pdf/00001915.pdf"`. The runner
fetched that PDF and the HTML parse refused it. The same minutes are posted as HTML at
`/interim/2026/html/00001915.htm`.

The same minutes show two matching faults this task also fixes: "moved to pass HB0561 out
favorably as amended" was typed as an amendment, and "moved to adjourn", printed under the last
agenda item, was taken as a motion on H.B. 561.

The payloads are the three bill JSONs of 2026GS and the HTML minutes, recorded once for K-376
(tests/fixtures/k376_ut_minutes_pdf); no test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import json
from collections import Counter
from datetime import date
from pathlib import Path

from kestrel_ingest.adapters.ut_legislature.parse import (
    MinutesMatch,
    meeting_minutes,
    minutes_page,
    parse_bill,
    parse_minutes,
    wanted_minutes,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures" / "k376_ut_minutes_pdf"
TODAY = date(2026, 12, 2)
PDF = "/interim/2026/pdf/00001915.pdf"
HTML = "/interim/2026/html/00001915.htm"
FEB25 = date(2026, 2, 25)


def read(name: str) -> bytes:
    return gzip.decompress((FIXTURES / f"{name}.gz").read_bytes())


def feb25_votes(number: str) -> dict[str, object]:
    snap = parse_bill(
        read(f"{number}.json"), today=TODAY, minutes={HTML: read("minutes-00001915.htm")}
    )
    return {
        v.source_key: v for v in snap.votes if v.motion_kind == "committee" and v.voted_on == FEB25
    }


# --- the link ---------------------------------------------------------------------------------


def test_the_three_bills_link_the_pdf_minutes_of_one_meeting() -> None:
    for number in ("HB0491", "HB0561", "SB0172"):
        links = [a["minutesURL"] for a in json.loads(read(f"{number}.json"))["agendaList"]]
        assert PDF in links, number
        assert HTML in wanted_minutes(read(f"{number}.json")), number
        assert PDF not in wanted_minutes(read(f"{number}.json")), number


def test_a_pdf_link_names_its_html_copy() -> None:
    assert minutes_page(PDF) == HTML
    assert minutes_page(f"https://le.utah.gov{PDF}") == HTML
    assert minutes_page("/interim/2026/html/00001845.htm") == "/interim/2026/html/00001845.htm"
    # Another host's PDF, or a PDF that is not minutes, stays as it is.
    assert minutes_page("https://example.org/interim/2026/pdf/1.pdf").endswith(".pdf")
    assert minutes_page("/interim/2026/pdf/other.pdf") == "/interim/2026/pdf/other.pdf"
    raw = {"owner": "House Transportation Committee", "actionDate": "2026-02-25 09:10:00"}
    item = {
        "committeeName": "House Transportation Committee",
        "mtgDate": "2026-02-25 08:00:00.0",
        "minutesURL": PDF,
    }
    assert meeting_minutes({"agendaList": [item]}, raw) == HTML


# --- the casts --------------------------------------------------------------------------------


def test_every_roll_call_of_the_meeting_takes_its_members() -> None:
    expected = {
        "HB0491": {"40960", "40961"},
        "SB0172": {"40955"},
        "HB0561": {"40968", "40969", "40977"},
    }
    for number, keys in expected.items():
        votes = feb25_votes(number)
        assert {k.rsplit("/", 1)[1] for k in votes} == keys, number
        for key, vote in votes.items():
            counts = vote.reported_counts  # type: ignore[attr-defined]
            casts = Counter(c.position for c in vote.casts)  # type: ignore[attr-defined]
            assert not vote.count_failed, key  # type: ignore[attr-defined]
            assert casts["aye"] == counts["aye"] and casts["absent"] == counts["absent"], key
            assert sum(casts.values()) == 12, key


# --- the motions ------------------------------------------------------------------------------


def test_meeting_motions_name_no_bill() -> None:
    motions = parse_minutes(read("minutes-00001915.htm"))
    adjourn = [m for m in motions if "adjourn" in m.text]
    approve = [m for m in motions if "minutes" in m.text]
    assert len(adjourn) == 1 and adjourn[0].bills == ()
    assert len(approve) == 1 and approve[0].bills == ()


def test_a_motion_to_pass_as_amended_is_a_report() -> None:
    motions = parse_minutes(read("minutes-00001915.htm"))
    kinds = [(m.bills, m.kind) for m in motions if m.bills]
    assert kinds == [
        (("SB0172",), "report"),
        (("HB0491",), "amend"),
        (("HB0491",), "report"),
        (("HB0561",), "amend"),
        (("HB0561",), "amend"),
        (("HB0561",), "report"),
    ]


def test_the_report_roll_call_takes_the_motion_to_pass() -> None:
    data = json.loads(read("HB0561.json"))
    match = MinutesMatch("HB0561", {HTML: read("minutes-00001915.htm")})
    rolls = [
        r for r in data["actionHistoryList"] if str(r.get("voteID")) in {"40968", "40969", "40977"}
    ]
    rolls.sort(key=lambda r: int(r["voteID"]))
    picked = [match.find(meeting_minutes(data, r), r) for r in rolls]
    assert [p.text.split("The motion")[0].rstrip(". ") if p else None for p in picked] == [
        "Rep. Thurston moved to amend HB0561 with Amendment #1",
        "Rep. Thurston moved to amend HB0561 with Amendment #2",
        "Rep. Romero moved to pass HB0561 out favorably as amended",
    ]
