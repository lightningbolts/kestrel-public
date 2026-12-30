"""K-109 parser fixtures (decision 0160): California pubinfo zips recorded once from
downloads.leginfo.legislature.ca.gov (tests/fixtures/ca_leginfo, rule 14). No database, no
network."""

from __future__ import annotations

import json
from collections import Counter
from datetime import UTC, date, datetime
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ca_leginfo import live, mirror, parse
from kestrel_ingest.adapters.ca_leginfo.pubinfo import BadPubinfo, read_table, read_zip, records
from kestrel_ingest.pipeline.stage import bill_state

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "ca_leginfo"
SB16, AB1039, ACR38 = "202520260SB16", "202520260AB1039", "202520260ACR38"


def tables(name: str) -> dict[str, list[dict[str, str | None]]]:
    return read_zip((FIXTURES / name).read_bytes())


def full() -> tuple[dict[str, mirror.Doc], mirror.Codes]:
    t = tables("pubinfo_daily_Thu.zip")
    return mirror.build(t), mirror.codes_of(t)


def snap(bill_id: str):  # type: ignore[no-untyped-def]
    docs, codes = full()
    return parse.parse_bill(bill_id, docs[bill_id], codes)


# --- the file format -----------------------------------------------------------------------------


def test_the_dat_format_reads_backticks_nulls_and_escapes() -> None:
    text = (
        "`a`\t12\tNULL\t`tab\tinside`\t`it`s`\t`back\\\\slash`\n`two\nlines`\t\t`x`\t``\t`y`\t`z`\n"
    )
    assert records(text) == [
        ["a", "12", None, "tab\tinside", "it`s", "back\\slash"],
        ["two\nlines", "", "x", "", "y", "z"],
    ]


def test_a_row_with_the_wrong_columns_stops_the_run() -> None:
    with pytest.raises(BadPubinfo, match="BILL_MOTION_TBL.dat row 1: 3 fields, expected 4"):
        read_table(b"`1`\t`x`\t`y`\n", "BILL_MOTION_TBL")


def test_a_version_id_names_its_bill() -> None:
    assert mirror.bill_of_version("20250SB1690CHP") == SB16
    assert mirror.bill_of_version("20250AB10099INT") == "202520260AB100"
    assert mirror.bill_of_version("20251AB199INT") == "202520261AB1"
    assert mirror.bill_of_version("garbage") is None


# --- parser snapshots ----------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("bill_id", "name"), [(SB16, "SB16"), (AB1039, "AB1039"), ("202520261AB1", "ABX11")]
)
def test_each_bill_parses_to_its_snapshot(bill_id: str, name: str) -> None:
    expected = json.loads((FIXTURES / "snapshots" / f"{name}.json").read_text())
    assert snap(bill_id).model_dump(mode="json") == expected


def test_bill_identity_follows_open_states_forms() -> None:
    s = snap(SB16)
    assert (s.session_identifier, s.bill_type, s.base_number, s.identifier) == (
        "20252026",
        "SB",
        16,
        "SB 16",
    )
    special = snap("202520261AB1")
    assert special.session_identifier == "20252026 Special Session 1"
    assert (special.bill_type, special.identifier) == ("ABX1", "ABX1 1")
    hr = snap("202520260HR1")
    assert (hr.origin_chamber_id, hr.simple_resolution, hr.classification) == (
        "ca-lower",
        True,
        ("resolution",),
    )


def test_a_measure_that_is_not_a_bill_is_skipped() -> None:
    docs, codes = full()
    with pytest.raises(parse.NotABill, match="GRP"):
        parse.parse_bill("202520260GRP1", docs["202520260GRP1"], codes)


def test_stages_come_from_the_history() -> None:
    docs, codes = full()
    stages = {
        b: bill_state(parse.parse_bill(b, d, codes), date(2026, 11, 26)).stage
        for b, d in docs.items()
        if b != "202520260GRP1"
    }
    assert stages[SB16] == "enacted"
    assert stages[AB1039] == "vetoed"
    assert stages["202520260AB10"] == "dead"
    assert stages[ACR38] == "introduced"
    s = bill_state(snap(SB16))
    assert (s.executive_action, s.enacted_on) == ("signed", date(2026, 9, 18))
    assert snap(SB16).session_law_cite == "Chapter 314, Statutes of 2026"


def test_actions_carry_chamber_executive_and_committee() -> None:
    actions = snap(SB16).actions
    first = actions[0]
    assert (first.chamber_id, first.classification) == ("ca-upper", ("introduction", "reading-1"))
    referral = next(a for a in actions if a.description == "Referred to Com. on RLS.")
    assert referral.committee_ref == "Rules"
    signed = next(a for a in actions if a.description == "Approved by the Governor.")
    assert (signed.chamber_id, signed.actor) == (None, "executive")
    # Double spaces in the Legislature's text are collapsed.
    assert all("  " not in a.description for a in actions)


def test_vote_sums_match_the_reported_counts() -> None:
    """Spec section 12: for every roll call, casts by position equal the reported counts.
    The one fixture roll call whose member rows disagree with its summary keeps no casts and
    waits for review (count_failed)."""
    docs, codes = full()
    checked = failed = 0
    for b, d in docs.items():
        if b == "202520260GRP1":
            continue
        for v in parse.parse_bill(b, d, codes).votes:
            if v.count_failed:
                failed += 1
                assert v.casts == ()
                continue
            tally: Counter[str] = Counter(c.position for c in v.casts)
            assert all(tally.get(p, 0) == n for p, n in v.reported_counts.items()), v.source_key
            assert set(v.reported_counts) <= {"aye", "nay", "not_voting"}
            checked += 1
    assert (checked, failed) == (35, 1)


def test_votes_say_aye_and_nay_and_keep_their_kinds() -> None:
    votes = {v.motion_kind: v for v in snap(SB16).votes}
    assert [v.day_seq for v in snap(SB16).votes if "FLOOR|" in v.source_key] == [1121, 1033, 6291]
    floor = next(
        v for v in snap(SB16).votes if v.chamber_id == "ca-upper" and v.motion_kind == "passage"
    )
    assert floor.reported_counts == {"aye": 29, "nay": 2, "not_voting": 9}
    assert Counter(c.position for c in floor.casts) == {"aye": 29, "nay": 2, "not_voting": 9}
    assert floor.threshold == "majority_elected" and floor.result == "pass"
    assert votes["committee"].threshold == "majority_committee"
    # "W/O REF. TO FILE" names how a motion reached the floor, not what it was.
    assert votes["other"].chamber_id == "ca-upper"
    ab100 = [(v.motion_kind, v.result) for v in snap("202520260AB100").votes]
    assert ("concurrence", "fail") in ab100 and ("concurrence", "pass") in ab100


def test_hearings_take_the_agenda_time_or_are_left_out() -> None:
    assert parse.agenda_time("1:30 p.m.") == (13, 30)
    assert parse.agenda_time("9 a.m.") == (9, 0)
    assert parse.agenda_time("09:00   AM") == (9, 0)
    assert parse.agenda_time("12 noon") == (12, 0)
    assert parse.agenda_time("Upon adjournment of Session") is None
    assert parse.agenda_time(None) is None
    hearing = next(h for h in snap(SB16).hearings if h.source_key.endswith("CS61/2025-05-12"))
    assert hearing.starts_at == datetime(2025, 5, 12, 17, 0, tzinfo=UTC)
    assert (hearing.chamber_id, hearing.committee_name) == ("ca-upper", "Appropriations")
    docs, codes = full()
    ab1 = docs["202520260AB1"]
    assert len(parse.parse_bill("202520260AB1", ab1, codes).hearings) < len(ab1["hearings"])


def test_versions_and_sponsors() -> None:
    s = snap(SB16)
    assert [v.version_label for v in s.versions][:2] == ["Introduced", "Amended Senate"]
    assert s.versions[-1].source_version_key == "20250SB1690CHP"
    assert "leginfo.legislature.ca.gov/faces/billPdf.xhtml" in s.versions[-1].url
    assert [(p.name_raw, p.kind, p.chamber_id) for p in s.sponsors] == [
        ("Blakespear", "primary", "ca-upper"),
        ("Dixon", "cosponsor", "ca-lower"),
    ]


# --- incrementals --------------------------------------------------------------------------------


def test_an_incremental_resends_whole_histories() -> None:
    """Every bill in a recorded incremental has the same history as in the later full dump,
    so a bill's history is replaced, never appended to (mirror's rule)."""
    docs, _ = full()
    for name in ("pubinfo_Thu.zip", "pubinfo_Fri.zip", "pubinfo_Tue.zip"):
        inc = mirror.build(tables(name))
        assert inc
        for bill_id, d in inc.items():
            assert d["history"] == docs[bill_id]["history"], (name, bill_id)


def test_applying_an_incremental_replaces_history_and_keeps_other_rows() -> None:
    docs, _ = full()
    before = json.loads(json.dumps(docs[SB16]))
    before["history"] = before["history"][:5]
    stored = {SB16: before}
    touched = mirror.apply(stored, tables("pubinfo_Fri.zip"))
    assert SB16 in touched
    assert stored[SB16]["history"] == docs[SB16]["history"]
    assert stored[SB16]["votes"] == docs[SB16]["votes"]  # the zip held no roll calls


def test_the_full_dump_url_is_the_last_finished_night() -> None:
    pacific_9pm_thu = datetime(2026, 11, 27, 5, 0, tzinfo=UTC)  # 9 PM Thursday Pacific
    assert live.full_url(pacific_9pm_thu).endswith("/pubinfo_daily_Wed.zip")
    pacific_11pm_thu = datetime(2026, 11, 27, 7, 0, tzinfo=UTC)
    assert live.full_url(pacific_11pm_thu).endswith("/pubinfo_daily_Thu.zip")
    assert live.incremental_url("Mon") == f"{live.HOST}/pubinfo_Mon.zip"
    assert "//leginfo.legislature" not in live.HOST


def test_the_fixtures_are_small_and_listed() -> None:
    manifest = json.loads((FIXTURES / "manifest.json").read_text())
    for name, entry in manifest["files"].items():
        assert (FIXTURES / name).stat().st_size == entry["cut_bytes"] < 1_000_000
        assert entry["url"].startswith("https://downloads.leginfo.legislature.ca.gov/")
        assert entry["last_modified"] and entry["etag"]
