"""K-693: New York laws with rules, joint rules and other kinds store allowed levels.

On 2026-12-09 the New York load (run 173387) failed six laws: their documents carry RULE,
JOINT_RULE, SUBARTICLE, PREAMBLE and MISC levels, which `core.statute_nodes.level` does not
allow, and a kind with no label took the law's own cite. The Senate Assembly rules law (CMA,
10 rules and 4 joint rules) was recorded from the Senate API's stored answer that day.
"""

from __future__ import annotations

from pathlib import Path

from kestrel_ingest.statutes.states import FetchUnit, ny

FIX = Path(__file__).parent / "fixtures" / "k662_ny" / "law-CMA-full.json"
ALLOWED = {
    "title",
    "subtitle",
    "division",
    "part",
    "subpart",
    "chapter",
    "subchapter",
    "article",
    "subdivision",
    "section",
}


def test_rules_and_joint_rules_store_allowed_levels_and_their_own_cites() -> None:
    unit = FetchUnit(url="https://legislation.nysenate.gov/api/3/laws/CMA?full=true", kind="law")
    parsed = ny.CODE.parse(unit, FIX.read_bytes())
    assert {n.level for n in parsed.nodes} <= ALLOWED
    cites = [n.cite for n in parsed.nodes]
    assert len(cites) == len(set(cites))
    parts = [n for n in parsed.nodes if n.level != "section"]
    rules = [n for n in parts if " rule " in n.cite and " joint " not in n.cite]
    joint = [n for n in parts if " joint rule " in n.cite]
    assert (len(rules), len(joint)) == (10, 4)
    assert all(n.level == "part" for n in rules + joint)
    assert len(parsed.sections) == 70


def test_a_section_under_a_rule_is_cited_under_it() -> None:
    unit = FetchUnit(url="https://legislation.nysenate.gov/api/3/laws/CMA?full=true", kind="law")
    parsed = ny.CODE.parse(unit, FIX.read_bytes())
    cites = [s.cite for s in parsed.sections]
    assert len(cites) == len(set(cites))
    assert "N.Y. Asse. Rule. Law rule 1 § 1" in cites
    assert "N.Y. Asse. Rule. Law rule 2 § 1" in cites
