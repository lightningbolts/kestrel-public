"""Washington rules (K-938, decision 0839): the WAC and the State Register.

The parser tests read the recorded files (fixtures/k938_rules, README there). The database tests
run as kestrel_normalizer in one transaction that is rolled back, and replay the recorded files
under their real URLs: no test calls the source (rule 14). They check that the files load to the
expected rows, that the same files read twice write nothing (rule 4), that a before/after pair
writes exactly the expected rule events, that a backfill writes none (rule 5), and that the
statute and bill links resolve only on a certain match.
"""

from __future__ import annotations

import json
import re
from datetime import date, time
from pathlib import Path

import pytest
from kestrel_ingest.rules import store, text, wa_wac, wa_wsr

FIXTURES = Path(__file__).parent / "fixtures" / "k938_rules"
MANIFEST: dict[str, str] = json.loads((FIXTURES / "manifest.json").read_text())
TODAY = date(2026, 12, 22)
FILINGS = sorted(
    n for n in MANIFEST if n.startswith("wsr-2") and re.match(r"wsr-\d\d-\d\d-\d{3}\.htm$", n)
)


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


def filing(name: str) -> wa_wsr.Filing:
    number = name.removeprefix("wsr-").removesuffix(".htm")
    return wa_wsr.parse_filing(fixture(name), number)


# --- the register: parsers ---------------------------------------------------------------------


def test_each_filing_kind_parses_to_its_facts() -> None:
    final = filing("wsr-26-24-033.htm")
    assert (final.kind, final.source_kind, final.agency) == (
        "final",
        "PERMANENT RULES",
        "DEPARTMENT OF AGRICULTURE",
    )
    assert (final.filed_on, final.effective_on) == (date(2026, 11, 23), date(2026, 12, 24))
    assert final.prior_numbers == ["26-20-084"]
    assert final.authority == [
        "RCW 69.25.030",
        "RCW 69.25.080",
        "RCW 69.25.100",
        "RCW 69.25.170",
        "RCW 16.36.040",
    ]
    actions = {(s.cite, s.action) for s in final.sections}
    assert ("WAC 16-104-005", "adds") in actions
    assert ("WAC 16-104-130", "amends") in actions
    assert ("WAC 16-104-140", "repeals") in actions
    assert len(final.sections) == 25  # 7 new, 8 amended, 10 repealed
    assert next(s.caption for s in final.sections if s.cite == "WAC 16-104-140") == (
        "Terms descriptive of the shell."
    )

    pre = filing("wsr-26-24-065.htm")
    assert pre.kind == "preproposal"
    assert pre.title == "Chapter 16-324 WAC, Certification of seed potatoes."
    assert pre.authority == ["RCW 15.14.015"]
    assert {(s.cite, s.action) for s in pre.sections} == {
        ("WAC 16-324-409", "mentions"),
        ("WAC 16-324-385", "mentions"),
        ("WAC 16-324", "mentions"),
    }
    assert pre.prior_numbers == []

    prop = filing("wsr-26-24-057.htm")
    assert prop.kind == "proposed"
    assert prop.title == "Chapter 16-483 WAC, Grape pest quarantine."
    assert prop.prior_numbers == ["26-13-106"]
    assert (prop.comments_close_on, prop.intended_adoption_on) == (
        date(2027, 1, 6),
        date(2027, 1, 13),
    )
    assert prop.authority == ["RCW 17.24.011", "RCW 17.24.041"]
    assert prop.implements == ["RCW 17.24"]
    assert prop.hearings == [
        wa_wsr.Hearing(
            date(2027, 1, 6),
            time(10, 0),
            "via Microsoft Teams conference call",
            "https://teams.microsoft.com/meet/2975729097237153?p=U1gDMJE9pfCCNGmSJo",
        )
    ]
    assert prop.summary is not None and prop.summary.startswith("Xiphinema index (dagger nematode)")

    supp = filing("wsr-26-24-058.htm")
    assert supp.kind == "supplemental"
    assert supp.prior_numbers == ["25-05-039", "25-21-030"]
    assert supp.hearings[0].held_on == date(2027, 1, 28)

    expe = filing("wsr-26-24-035.htm")
    assert expe.kind == "expedited"
    assert expe.comments_close_on == date(2027, 2, 1)  # the objection deadline
    assert [(s.cite, s.action) for s in expe.sections] == [("WAC 173-219-330", "amends")]

    emer = filing("wsr-26-24-096.htm")
    assert emer.kind == "emergency"
    assert (emer.filed_on, emer.effective_on) == (date(2026, 11, 30), date(2026, 11, 30))
    assert emer.authority == ["RCW 43.83B"]
    assert len([s for s in emer.sections if s.action == "adds"]) == 14

    withdrawal = filing("wsr-26-17-073.htm")
    assert withdrawal.kind == "withdrawal"
    assert withdrawal.prior_numbers == ["26-03-002"]
    assert filing("wsr-26-20-092.htm").prior_numbers == ["26-16-043"]

    notice = filing("wsr-26-24-005.htm")
    assert (notice.kind, notice.sub_agency) == (
        "notice",
        "Recreation and Conservation Funding Board",
    )
    assert filing("wsr-26-24-117.htm").kind == "other"  # a rules agenda
    assert filing("wsr-26-24-059.htm").kind == "other"  # a notice of appeal


def test_a_filing_names_only_the_filings_it_continues() -> None:
    # 26-24-064 also says the commission "adopted rules, under WSR 26-11-022": not its own chain.
    f = filing("wsr-26-24-064.htm")
    assert f.prior_numbers == ["26-16-035"]
    assert f.sub_agency == "Board of Osteopathic Medicine and Surgery"


# Names, phone numbers, and emails printed in the fixtures' contact paragraphs.
CONTACTS = (
    "Gloriann Robinson",
    "Amy Clow",
    "Scott Brooks",
    "Alison Halpern",
    "Becky Cornwall",
    "Julia McNamara",
    "Megan Montgomery",
    "Cindy Kay",
    "Bari Schreiner",
    "Kyle Lapham",
    "David Rose",
    "Kristin Beneski",
)
_PHONE = re.compile(r"\b\d{3}[-.]\d{3}[-.]\d{4}\b")


@pytest.mark.parametrize("name", FILINGS + ["wsr-26-17-073.htm", "wsr-26-20-092.htm"])
def test_no_contact_details_are_kept(name: str) -> None:
    f = filing(name)
    kept = json.dumps(f.canonical())
    assert not re.search(r"[\w.+-]+@[\w-]+(?:\.[\w-]+)+", kept)  # a meeting link may hold an @
    assert not any(c in kept for c in CONTACTS), name
    # A WAC cite has a phone number's shape; nothing else may.
    assert not [
        p
        for p in _PHONE.findall(kept)
        if f"WAC {p}" not in kept and p not in kept.split("WAC ")[-1]
    ]


def test_bills_and_session_laws_are_read_as_one_cite() -> None:
    assert filing("wsr-26-24-049.htm").bills == [
        wa_wsr.BillMention("SHB 2088 (chapter 18, Laws of 2026)", "SHB 2088", 18, 2026, 2026)
    ]
    assert filing("wsr-26-24-041.htm").bills == [
        wa_wsr.BillMention("chapter 268, Laws of 2026 (ESSB 5998)", "ESSB 5998", 268, 2026, 2026)
    ]
    assert filing("wsr-26-24-092.htm").bills == [
        wa_wsr.BillMention("chapter 261, Laws of 2026", None, 261, 2026, 2026)
    ]
    # Named twice, once with its law: one mention.
    assert [b.bill for b in filing("wsr-26-24-052.htm").bills] == ["SHB 2339"]
    # A bill named in a sentence with its session year, and one with none.
    found = wa_wsr.bill_mentions(
        "Engrossed Second Substitute House Bill 1234 passed in the 2025 legislative session. "
        "SB 5001 also applies."
    )
    assert [(b.bill, b.year) for b in found] == [("E2SHB 1234", 2025), ("SB 5001", None)]
    # A special session's law is not a regular session's chapter.
    assert wa_wsr.bill_mentions("chapter 3, Laws of 2025, 1st sp. sess.") == []


def test_cites_lists_and_scrub() -> None:
    assert text.rcw_cites("RCW 69.25.030, 69.25.080, and 16.36.040. RCW 34.05.328 (5)(a)") == [
        "RCW 69.25.030",
        "RCW 69.25.080",
        "RCW 16.36.040",
        "RCW 34.05.328",
    ]
    assert text.rcw_cites("chapters 18.79 and 18.80 RCW") == ["RCW 18.79", "RCW 18.80"]
    assert text.wac_cites("chapters 246-290 and 246-291 WAC; WAC 182-507-0125") == [
        "WAC 182-507-0125",
        "WAC 246-290",
        "WAC 246-291",
    ]
    assert text.scrub("Call 360-902-2041, TTY 711, or a.b@agr.wa.gov about WAC 182-507-0125.") == (
        "Call , , or about WAC 182-507-0125."
    )


def test_agency_table_and_issue_contents() -> None:
    rows = wa_wsr.parse_agencies(fixture("agency-wac.htm"))
    by = {r.name: r for r in rows}
    assert len(rows) == 819
    assert by["Agriculture, Department of"].titles == ("16", "24", "60", "142", "224")
    assert by["Board of Osteopathic Medicine and Surgery"].parent == "Health, Department of"
    assert by["Accountancy, Board of"].url == (
        "http://lawfilesext.leg.wa.gov/law/wsr/agency/Accountancy,Boardof.htm"
    )
    n = wa_wsr.normalize_agency
    assert (
        n("Agriculture, Department of")
        == n("DEPARTMENT OF AGRICULTURE")
        == "department of agriculture"
    )
    assert n("Governor, Office of the") == n("OFFICE OF THE GOVERNOR")
    assert n("Evergreen State College, The") == "evergreen state college"

    toc = wa_wsr.parse_toc(fixture("wsr-26-24.htm"))
    assert len(toc) == 147
    assert toc["26-24-064"].agencies == (
        "Board of Osteopathic Medicine and Surgery",
        "Health, Department of",
    )
    assert toc["26-24-033"] == wa_wsr.TocRow("26-24-033", ("Agriculture, Department of",), "PERM")

    root = wa_wsr.parse_listing(fixture("wsr-root.html"), MANIFEST["wsr-root.html"])
    years = [y for y, _ in wa_wsr.years(root)]
    assert years[0] == 1997 and 2026 in years and 2027 in years
    issues = wa_wsr.issues(
        wa_wsr.parse_listing(fixture("wsr-2026.html"), MANIFEST["wsr-2026.html"]), 2026
    )
    assert [i for i, _ in issues][:2] == ["26-01", "26-02"] and len(issues) == 24
    listing = wa_wsr.parse_listing(fixture("wsr-2026-24.html"), MANIFEST["wsr-2026-24.html"])
    files = wa_wsr.issue_files(listing, "26-24")
    assert len(files.filings) == 148  # 147 of the issue and one reprint, 26-23-081
    assert files.toc is not None and files.toc.url == MANIFEST["wsr-26-24.htm"]


# --- the WAC: parsers -------------------------------------------------------------------------


def test_wac_names_headings_and_listing() -> None:
    assert wa_wac.node_for("WAC 16 TITLE") == wa_wac.Node("title", "WAC 16", None, "0016")
    assert wa_wac.node_for("WAC 16 - 104 CHAPTER") == wa_wac.Node(
        "chapter", "WAC 16-104", "WAC 16", "0016-0104"
    )
    assert wa_wac.node_for("WAC 173 -219 -330") == wa_wac.Node(
        "section", "WAC 173-219-330", "WAC 173-219", "0173-0219-330"
    )
    assert wa_wac.node_for("WAC 495D TITLE") is not None
    assert wa_wac.node_for("Images") is None
    # A subchapter heading ("DEFINITIONS") is filed among the sections but holds no text.
    assert wa_wac.node_for("WAC 4 - 30 -009999") is None
    assert wa_wac.node_for("WAC 4 - 30 -009999 SUBCAPTION") is None
    sec = wa_wac.node_for("WAC 16 - 104 -150")
    assert (
        sec is not None
        and sec.official_url == "https://app.leg.wa.gov/WAC/default.aspx?cite=16-104-150"
    )
    assert wa_wac.parse_title_heading(fixture("wac-16.htm")) == "AGRICULTURE, DEPARTMENT OF"
    root = wa_wac.parse_listing(fixture("wac-root.html"), MANIFEST["wac-root.html"])
    titles = [wa_wac.node_for(e.name) for e in root if e.is_dir]
    assert len([t for t in titles if t is not None]) == 228


def test_wac_section_with_tables() -> None:
    s = wa_wac.parse_section(fixture("wac-173-219-330.htm"), "WAC 173-219-330")
    assert s.title == "Performance standards."
    rows = s.body.split("\n")
    assert "Table 1: Minimum Biological Oxidation Performance Standards" in rows
    assert "CBOD5 | 25mg/L | 40 mg/L" in rows
    assert "pH (Groundwater recharge) | 6.5 s.u. | 8.5 s.u." in rows
    assert s.history == (
        "Statutory Authority: RCW 90.46.015. WSR 18-03-166 (Order 06-12), § 173-219-330, filed"
        " 1/23/18, effective 2/23/18"
    )
    assert wa_wac.statute_refs(s) == {("RCW 90.46.015", "authority")}


def test_wac_long_section() -> None:
    s = wa_wac.parse_section(fixture("wac-16-750-011.htm"), "WAC 16-750-011")
    assert s.title == "State noxious weed list—Class B noxious weeds."
    assert len(s.body) > 13000
    assert (
        "(2) | Brazilian elodea, Egeria densa | (a) | region 1, except Grays Harbor County"
        in s.body
    )
    assert ("RCW 17.10", "authority") in wa_wac.statute_refs(s)


def test_wac_chapter_lists_its_repealed_sections() -> None:
    ch = wa_wac.parse_chapter(fixture("wac-16-104.htm"), "WAC 16-104")
    assert ch.heading == "SHELL EGGS—STANDARDS, GRADES AND WEIGHT CLASSES"
    assert len(ch.sections) == 18 and ch.sections[0] == "WAC 16-104-130"
    assert len(ch.dispositions) == 14
    first = ch.dispositions[0]
    assert (first.cite, first.caption) == ("WAC 16-104-001", "Promulgation.")
    assert "Repealed by WSR 87-16-075 (Order 1945), filed 8/4/87." in first.words
    after = wa_wac.parse_chapter(fixture("wac-16-104-after.htm"), "WAC 16-104")
    assert "WAC 16-104-140" not in after.sections
    assert after.dispositions[-1].cite == "WAC 16-104-140"


def test_wac_section_text_and_history() -> None:
    s = wa_wac.parse_section(fixture("wac-16-104-150.htm"), "WAC 16-104-150")
    assert s.title == "Terms descriptive of the air cell."
    assert s.body.startswith("(1) Depth of the air cell")
    assert wa_wac.statute_refs(s) == {("RCW 69.25", "authority")}
    after = wa_wac.parse_section(fixture("wac-16-104-150-after.htm"), "WAC 16-104-150")
    assert store.text_hash(s) != store.text_hash(after)


# --- findings from review (K-938) ----------------------------------------------------------------


def _filing(
    body: str, kind: str = "PERMANENT RULES", agency: str = "DEPARTMENT OF TESTING"
) -> bytes:
    """A hand-made filing in the register's markup."""
    return (
        "<html><body><!-- field: WSRNumber --><div>WSR 26-99-001</div><!-- field: -->"
        f"<!-- field: WSRRegType --><div>{kind}</div><!-- field: -->"
        f"<!-- field: WSRAgencyName --><div>{agency}</div><!-- field: -->{body}</body></html>"
    ).encode()


def test_a_signature_block_after_the_last_label_is_not_kept() -> None:
    """Finding 8: only labelled parts are kept."""
    f = wa_wsr.parse_filing(
        _filing(
            "<div>[Filed December 1, 2026, 9:00 a.m., effective January 1, 2027]</div>"
            "<div>Purpose: The rule sets the fees for testing permits.</div>"
            "<div>Questions go to Pat Example at the department.</div>"
            "<div>December 1, 2026</div><div>Pat Example</div><div>Director</div>"
        ),
        "26-99-001",
    )
    kept = json.dumps(f.canonical())
    assert "Pat Example" not in kept
    assert f.summary == "The rule sets the fees for testing permits."
    notice = wa_wsr.parse_filing(
        _filing(
            "<div>[Filed December 1, 2026, 9:00 a.m.]</div>"
            "<div>Robin Sample will chair the meetings listed below.</div>"
            "<div>January 5, 2027, at 9:00 a.m.</div>",
            kind="NOTICE OF PUBLIC MEETINGS",
        ),
        "26-99-001",
    )
    assert "Robin Sample" not in json.dumps(notice.canonical())
    assert (notice.title, notice.summary) == ("Notice of public meetings", None)


@pytest.mark.parametrize("name", FILINGS + ["wsr-26-17-073.htm", "wsr-26-20-092.htm"])
def test_titles_and_summaries_come_from_labels(name: str) -> None:
    """Finding 8, on every recorded filing: a filing with no title label is titled by its kind
    (and the filing it withdraws), never by an unlabelled paragraph."""
    f = filing(name)
    if f.kind in ("notice", "other"):
        assert f.title == f.source_kind.capitalize() and f.summary is None
    if f.kind == "withdrawal":
        assert f.title == f"Withdrawal of WSR {f.prior_numbers[0]}"


def test_a_label_at_the_end_of_its_line_ends_the_part_before_it() -> None:
    """Finding 10: 'Name of Agency Personnel Responsible for Drafting:' with nothing after it
    is a label, so the contact line under it does not join the purpose."""
    f = wa_wsr.parse_filing(
        _filing(
            "<div>[Filed December 1, 2026, 9:00 a.m.]</div>"
            "<div>Purpose: The rule sets fees.</div>"
            "<div>It also sets deadlines.</div>"
            "<div>Name of Agency Personnel Responsible for Drafting:</div>"
            "<div>Jordan Sample, 1111 Main Street, (360)555-1234</div>"
            "<div>Hearing Location(s): On January 5, 2027, at 10:00 a.m., via Zoom, passcode 12345;"
            " or call in.</div>"
            "<div>Statutory Authority for Adoption: RCW 43.70.040.</div>",
            kind="PROPOSED RULES",
        ),
        "26-99-001",
    )
    assert f.summary == "The rule sets fees. It also sets deadlines."
    assert "Jordan" not in json.dumps(f.canonical())
    assert [h.place for h in f.hearings] == ["via Zoom"]
    assert text.scrub("Call (360)555-1234 or (360) 555-1234.") == "Call or ."


def test_contents_rows_with_attributes_and_filed_lines_in_other_forms() -> None:
    """Finding 11."""
    toc = wa_wsr.parse_toc(
        b'<table><tr class="odd"><td></td><td>Testing, Department of</td>'
        b"<td><a href=x>26-99-001</a></td><td>26-99-001</td><td>PERM</td></tr></table>"
    )
    assert toc["26-99-001"].agencies == ("Testing, Department of",)
    f = wa_wsr.parse_filing(
        _filing(
            "<div>[Order 26-04 - Filed November 30, 2026, 4:36 p.m.,"
            " Effective December 31, 2026]</div>"
        ),
        "26-99-001",
    )
    assert (f.filed_on, f.effective_on) == (date(2026, 11, 30), date(2026, 12, 31))


def test_table_rows_keep_empty_cell_positions() -> None:
    """Finding 10: a value moving between regulatory columns changes the text and hash."""
    a = text.lines(b"<table><tr><td>Limit</td><td>10</td><td></td></tr></table>")
    b = text.lines(b"<table><tr><td>Limit</td><td></td><td>10</td></tr></table>")
    assert a == ["Limit | 10 |"]
    assert b == ["Limit |  | 10"]
    assert a != b


def test_a_section_with_two_text_fields_keeps_both_in_order() -> None:
    """Finding 5: repeated fields under one Citations field are appended, not overwritten."""
    payload = (
        b"<html><body><!-- field: Citations -->WAC 16-99-001<!-- field: -->"
        b"<div><!-- field: CaptionsTitles -->Testing.<!-- field: --></div>"
        b"<div><!-- field: Text -->First paragraph.<!-- field: --></div>"
        b"<div><!-- field: Text -->Second paragraph.<!-- field: --></div>"
        b"<div><!-- field: History -->History.<!-- field: --></div></body></html>"
    )
    s = wa_wac.parse_section(payload, "WAC 16-99-001")
    assert (s.title, s.body, s.history) == (
        "Testing.",
        "First paragraph.\nSecond paragraph.",
        "History",
    )


def test_scrub_removes_contiguous_phones_and_contact_names_keeps_agencies() -> None:
    """Finding 6: a ten-digit run is a phone number; its contact name goes with it."""
    out = text.scrub("For questions call Jane Smith at 3605551234.")
    assert "3605551234" not in out and "Jane Smith" not in out
    assert text.scrub("Call 3605551234 about WAC 182-507-0125.") == ("Call about WAC 182-507-0125.")
    agency = text.scrub("Call Department of Agriculture at 3605551234.")
    assert "Department of Agriculture" in agency and "3605551234" not in agency
    summary = wa_wsr.parse_filing(
        _filing(
            "<div>[Filed December 1, 2026, 9:00 a.m.]</div>"
            "<div>Purpose: For questions call Jane Smith at 3605551234.</div>"
        ),
        "26-99-001",
    ).summary
    assert summary is not None and "Jane Smith" not in summary and "3605551234" not in summary


def test_bill_mentions_keep_a_distinct_biennium() -> None:
    """Finding 9: bill identity includes the biennium (rule 6)."""
    found = wa_wsr.bill_mentions(
        "HB 1000 (chapter 18, Laws of 2025). HB 1000 passed in the 2023 legislative session."
    )
    assert [(b.bill, b.law_chapter, b.law_year, b.year) for b in found] == [
        ("HB 1000", 18, 2025, 2025),
        ("HB 1000", None, None, 2023),
    ]
    same = wa_wsr.bill_mentions(
        "HB 1000 (chapter 18, Laws of 2025). HB 1000 passed in the 2026 legislative session."
    )
    assert len(same) == 1


def test_issue_publication_date_is_the_first_and_third_wednesday() -> None:
    """Finding 7: the issue number fixes the official publication date."""
    assert wa_wsr.issue_published_on("26-01") == date(2026, 1, 7)
    assert wa_wsr.issue_published_on("26-24") == date(2026, 12, 16)


YEARS = {
    "wsr-21-12-001.htm": ("emergency", date(2021, 5, 19), []),
    "wsr-22-12-040.htm": ("proposed", date(2022, 5, 25), ["22-08-069"]),
    "wsr-23-12-040.htm": ("proposed", date(2023, 5, 30), ["23-08-073"]),
    "wsr-24-12-040.htm": ("notice", date(2024, 5, 30), []),
    "wsr-25-12-040.htm": ("final", date(2025, 5, 28), ["25-06-025"]),
}


@pytest.mark.parametrize("name", sorted(YEARS))
def test_earlier_years_share_the_layout(name: str) -> None:
    """One recorded filing from each of 2021 to 2025 reads like the 2026 ones."""
    f = filing(name)
    assert (f.kind, f.filed_on, f.prior_numbers) == YEARS[name]
    assert f.agency and f.title


def test_a_wac_chapter_file_must_be_the_expected_chapter_with_content() -> None:
    """Finding 1: an error page, wrong chapter, or empty heading-only file is not a chapter."""
    with pytest.raises(wa_wac.WacParseError):
        wa_wac.parse_chapter(b"<html><body>Unavailable</body></html>", "WAC 16-104")
    wrong = fixture("wac-16-104.htm").replace(b"Chapter 16-104 WAC", b"Chapter 16-105 WAC")
    with pytest.raises(wa_wac.WacParseError):
        wa_wac.parse_chapter(wrong, "WAC 16-104")
    empty = (
        b"<html><body><!-- field: Citations -->Chapter 16-104 WAC<!-- field: -->"
        b"<div><!-- field: CaptionsTitles -->SHELL EGGS<!-- field: --></div></body></html>"
    )
    with pytest.raises(wa_wac.WacParseError):
        wa_wac.parse_chapter(empty, "WAC 16-104")
    with pytest.raises(wa_wac.WacParseError):
        wa_wac.parse_title_heading(b"<html><body>Unavailable</body></html>", "WAC 16")
    wrong_title = fixture("wac-16.htm").replace(b"Title 16 WAC", b"Title 17 WAC", 1)
    with pytest.raises(wa_wac.WacParseError):
        wa_wac.parse_title_heading(wrong_title, "WAC 16")


def test_a_purpose_named_title_prefers_a_whole_clause() -> None:
    """A purpose that introduces a list after a dangling connector names its whole clause."""
    f = filing("wsr-26-24-033.htm")
    assert f.title == "Chapter 16-104 WAC, Shell eggs—Standards, grades and weight classes"
    for name in FILINGS:
        title = filing(name).title
        assert title is not None
        assert title.rstrip()[-1] not in ",;:-–—", name
        assert wa_wsr._dangling(title) is False, (name, title)
    long = wa_wsr.parse_filing(
        _filing(
            f"<div>[Filed December 1, 2026, 9:00 a.m.]</div><div>Purpose: {'word ' * 100}</div>",
            kind="PERMANENT RULES",
        ),
        "26-99-001",
    )
    assert long.title is not None and len(long.title) <= wa_wsr.TITLE_MAX
    assert long.title.endswith("…")
