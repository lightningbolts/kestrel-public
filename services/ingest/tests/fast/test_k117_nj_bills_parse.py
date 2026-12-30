"""K-117 New Jersey bills from the text database: parsing (decision 0234).

The fixture is the legislature's `DB2026_TEXT.zip` as served at 06:02 UTC on 2026-11-27, cut
down to 41 bills (tests/fixtures/nj_njleg_bills/README.md), and the site's own history of 37 of
them, the `billHistory` answer behind each bill page. No test calls the site (rule 14).
"""

from __future__ import annotations

import gzip
import io
import json
import zipfile
from datetime import date
from pathlib import Path

import pytest
from kestrel_ingest.adapters.nj_njleg.bills import (
    ACTION_CODES,
    Committee,
    expand,
    parse_text_zip,
    read_tables,
    session_of,
    text_zip_url,
)
from kestrel_ingest.adapters.nj_njleg.bills_live import open_sessions
from kestrel_ingest.snapshot import BillSnapshot

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "nj_njleg_bills"


def text_zip() -> bytes:
    return (FIXTURES / "DB2026_TEXT.zip").read_bytes()


def histories() -> dict[str, list[dict[str, str]]]:
    return {
        p.name.removeprefix("history-").removesuffix(".json.gz"): json.loads(
            gzip.decompress(p.read_bytes())
        )
        for p in sorted(FIXTURES.glob("history-*.json.gz"))
    }


def bills() -> dict[str, BillSnapshot]:
    return {f"{b.bill_type}{b.base_number}": b for b in parse_text_zip(text_zip(), "222").bills}


def test_urls_and_sessions() -> None:
    assert text_zip_url("222") == "https://pub.njleg.gov/leg-databases/2026data/DB2026_TEXT.zip"
    assert text_zip_url("223") == "https://pub.njleg.gov/leg-databases/2028data/DB2028_TEXT.zip"
    assert session_of(2026) == session_of(2027) == "222" and session_of(2028) == "223"
    assert open_sessions(date(2026, 11, 27)) == ["222"]
    assert open_sessions(date(2027, 12, 31)) == ["222"]
    # The January a new Legislature starts, the old one's file can still change.
    assert open_sessions(date(2028, 1, 9)) == ["222", "223"]
    assert open_sessions(date(2028, 2, 1)) == ["223"]


def test_every_action_reads_as_the_site_prints_it() -> None:
    """Each recorded bill's history, row for row: the legislature's own wording and date."""
    parsed = bills()
    recorded = histories()
    assert len(recorded) == 37
    rows = 0
    for key, site in recorded.items():
        snap = parsed[key]
        mine = [(a.acted_on, a.description) for a in snap.actions]
        theirs = [
            (
                date(*map(int, (s["ActionDate"].split("/")[i] for i in (2, 0, 1)))),
                " ".join(s["HistoryAction"].split()),
            )
            for s in site
        ]
        assert mine == theirs, key
        rows += len(mine)
    assert rows > 150


def test_the_fixture_holds_no_unknown_code() -> None:
    parsed = parse_text_zip(text_zip(), "222")
    assert parsed.unknown_codes == {}
    assert len(parsed.bills) == 41


def test_an_unknown_code_keeps_its_text_and_has_no_class() -> None:
    committees = {"ATR": Committee("ATR", "Transportation and Independent Authorities", "A")}
    act = expand("NEW THING", "(Smith)", committees)
    assert (act.description, act.classification, act.known) == ("NEW THING (Smith)", (), False)
    act = expand("INT 1RA REF ATR", "", committees)
    assert act.description == (
        "Introduced, Referred to Assembly Transportation and Independent Authorities Committee"
    )
    assert act.classification == ("introduction", "referral-committee")
    assert act.committee is not None and act.committee.code == "ATR"
    # A desk copy's first word is a committee code too, and stays a part of the code.
    assert expand("SEN COPY ON DESK", "", {"SEN": Committee("SEN", "Environment", "S")}).known
    assert all(v[0] for v in ACTION_CODES.values())


def test_an_enacted_bill() -> None:
    a796 = bills()["A796"]
    assert a796.identifier == "A 796"
    assert a796.source_key == "222/A796"
    assert a796.origin_chamber_id == "nj-lower"
    assert a796.session_law_cite == "P.L.2026, c.32"
    assert a796.effective_on == date(2026, 7, 7)
    assert a796.introduced_on == date(2026, 1, 13)
    assert a796.subjects == ("PUBLIC UTIL",)
    assert [(v.version_label, v.version_date, v.url) for v in a796.versions] == [
        ("Introduced", date(2026, 1, 13), "https://pub.njleg.gov/Bills/2026/A1000/796_I1.HTM"),
        ("Reprint 1", date(2026, 2, 12), "https://pub.njleg.gov/Bills/2026/A1000/796_R1.HTM"),
        ("Reprint 2", date(2026, 3, 19), "https://pub.njleg.gov/Bills/2026/A1000/796_R2.HTM"),
        ("Reprint 3", date(2026, 5, 28), "https://pub.njleg.gov/Bills/2026/A1000/796_R3.HTM"),
        ("Reprint 4", date(2026, 6, 18), "https://pub.njleg.gov/Bills/2026/A1000/796_R4.HTM"),
        ("P.L.2026, c.32", date(2026, 7, 7), "https://pub.njleg.gov/Bills/2026/PL26/32_.HTM"),
    ]
    primes = [s for s in a796.sponsors if s.kind == "primary"]
    assert [s.name_raw for s in primes][:3] == [
        "Bailey, David",
        "Danielsen, Joe",
        "Calabrese, Clinton",
    ]
    assert {s.chamber_id for s in primes[:3]} == {"nj-lower"}
    last = a796.actions[-1]
    assert (last.description, last.chamber_id, last.actor) == (
        "Approved P.L.2026, c.32.",
        None,
        "executive",
    )
    assert "became-law" in last.classification


def test_bill_kinds() -> None:
    parsed = bills()
    assert parsed["SR18"].simple_resolution and parsed["SR18"].classification == ("resolution",)
    assert parsed["SCR135"].classification == ("concurrent resolution",)
    assert not parsed["SCR135"].simple_resolution
    assert parsed["AJR168"].classification == ("joint resolution",)
    assert parsed["S2260"].origin_chamber_id == "nj-upper"


def test_a_changed_file_shape_stops_the_parse() -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(text_zip())) as z, zipfile.ZipFile(out, "w") as w:
        for info in z.infolist():
            if info.filename != "BILLHIST.TXT":
                w.writestr(info, z.read(info))
    with pytest.raises(ValueError, match="BILLHIST"):
        read_tables(out.getvalue())
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(text_zip())) as z, zipfile.ZipFile(out, "w") as w:
        for info in z.infolist():
            body = z.read(info)
            if info.filename == "BILLHIST.TXT":
                body = body.replace(b'"DateAction"', b'"ActionDate"', 1)
            w.writestr(info, body)
    with pytest.raises(ValueError, match="DateAction"):
        read_tables(out.getvalue())
