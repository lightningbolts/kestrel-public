"""K-667: the code cites that Alabama, Missouri, Idaho, Utah, North Dakota, New Mexico, and
Maine bills actually write.

Each snippet is a trimmed copy of a real bill section where the adapter found no cite in the
2026-12-08 production audit. The expected value is the adapter's own canonical form.
"""

from __future__ import annotations

import pytest
from kestrel_ingest.statutes.states import registry

CASES = [
    # --- Alabama -------------------------------------------------------------------------------
    pytest.param(
        "al",
        "Section 1. Sections 15-22-26.2, 15-22-29, and 15-22-52, Code of Alabama 1975, are"
        " amended to read as follows:",
        {
            "Ala. Code § 15-22-26.2",
            "Ala. Code § 15-22-29",
            "Ala. Code § 15-22-52",
        },
        id="al-sections-before-code-name",
    ),
    pytest.param(
        "al",
        "to amend Section 36-27-8.2, as last amended by Act 2023-334, 2023 Regular Session, and"
        " Act 2023-564, 2023 2nd Special Session, Code of Alabama 1975",
        {"Ala. Code § 36-27-8.2"},
        id="al-session-law-note-inside-cite",
    ),
    pytest.param(
        "al",
        "to amend Sections 34-17-1, 34-17-20, 34-17-21, 34-17-22, 34-17-23, 34-17-25, and"
        " 34-17-26, Code of Alabama 1975",
        {
            "Ala. Code § 34-17-1",
            "Ala. Code § 34-17-20",
            "Ala. Code § 34-17-21",
            "Ala. Code § 34-17-22",
            "Ala. Code § 34-17-23",
            "Ala. Code § 34-17-25",
            "Ala. Code § 34-17-26",
        },
        id="al-long-list",
    ),
    pytest.param(
        "al",
        "as defined in Section 13A-1-2, was used or attempted to be used in the commission of"
        " the felony.",
        {"Ala. Code § 13A-1-2"},
        id="al-bare-section",
    ),
    pytest.param(
        "al",
        "to repeal Sections 34-4-53, 34-17-25, 34-24-253, 34-36-5, and 34-40-7, Code of"
        " Alabama 1975",
        {
            "Ala. Code § 34-4-53",
            "Ala. Code § 34-17-25",
            "Ala. Code § 34-24-253",
            "Ala. Code § 34-36-5",
            "Ala. Code § 34-40-7",
        },
        id="al-repeal-list",
    ),
    pytest.param(
        "al",
        "Sections 45-37-123.31 and 45-37-123.110 are added to the Code of Alabama 1975",
        {"Ala. Code § 45-37-123.31", "Ala. Code § 45-37-123.110"},
        id="al-decimal-sections",
    ),
    # --- Missouri ------------------------------------------------------------------------------
    pytest.param(
        "mo",
        "Section A. Sections 115.123, 115.125, 115.127, 115.233, 115.277, 115.284, 115.351,"
        " 115.427, 115.430, 115.453, 115.637, 115.776, and 115.904, RSMo, are repealed",
        {
            "Mo. Rev. Stat. § 115.123",
            "Mo. Rev. Stat. § 115.125",
            "Mo. Rev. Stat. § 115.127",
            "Mo. Rev. Stat. § 115.233",
            "Mo. Rev. Stat. § 115.277",
            "Mo. Rev. Stat. § 115.284",
            "Mo. Rev. Stat. § 115.351",
            "Mo. Rev. Stat. § 115.427",
            "Mo. Rev. Stat. § 115.430",
            "Mo. Rev. Stat. § 115.453",
            "Mo. Rev. Stat. § 115.637",
            "Mo. Rev. Stat. § 115.776",
            "Mo. Rev. Stat. § 115.904",
        },
        id="mo-repeal-list",
    ),
    pytest.param(
        "mo",
        "To repeal sections 324.009, 332.081, 337.600, and 345.050, RSMo, and to enact in lieu"
        " thereof",
        {
            "Mo. Rev. Stat. § 324.009",
            "Mo. Rev. Stat. § 332.081",
            "Mo. Rev. Stat. § 337.600",
            "Mo. Rev. Stat. § 345.050",
        },
        id="mo-sections-before-rsmo",
    ),
    pytest.param(
        "mo",
        "Chapter 115, RSMo, is amended by adding thereto one new section, to be known as section"
        " 115.1600, to read as follows:",
        {"Mo. Rev. Stat. § 115.1600"},
        id="mo-to-be-known-as-section",
    ),
    pytest.param(
        "mo",
        "Chapters 1, 130, and 573, RSMo, are amended by adding thereto three new sections, to be"
        " known as sections 1.2045, 130.165, and 573.120, to read as follows:",
        {
            "Mo. Rev. Stat. § 1.2045",
            "Mo. Rev. Stat. § 130.165",
            "Mo. Rev. Stat. § 573.120",
        },
        id="mo-to-be-known-as-list",
    ),
    pytest.param(
        "mo",
        "Section A. Sections 137.016, 137.115, 137.1055, and 138.390, RSMo, are repealed",
        {
            "Mo. Rev. Stat. § 137.016",
            "Mo. Rev. Stat. § 137.115",
            "Mo. Rev. Stat. § 137.1055",
            "Mo. Rev. Stat. § 138.390",
        },
        id="mo-short-list",
    ),
    # --- Idaho ---------------------------------------------------------------------------------
    pytest.param(
        "id",
        "SECTION 3. That Chapter 24, Title 41, Idaho Code, be, and the same is hereby amended",
        {"Idaho Code tit. 41, ch. 24"},
        id="id-chapter-of-code",
    ),
    pytest.param(
        "id",
        "37-1603. INGREDIENT LIST REQUIREMENTS FOR INSECT PROTEIN PRODUCTS.",
        {"Idaho Code § 37-1603"},
        id="id-section-header",
    ),
    pytest.param(
        "id",
        "Vehicular manslaughter (18-4006(3)(c), Idaho Code); disclosure to the public.",
        {"Idaho Code § 18-4006"},
        id="id-subsection-before-code",
    ),
    pytest.param(
        "id",
        "SECTION 5. That Chapter 43, Title 22, Idaho Code, be, and the same is hereby amended",
        {"Idaho Code tit. 22, ch. 43"},
        id="id-second-chapter",
    ),
    pytest.param(
        "id",
        "32-717F. ADDITIONAL PERIODS OF PHYSICAL CUSTODY OR VISITATION.",
        {"Idaho Code § 32-717F"},
        id="id-lettered-section",
    ),
    pytest.param(
        "id",
        "(9) The board shall exercise its powers and perform its duties and func-54-1606."
        " QUALIFICATIONS FOR EXAMINATION FOR LICENSE.",
        {"Idaho Code § 54-1606"},
        id="id-hyphenated-line-break",
    ),
    # --- Utah ----------------------------------------------------------------------------------
    pytest.param(
        "ut",
        "Section 1. Section 19-4-106 is amended to read:",
        {"Utah Code § 19-4-106"},
        id="ut-bare-amended",
    ),
    pytest.param(
        "ut",
        "Section 51-9-1001 is enacted to read:",
        {"Utah Code § 51-9-1001"},
        id="ut-bare-enacted",
    ),
    pytest.param(
        "ut",
        "Section 59-13-320.5 is amended to read:",
        {"Utah Code § 59-13-320.5"},
        id="ut-decimal-section",
    ),
    pytest.param(
        "ut",
        "Section 58-37-3.5, Drugs for behavioral health treatment, is repealed July 1, 2027.",
        {"Utah Code § 58-37-3.5"},
        id="ut-bare-in-body",
    ),
    pytest.param(
        "ut",
        "In accordance with Subsection 17D-3-103(2), a conservation district may make",
        {"Utah Code § 17D-3-103"},
        id="ut-subsection-cite",
    ),
    pytest.param(
        "ut",
        "Section 10-6-161 is enacted to read:",
        {"Utah Code § 10-6-161"},
        id="ut-bare-numeric-title",
    ),
    # --- North Dakota --------------------------------------------------------------------------
    pytest.param(
        "nd",
        "SECTION 1. AMENDMENT. Section 12.1-31-03 of the North Dakota Century Code is amended"
        " and reenacted as follows:",
        {"N.D. Cent. Code § 12.1-31-03"},
        id="nd-decimal-title",
    ),
    pytest.param(
        "nd",
        "SECTION 2. Chapter 51-38 of the North Dakota Century Code is created and enacted as"
        " follows:",
        {"N.D. Cent. Code ch. 51-38"},
        id="nd-chapter-of-code",
    ),
    pytest.param(
        "nd",
        "SECTION 3. Subdivision lll of subsection 3 of section 19-03.1-05 the North Dakota"
        " Century Code is created and enacted as follows:",
        {"N.D. Cent. Code § 19-03.1-05"},
        id="nd-section-without-of",
    ),
    pytest.param(
        "nd",
        "SECTION 1. Chapter 44-04.1 of the North Dakota Century Code is created and enacted as"
        " follows:",
        {"N.D. Cent. Code ch. 44-04.1"},
        id="nd-decimal-chapter",
    ),
    pytest.param(
        "nd",
        "SECTION 1. AMENDMENT. Subsection 1 of section 15.1-21-01 of the North Dakota Century"
        " Code is amended and reenacted as follows:",
        {"N.D. Cent. Code § 15.1-21-01"},
        id="nd-subsection-of-section",
    ),
    # --- New Mexico ----------------------------------------------------------------------------
    pytest.param(
        "nm",
        "SECTION 5. Section 32A-1-4 NMSA 1978 (being Laws 1993, Chapter 77, Section 13, as"
        " amended) is amended to read:",
        {"N.M. Stat. Ann. § 32A-1-4"},
        id="nm-lettered-chapter",
    ),
    pytest.param(
        "nm",
        "SECTION 6. Section 32A-3A-13 NMSA 1978 (being Laws 2019, Chapter 190, Section 3) is"
        " amended to read:",
        {"N.M. Stat. Ann. § 32A-3A-13"},
        id="nm-lettered-article",
    ),
    pytest.param(
        "nm",
        "pursuant to Subsection H of Section 32A-8-4 NMSA 1978, the staff of the council shall"
        " convene a board",
        {"N.M. Stat. Ann. § 32A-8-4"},
        id="nm-subsection-cite",
    ),
    pytest.param(
        "nm",
        "SECTION 26. REPEAL.--Sections 32A-8-5 and 32A-8-6 NMSA 1978 (being Laws 1993, Chapter"
        " 77, Sections 207 and 208, as amended) are repealed.",
        {"N.M. Stat. Ann. § 32A-8-5", "N.M. Stat. Ann. § 32A-8-6"},
        id="nm-section-list",
    ),
    pytest.param(
        "nm",
        "SECTION 152. Section 24A-8-3 NMSA 1978 (being Laws 2024, Chapter 41, Section 3) is"
        " amended to read:",
        {"N.M. Stat. Ann. § 24A-8-3"},
        id="nm-second-lettered-chapter",
    ),
    # --- Maine ---------------------------------------------------------------------------------
    pytest.param(
        "me",
        "Sec. 1. 17-A MRSA §1805, sub-§1, ¶D, as enacted by PL 2019, c. 113, Pt. A, §2, is"
        " amended to read:",
        {"Me. Rev. Stat. tit. 17-A, § 1805"},
        id="me-hyphenated-title",
    ),
    pytest.param(
        "me",
        "Sec. 2. 20-A MRSA §4801, sub-§1, ¶H is enacted to read:",
        {"Me. Rev. Stat. tit. 20-A, § 4801"},
        id="me-lettered-title",
    ),
    pytest.param(
        "me",
        "Sec. 3. 9-B MRSA §145, sub-§1, ¶I-1 is enacted to read:",
        {"Me. Rev. Stat. tit. 9-B, § 145"},
        id="me-second-lettered-title",
    ),
    pytest.param(
        "me",
        "Sec. 5. 37-B MRSA §403, sub-§1, as amended by PL 2001, c. 662, §42, is further"
        " amended to read:",
        {"Me. Rev. Stat. tit. 37-B, § 403"},
        id="me-military-title",
    ),
    pytest.param(
        "me",
        "the day of the general election, as defined in Title 21-A, section 1, subsection 19",
        {"Me. Rev. Stat. tit. 21-A, § 1"},
        id="me-title-section",
    ),
    pytest.param(
        "me",
        "Sec. 9. 37-B MRSA §460, as enacted by PL 2009, c. 406, §7, is amended to read:",
        {"Me. Rev. Stat. tit. 37-B, § 460"},
        id="me-section-only",
    ),
]


@pytest.mark.parametrize(("abbr", "snippet", "expected"), CASES)
def test_real_bill_snippets_resolve_to_canonical_cites(
    abbr: str, snippet: str, expected: set[str]
) -> None:
    assert registry()[abbr].cites_in_text(snippet) == expected


@pytest.mark.parametrize("abbr", ["al", "mo", "id", "ut", "nd", "nm", "me"])
def test_bill_internal_and_foreign_cites_are_not_code_cites(abbr: str) -> None:
    code = registry()[abbr]
    assert code.cites_in_text("Section 2. This act takes effect July 1.") == set()
    assert code.cites_in_text("Fla. Stat. § 440.09; ORS 659A.030") == set()
