"""The state rule parsers (K-973, decision 0870) against files recorded from each real source on
2026-12-23 (fixtures/k973_state_rules). No test calls a source (rule 14)."""

from __future__ import annotations

from datetime import date, time
from pathlib import Path

import pytest
from kestrel_ingest.rules import docx, state, state_ia, state_il, state_la, state_va
from kestrel_ingest.rules.text import scrub_body
from kestrel_ingest.statutes.wa_rcw import parse_listing

FIXTURES = Path(__file__).parent / "fixtures" / "k973_state_rules"


def fixture(name: str) -> bytes:
    return (FIXTURES / name).read_bytes()


# --- Virginia ----------------------------------------------------------------------------------


def test_virginia_section_and_cites() -> None:
    title, body, history, authority = state_va.parse_section(
        fixture("va-section-10.json"), ("1", "7", "10"), "10"
    )
    assert title == "Definitions"
    assert body.startswith("The following words and terms")
    assert "<" not in body
    assert state_va.code_cites(authority) == ["Va. Code § 2.2-4104"]
    assert history.startswith("Derived from Virginia Register")
    assert state_va.code_cites(
        "§§ 4.1-103 and 4.1-111 of the Code of Virginia; § 402 of the federal Clean Water Act."
    ) == ["Va. Code § 4.1-103", "Va. Code § 4.1-111"]


def test_virginia_register_notices() -> None:
    feed = state_va.parse_feed(fixture("va-register-rss.xml"))
    assert (feed[0].number, feed[0].published_on) == ("43:09", date(2026, 12, 14))
    ids = state_va.parse_contents(fixture("va-register-toc-43-08.html"), "43:08")
    assert {"12602", "12603", "12611", "12615"} <= set(ids)
    issue = state.Issue("43:08", date(2026, 11, 30), "u")

    noira = state_va.parse_notice(fixture("va-filing-12602.html"), "12602", issue)
    assert (noira.kind, noira.number) == ("preproposal", "43:08-12602")
    assert noira.agency == "State Water Control Board"
    assert noira.filed_on == date(2026, 10, 30)
    assert noira.comments_close_on == date(2027, 1, 4)
    assert noira.effective_on is None
    assert noira.sections == (("9VAC25-800", "mentions", None),)
    assert noira.chain == ("R27-8840",)

    final = state_va.parse_notice(fixture("va-filing-12603.html"), "12603", issue)
    assert (final.kind, final.effective_on) == ("final", date(2026, 12, 1))
    assert ("3VAC5-10-30", "amends", None) in final.sections
    assert final.statutes == (
        ("Va. Code § 4.1-103", "authority"),
        ("Va. Code § 4.1-111", "authority"),
    )

    proposed = state_va.parse_notice(fixture("va-filing-12611.html"), "12611", issue)
    assert proposed.kind == "proposed"
    assert ("18VAC150-20-171", "repeals", None) in proposed.sections
    (hearing,) = proposed.hearings
    assert (hearing.held_on, hearing.starts_at) == (date(2026, 12, 16), time(11, 0))
    for filing in (noira, final, proposed):
        assert "@" not in (filing.summary or "") and "Agency Contact" not in str(filing)


# --- Iowa --------------------------------------------------------------------------------------


def test_iowa_code() -> None:
    published, agencies = state_ia.parse_agencies(fixture("ia-agencies.html"))
    assert published == date(2026, 12, 23)
    assert ("11", "Administrative Services Department") in agencies
    chapters = dict(
        state_ia.parse_chapters(fixture("ia-chapters-11.html"), "11", date(2026, 12, 23))
    )
    assert chapters["4"].endswith("/docs/iac/chapter/12-23-2026.11.4.rtf")
    heading, rules = state_ia.parse_chapter(fixture("ia-chapter-11-4.docx"), "11", "4")
    assert heading == "PUBLIC RECORDS AND FAIR INFORMATION PRACTICES"
    by = {r.number: r for r in rules}
    assert by["11-4.1"].title == "Definitions"
    assert by["11-4.1"].authority == ("Iowa Code ch. 8A", "Iowa Code ch. 22")
    assert by["11-4.2"].repealed.startswith("Rescinded by 2026 Iowa Acts")
    assert by["11-4.14"].history.startswith("[ARC 1568C")
    with pytest.raises(state_ia.IaParseError):
        state_ia.parse_chapter(fixture("ia-chapter-11-4.docx"), "11", "5")


def test_iowa_bulletin() -> None:
    issues = state_ia.parse_bulletins(fixture("ia-bulletins.html"))
    assert issues[1].published_on == date(2026, 12, 9)
    rows = {
        r.number: r
        for r in state_ia.parse_documents(fixture("ia-rulemaking-12-09.html"), date(2026, 12, 9))
    }
    issue = state.Issue("2026-12-09", date(2026, 12, 9), "u")
    adopted = state_ia.parse_document(fixture("ia-arc-0826D.docx"), rows["ARC 0826D"], issue)
    assert adopted.kind == "final"
    assert adopted.filed_on == date(2026, 11, 18)
    assert adopted.effective_on == date(2027, 1, 13)
    assert ("IAC 129-8", "repeals", None) in adopted.sections
    assert ("Iowa Code § 8.5", "authority") in adopted.statutes
    assert ("Iowa Code ch. 8", "implements") in adopted.statutes
    assert adopted.chain == ("ARC 0642D", "ARC 0826D")

    notice = state_ia.parse_document(fixture("ia-arc-0827D.docx"), rows["ARC 0827D"], issue)
    assert (notice.kind, notice.filed_on) == ("proposed", None)
    assert notice.comments_close_on == date(2026, 12, 29)
    assert ("IAC 281-20.4", "amends", None) in notice.sections
    (hearing,) = notice.hearings
    assert (hearing.held_on, hearing.starts_at) == (date(2026, 12, 29), time(8, 0))
    assert hearing.place == "Room B50 Grimes State Office Building Des Moines, Iowa"
    assert "mayes" not in str(notice).lower() and "515" not in str(notice)
    assert [state_ia.kind_of(t) for t in ("Amended Notice of Intended Action", "Unknown")] == [
        "supplemental",
        "other",
    ]


# --- Illinois ----------------------------------------------------------------------------------


def test_illinois_listings_and_sections() -> None:
    assert state_il.parse_titles(fixture("il-titles.html"))[1] == "GENERAL PROVISIONS"
    listing = parse_listing(fixture("il-title-001.html"), state_il.ROOT + "001/")
    assert len(listing) == 307 and listing[0].stamp == "4/14/2023 10:00 PM 2360"

    page = state_il.parse_page(fixture("il-001001000A01100R.html"))
    assert (page.title, page.part, page.number) == (1, "100", "100.110")
    assert page.heading == "Definitions"
    assert '"Act": The Illinois Administrative Procedure Act [5 ILCS 100].' in page.body
    assert page.history.startswith("(Source: Amended at 22 Ill. Reg. 11532")
    assert "5 ILCS 100" in state_il.statute_cites(page.body)

    appendix = state_il.parse_page(fixture("il-00100100ZZ9996aaR.html"))
    assert (appendix.number, appendix.heading) == (
        "100.APPENDIX A ILLUSTRATION A",
        "Notice of Proposed Rules",
    )
    sibling = state_il.parse_page(fixture("il-00100100ZZ9996abR.html"))
    assert sibling.number == "100.APPENDIX A ILLUSTRATION B"
    renumbered = state_il.parse_page(fixture("il-001002300000010R.html"))
    assert renumbered.heading == "Basic Policy (Renumbered)"
    assert renumbered.body == ""
    with pytest.raises(state_il.IlParseError):
        state_il.parse_page(fixture("il-001001000A01100R.html")[:2000])


# --- Louisiana ---------------------------------------------------------------------------------


def test_louisiana_code_leaves_out_notes_and_contents() -> None:
    files = state_la.links(fixture("la-code.html"), state_la.CODE.home, state_la._CODE_FILE)
    assert files["01v01-03.docx"] == "https://www.doa.la.gov/media/5drkgqoj/01v01-03.docx"
    title = state_la.parse_code(fixture("la-title-01.docx"), 1)
    assert title.name == "ADMINISTRATIVE LAW"
    assert title.parts == {
        "I": "Office of the State Register",
        "III": "Division of Administrative Law",
    }
    sections = [s for c in title.chapters for s in c.sections]
    assert len(sections) == 56 and sections[0].number == "101"
    text = " ".join(line for s in sections for line in s.body)
    # LAC 1:I.§315: the notes may not be reproduced, so they are not read.
    assert "AUTHORITY NOTE" not in text and "HISTORICAL NOTE" not in text
    with pytest.raises(state_la.LaParseError):
        state_la.parse_code(fixture("la-title-01.docx"), 2)


def test_louisiana_register() -> None:
    issues = dict(state_la.parse_register_links(fixture("la-register.html")))
    assert issues["2608"].endswith("/2608.docx")
    filings = {
        f.number: f for f in state_la.parse_issue(fixture("la-register-2608.docx"), "2608", "u")
    }
    assert len(filings) == 53
    assert all(f.summary is None and f.published_on == date(2026, 8, 20) for f in filings.values())
    proposed = filings["2608#052"]
    assert (proposed.kind, proposed.comments_close_on) == ("proposed", date(2026, 9, 10))
    assert proposed.parent_agency == "Department of Agriculture and Forestry"
    assert proposed.sections == (
        ("LAC 7:XIII.763", "amends", "Sugarcane (Tissue Culture) Certification Standards"),
    )
    assert proposed.hearings[0].held_on == date(2026, 10, 5)
    assert proposed.filed_on is None
    emergency = filings["2608#017"]
    assert (emergency.kind, emergency.effective_on) == ("emergency", date(2026, 8, 1))
    assert filings["2608#042"].kind == "notice"
    assert state_la.roman("LXXXV") == 85


# --- shared ------------------------------------------------------------------------------------


def test_body_scrub_keeps_rule_numbers() -> None:
    text = "Dial 711 or write account 1234567890.\nCall Jane Smith at (515) 281-8661 or a@b.gov."
    assert scrub_body(text) == "Dial 711 or write account 1234567890.\nCall at or ."


def test_a_file_that_is_not_word_is_refused() -> None:
    with pytest.raises(docx.DocxError):
        docx.paragraphs(b"<html>not a file</html>")
    with pytest.raises(docx.DocxError):
        docx.paragraphs(fixture("la-title-01.docx")[:4000])


def test_no_year_or_edition_is_written_into_an_adapter() -> None:
    import re

    rules = Path(state.__file__).parent
    for name in ("state", "states", "state_va", "state_ia", "state_il", "state_la", "docx"):
        source = (rules / f"{name}.py").read_text()
        # Docstrings, comments, and the Word format's namespace URLs name no source's edition.
        code = re.sub(r'(?s)""".*?"""|https?://schemas[^"]*|#[^\n]*', "", source)
        # 2000 and 1900 turn a two-digit year into a year.
        found = set(re.findall(r"\b(?:19|20)\d\d\b", code)) - {"2000", "1900"}
        assert not found, f"{name}: {found}"
