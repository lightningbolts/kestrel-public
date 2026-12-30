"""K-666: the code cite forms SC, MD, MN, CO, SD, and FL bills actually write.

Each snippet is a trimmed literal from the 2026-12-08 production audit of bill sections where the
adapter found no cite. The expected set is the canonical cite the module's own `cite_for` builds.
No test calls a live source (rule 14).
"""

from __future__ import annotations

import pytest
from kestrel_ingest.statutes.states import registry

# (state, a real bill-text snippet, the canonical cites it names)
SNIPPETS: list[tuple[str, str, set[str]]] = [
    # --- South Carolina: the section number comes before "of the S.C. Code", and a new section
    # header names a three-part number alone. -----------------------------------------------------
    (
        "sc",
        "SECTION 1. Section 12-37-220(B) of the S.C. Code is amended by adding an item to read:",
        {"S.C. Code Ann. § 12-37-220"},
    ),
    (
        "sc",
        "SECTION 1.Section 59-1-425(A) of the S.C. Code is amended to read:",
        {"S.C. Code Ann. § 59-1-425"},
    ),
    (
        "sc",
        "SECTION 1.Chapter 31, Title 23 of the S.C. Code is amended by adding: Article 9 Firearm"
        " Liability Insurance Section 23-31-9010.(A)",
        {"S.C. Code Ann. § 23-31-9010"},
    ),
    (
        "sc",
        "SECTION 1.Section 44-7-170(B) of the S.C. Code is amended by adding:",
        {"S.C. Code Ann. § 44-7-170"},
    ),
    (
        "sc",
        "SECTION 1. Section 38-77-170 of the S.C. Code is amended to read: Section 38-77-170."
        " (A) If the owner or operator of any motor vehicle",
        {"S.C. Code Ann. § 38-77-170"},
    ),
    (
        "sc",
        "SECTION 1. Section 33-36-1330(B) of the S.C. Code is amended to read: (B) For a"
        " corporation converted to a public service district pursuant to Section 33-36-1315",
        {"S.C. Code Ann. § 33-36-1330", "S.C. Code Ann. § 33-36-1315"},
    ),
    # --- Maryland: the article's name and an en dash, before or after the section number. -------
    (
        "md",
        "Article \u2013 Transportation 21\u20131202. (a) Every person operating a bicycle or a"
        " motor scooter in a public bicycle area",
        {"Md. Code Ann., Transp. § 21-1202"},
    ),
    (
        "md",
        "That Section(s) 5\u2013709 of Article \u2013 Economic Development of the Annotated Code"
        " of Maryland be renumbered to be Section(s) 5\u2013710.",
        {"Md. Code Ann., Econ. Dev. § 5-709"},
    ),
    (
        "md",
        "Article \u2013 Local Government 20\u2013128. (A) (1) IN THIS SECTION THE FOLLOWING"
        " WORDS HAVE THE MEANINGS INDICATED.",
        {"Md. Code Ann., Local Gov't § 20-128"},
    ),
    (
        "md",
        "That Section(s) 1\u2013414 through 1\u2013418 of Article \u2013 Land Use of the Annotated"
        " Code of Maryland be renumbered to be Section(s) 1\u2013417 through 1\u2013421.",
        {"Md. Code Ann., Land Use § 1-414", "Md. Code Ann., Land Use § 1-418"},
    ),
    (
        "md",
        "That Section(s) 10\u2013806 and 10\u2013807 of Article \u2013 Courts and Judicial"
        " Proceedings of the Annotated Code of Maryland be renumbered",
        {"Md. Code Ann., Cts. & Jud. Proc. § 10-806", "Md. Code Ann., Cts. & Jud. Proc. § 10-807"},
    ),
    (
        "md",
        "as required under \u00a7 9\u20131E\u201317 of the State Government Article to at least"
        " three independent evaluators.",
        {"Md. Code Ann., State Gov't § 9-1E-17"},
    ),
    (
        "md",
        "That Section(s) 20\u2013601(b) through (k) of Article \u2013 State Government of the"
        " Annotated Code of Maryland be renumbered",
        {"Md. Code Ann., State Gov't § 20-601"},
    ),
    # --- Minnesota: a year before "section", a bare section, a list, and a bracketed new header. -
    (
        "mn",
        "as defined in section 260.755, subdivision 8.",
        {"Minn. Stat. § 260.755"},
    ),
    (
        "mn",
        "Minnesota Statutes 2022, section 240.01, is amended by adding a subdivision to read:",
        {"Minn. Stat. § 240.01"},
    ),
    (
        "mn",
        "Sec. 3. [260.63] DEFINITIONS.",
        {"Minn. Stat. § 260.63"},
    ),
    (
        "mn",
        "The definitions in this section apply to sections 260.61 to 260.693.",
        {"Minn. Stat. § 260.61", "Minn. Stat. § 260.693"},
    ),
    (
        "mn",
        "Minnesota Statutes 2024, section 325E.91, is amended to read:",
        {"Minn. Stat. § 325E.91"},
    ),
    (
        "mn",
        "Consistent with section 260C.513, if an agency",
        {"Minn. Stat. § 260C.513"},
    ),
    # --- Colorado: the number directly after the code name, or after "add"/"repeal". -------------
    (
        "co",
        "SECTION 1. In Colorado Revised Statutes, 17-22.5-405, amend (4)(a); and add (3.7)(c)",
        {"C.R.S. § 17-22.5-405"},
    ),
    (
        "co",
        "SECTION 1. In Colorado Revised Statutes, add 10-16-122.8 as follows:",
        {"C.R.S. § 10-16-122.8"},
    ),
    (
        "co",
        "created in section 10-1-103 (3)(a)(I), C.R.S., and is based on an assumption",
        {"C.R.S. § 10-1-103"},
    ),
    (
        "co",
        "SECTION 1. In Colorado Revised Statutes, 10-16-102, add (56.5) as follows:",
        {"C.R.S. § 10-16-102"},
    ),
    (
        "co",
        "SECTION 4. In Colorado Revised Statutes, repeal 39-3.5-103.5 as follows:",
        {"C.R.S. § 39-3.5-103.5"},
    ),
    # --- South Dakota: a bare chapter, a bare section sign, and a section-sign list. ------------
    (
        "sd",
        "Section 1. That a NEW SECTION be added to chapter 34-35:",
        {"S.D. Codified Laws ch. 34-35"},
    ),
    (
        "sd",
        "Notwithstanding \u00a7\u00a7 3-9-2 to 3-9-2.2, inclusive, the Department of Public"
        " Safety shall establish a maximum daily meal allowance authorized by \u00a7\u00a7"
        " 34-35-20, 41-20A-8, 41-20A-10, and 41-20A-12",
        {
            "S.D. Codified Laws § 3-9-2",
            "S.D. Codified Laws § 3-9-2.2",
            "S.D. Codified Laws § 34-35-20",
            "S.D. Codified Laws § 41-20A-8",
            "S.D. Codified Laws § 41-20A-10",
            "S.D. Codified Laws § 41-20A-12",
        },
    ),
    (
        "sd",
        "Section 1. That \u00a7 13-10-12 be AMENDED: 13-10-12. Each person over eighteen years"
        " of age hired by an accredited school district",
        {"S.D. Codified Laws § 13-10-12"},
    ),
    (
        "sd",
        "Section 2. That \u00a7 13-10-12.1 be AMENDED:",
        {"S.D. Codified Laws § 13-10-12.1"},
    ),
    (
        "sd",
        "Section 3. That \u00a7 13-10-13 be AMENDED:",
        {"S.D. Codified Laws § 13-10-13"},
    ),
    # --- Florida: "s. N, F.S." and "ch. N, F.S." in a bill's title. ------------------------------
    (
        "fl",
        "An act relating to parental rights; amending s. 381.0051, F.S.; revising requirements;"
        " amending s. 384.30, F.S.; requiring consent",
        {"Fla. Stat. § 381.0051", "Fla. Stat. § 384.30"},
    ),
    (
        "fl",
        "relating to tax credits; creating part VII of ch. 420, F.S.; creating s. 420.951, F.S.;"
        " creating s. 420.952, F.S., authorizing certain taxpayers",
        {"Fla. Stat. ch. 420", "Fla. Stat. § 420.951", "Fla. Stat. § 420.952"},
    ),
    (
        "fl",
        "amending s. 20.32, F.S.; requiring the Florida Commission on Offender Review to develop"
        " and maintain a database",
        {"Fla. Stat. § 20.32"},
    ),
    (
        "fl",
        "amending s. 784.046, F.S.; defining the terms \u201cserious violence by a known"
        " person\u201d",
        {"Fla. Stat. § 784.046"},
    ),
    (
        "fl",
        "creating s. 395.1058, F.S.; defining terms; requiring acute care hospitals",
        {"Fla. Stat. § 395.1058"},
    ),
    (
        "fl",
        "amending s. 200.65, F.S.; prohibiting any increase in the millage rate",
        {"Fla. Stat. § 200.65"},
    ),
]

STATES = ("sc", "md", "mn", "co", "sd", "fl")

# Another state's cite must never come back from a different state's reader.
FOREIGN = {
    "sc": "Fla. Stat. § 440.09; RCW 49.46.005",
    "md": "Fla. Stat. § 440.09; RCW 49.46.005",
    "mn": "Fla. Stat. § 440.09; RCW 49.46.005",
    "co": "Fla. Stat. § 440.09; RCW 49.46.005",
    "sd": "Fla. Stat. § 440.09; RCW 49.46.005",
    "fl": "RCW 49.46.005; Va. Code § 40.1-1",
}


@pytest.mark.parametrize(("abbr", "text", "expected"), SNIPPETS)
def test_bill_text_cite_forms_are_canonical(abbr: str, text: str, expected: set[str]) -> None:
    assert registry()[abbr].cites_in_text(text) == expected


@pytest.mark.parametrize("abbr", STATES)
def test_a_bill_internal_section_number_is_not_a_code_cite(abbr: str) -> None:
    assert registry()[abbr].cites_in_text("Section 2. This act takes effect July 1.") == set()


@pytest.mark.parametrize("abbr", STATES)
def test_another_states_cite_is_not_a_cite(abbr: str) -> None:
    assert registry()[abbr].cites_in_text(FOREIGN[abbr]) == set()


def test_every_state_has_at_least_four_real_snippets() -> None:
    counts = {abbr: 0 for abbr in STATES}
    for abbr, _text, _expected in SNIPPETS:
        counts[abbr] += 1
    assert all(count >= 4 for count in counts.values())
