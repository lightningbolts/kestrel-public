"""K-668: the code cites Pennsylvania, California, New York, Texas, and Wisconsin bills write.

Each snippet is a trimmed literal from a real bill section that the adapter missed in the
2026-12-08 production audit. The adapters find the cite through their own canonical form, so the
expected strings are what ``parse`` stores. No test calls a live source (rule 14).
"""

from __future__ import annotations

import pytest
from kestrel_ingest.statutes.states import registry

# (state, a real bill-text snippet, the canonical cites it names)
SNIPPETS = [
    # --- Pennsylvania -------------------------------------------------------------------------
    (
        "pa",
        "Section 2. Unless specifically provided in 75 Pa.C.S. Ch. 70, nothing in 75 Pa.C.S. "
        "Ch. 70 shall be construed to apply to captured data obtained before the effective date "
        "of this section.",
        {"75 Pa.C.S."},
    ),
    (
        "pa",
        "40 Pa.C.S. Chs. 61 (relating to hospital plan corporations) and 63 (relating to "
        "professional health services plan corporations).",
        {"40 Pa.C.S."},
    ),
    (
        "pa",
        "established under 35 Pa.C.S. Ch. 78 (relating to grants to volunteer fire companies and "
        "volunteer services).",
        {"35 Pa.C.S."},
    ),
    (
        "pa",
        "shall constitute an offense under 18 Pa.C.S. \u00a7 4117 (relating to insurance fraud) "
        "and shall subject a person or entity to criminal prosecution as a felony of the third "
        "degree",
        {"18 Pa.C.S. \u00a7 4117"},
    ),
    (
        "pa",
        'Section 1. The definition of "material defect" in section 7102 of Title 68 of the '
        "Pennsylvania Consolidated Statutes is amended and the section is amended by adding "
        "definitions to read:",
        {"68 Pa.C.S. \u00a7 7102"},
    ),
    (
        "pa",
        "Section 1. Title 40 of the Pennsylvania Consolidated Statutes is amended by adding a "
        "part to read: PART VI FIREFIGHTER CANCER SCREENING",
        {"40 Pa.C.S."},
    ),
    # --- California ---------------------------------------------------------------------------
    (
        "ca",
        "SEC. 4. Section 22757.12.3 is added to the Business and Professions Code, to read: "
        "22757.12.3.",
        {"Cal. Bus. & Prof. Code \u00a7 22757.12.3"},
    ),
    (
        "ca",
        "SEC. 2. Section 3073 is added to the Civil Code, to read: 3073.",
        {"Cal. Civ. Code \u00a7 3073"},
    ),
    (
        "ca",
        "SECTION 1. Section 34 is added to the Penal Code, to read: 34.",
        {"Cal. Pen. Code \u00a7 34"},
    ),
    (
        "ca",
        "SECTION 1. Section 1374.54 is added to the Health and Safety Code, to read: 1374.54.",
        {"Cal. Health & Safety Code \u00a7 1374.54"},
    ),
    (
        "ca",
        "SEC. 2. Section 48915.7 is added to the Education Code, to read: 48915.7.",
        {"Cal. Ed. Code \u00a7 48915.7"},
    ),
    (
        "ca",
        "SEC. 2. Section 53123.9 is added to the Government Code, to read: 53123.9.",
        {"Cal. Gov. Code \u00a7 53123.9"},
    ),
    # --- New York -----------------------------------------------------------------------------
    (
        "ny",
        "Section 1. The public service law is amended by adding a new section 66-x to read as "
        "follows: \u00a7 66-x. Performance-based utility regulations.",
        {"N.Y. Pub. Serv. Law \u00a7 66-X"},
    ),
    (
        "ny",
        "Section 1. The public housing law is amended by adding a new section 223-c to read as "
        "follows: \u00a7 223-c. Braille labeling requirement.",
        {"N.Y. Pub. Hous. Law \u00a7 223-C"},
    ),
    (
        "ny",
        "Section 1. The private housing finance law is amended by adding a new section 59-j to "
        "read as follows: \u00a7 59-j. Housing project revolving loan program.",
        {"N.Y. Priv. Hous. Fin. Law \u00a7 59-J"},
    ),
    (
        "ny",
        "Section 1. The public officers law is amended by adding a new section 44 to read as "
        "follows: \u00a7 44. Committee on gubernatorial inability.",
        {"N.Y. Pub. Off. Law \u00a7 44"},
    ),
    (
        "ny",
        "Section 1. The tax law is amended by adding a new section 1201-f to read as follows: "
        "\u00a7 1201-f. Commercial vacancy tax.",
        {"N.Y. Tax Law \u00a7 1201-F"},
    ),
    (
        "ny",
        "Section 1. Section 770 of the real property actions and proceedings law is amended by "
        "adding a new subdivision 3 to read as follows:",
        {"N.Y. Real Prop. Acti. & Proc. Law \u00a7 770"},
    ),
    (
        "ny",
        "Section 1. Section 1399-cc of the public health law is amended by adding a new "
        "subdivision 8 to read as follows:",
        {"N.Y. Pub. Health Law \u00a7 1399-cc"},
    ),
    # --- Texas --------------------------------------------------------------------------------
    (
        "tx",
        "SECTION 2. Title 6, Business & Commerce Code, is amended by adding Chapter 205 to read "
        "as follows: CHAPTER 205. REGULATION OF FIREARM RETAIL ESTABLISHMENTS",
        {"Tex. Bus. & Com. Code ch. 205"},
    ),
    (
        "tx",
        "SECTIONA1.AASection 201.605(b), Occupations Code, is amended to read as follows: "
        "(b)AAAn offense under this section is a felony of the third degree. "
        "SECTIONA2.AASection 201.605(c), Occupations Code, is repealed.",
        {"Tex. Occ. Code \u00a7 201.605"},
    ),
    (
        "tx",
        "SECTIONA1.AASection 365.012, Health and Safety Code, is amended by amending "
        "Subsections (d), (d-1), (f), (g), (h), and (s) and adding Subsection (d-2) to read as "
        "follows:",
        {"Tex. Health & Safety Code \u00a7 365.012"},
    ),
    (
        "tx",
        "SECTIONA1.AAThe following provisions are repealed: (1)AASection 1.004, Agriculture "
        "Code; (2)AASection 1.109, Business & Commerce Code; (3)AAChapter 102A, Civil Practice "
        "and Remedies Code; (4)AASection 1.004, Finance Code; (5)AASection 30.005, Insurance "
        "Code; (6)AASection 1.005, Labor Code;",
        {
            "Tex. Agric. Code \u00a7 1.004",
            "Tex. Bus. & Com. Code \u00a7 1.109",
            "Tex. Civ. Prac. & Rem. Code ch. 102A",
            "Tex. Fin. Code \u00a7 1.004",
            "Tex. Ins. Code \u00a7 30.005",
            "Tex. Lab. Code \u00a7 1.005",
        },
    ),
    # --- Wisconsin ----------------------------------------------------------------------------
    (
        "wi",
        "AN ACT to amend 885.37 (1), 885.37 (3) (b) and 885.38 (3) (a) (intro.); to create",
        {"Wis. Stat. \u00a7 885.37", "Wis. Stat. \u00a7 885.38"},
    ),
    (
        "wi",
        "SECTION 1. 1.101 of the statutes is created to read: 1.101 Official state language; "
        "use of English in government operations.",
        {"Wis. Stat. \u00a7 1.101"},
    ),
    (
        "wi",
        "SECTION 2. 6.32 (4) of the statutes is amended to read: 6.32 (4) If the form is "
        "sufficient to accomplish registration",
        {"Wis. Stat. \u00a7 6.32"},
    ),
    (
        "wi",
        "AN ACT to repeal 6.50 (7) and 7.23 (1) (c); to renumber and amend 6.50 (8); to",
        {"Wis. Stat. \u00a7 6.50", "Wis. Stat. \u00a7 7.23"},
    ),
]


@pytest.mark.parametrize("abbr, text, expected", SNIPPETS)
def test_each_real_snippet_yields_its_canonical_cites(
    abbr: str, text: str, expected: set[str]
) -> None:
    assert registry()[abbr].cites_in_text(text) == expected


@pytest.mark.parametrize("abbr", ["pa", "ca", "ny", "tx", "wi"])
def test_a_bill_internal_section_number_is_not_a_code_cite(abbr: str) -> None:
    assert registry()[abbr].cites_in_text("Section 2. This act takes effect July 1.") == set()


OTHER_STATE = {
    "pa": "Cal. Lab. Code \u00a7 1102.5",
    "ca": "N.Y. Lab. Law \u00a7 296",
    "ny": "Cal. Lab. Code \u00a7 1102.5",
    "tx": "Fla. Stat. \u00a7 440.09",
    "wi": "Cal. Lab. Code \u00a7 1102.5",
}


@pytest.mark.parametrize("abbr, text", sorted(OTHER_STATE.items()))
def test_another_states_cite_is_not_this_states_cite(abbr: str, text: str) -> None:
    assert registry()[abbr].cites_in_text(text) == set()


def test_a_texas_section_list_names_its_code() -> None:
    """A list of sections before a code name used to read a section number as the code name."""
    code = registry()["tx"]
    assert code.cites_in_text("Sections 54.04013 and 54.0402, Family Code, are amended") == {
        "Tex. Fam. Code § 54.04013",
        "Tex. Fam. Code § 54.0402",
    }
