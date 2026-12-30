"""K-1190: the D.C. Code comes whole from the Council's XML, and cut law text is refused.

The site's chapter JSON cut every paragraph at about 80 characters and left out sections with no
numbered paragraphs. The fixture holds real files from the 2026-12-20 archive; its index files
list only the sections recorded with them.
"""

from __future__ import annotations

import io
import json
import zipfile
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from kestrel_ingest.statutes import __main__ as loader
from kestrel_ingest.statutes.cut_text import looks_cut
from kestrel_ingest.statutes.states import FetchUnit, Parsed, dc
from kestrel_ingest.statutes.wa_rcw import Section

FIXTURES = Path(__file__).parent / "fixtures" / "k1190_dc"
UNIT = FetchUnit(url="https://example.test/code.zip", kind="code", stamp="abc")


@pytest.fixture(scope="module")
def parsed() -> Parsed:
    return dc.CODE.parse(UNIT, (FIXTURES / "code.zip").read_bytes())


def _bodies(parsed: Parsed) -> dict[str, str]:
    return {s.cite: s.body for s in parsed.sections}


def test_a_long_paragraph_is_whole(parsed: Parsed) -> None:
    body = _bodies(parsed)["D.C. Code § 8-1774.51"]
    assert (
        "(b) A homeowners association, condominium owners association, or cooperative housing"
        " association shall not prohibit an owner or member from installing or using a solar"
        " energy collection device" in body
    )
    assert max(len(line) for line in body.splitlines()) > 400
    assert "May 1" not in body.splitlines()[-1]  # the annotations stay out


def test_a_section_with_no_numbered_paragraph_has_its_text(parsed: Parsed) -> None:
    assert _bodies(parsed)["D.C. Code § 28:1-107"] == "Section captions are part of this subtitle."


def test_the_commercial_code_hangs_from_its_articles(parsed: Parsed) -> None:
    nodes = {node.cite: node for node in parsed.nodes}
    section = nodes["D.C. Code § 28:1-101"]
    assert section.parent_cite == "D.C. Code tit. 28, art. 1"
    assert section.official_url.endswith("/sections/28~1-101")
    article = nodes[section.parent_cite]
    assert (article.level, article.parent_cite) == ("article", "D.C. Code tit. 28")
    assert article.official_url.endswith("/titles/28/subtitles/I/articles/1")
    assert dc.CODE.path_slug(article.cite) == "1"
    assert dc.CODE.path_slug(section.cite) == "28:1-101"


def test_empty_and_suspended_sections_are_left_out(parsed: Parsed) -> None:
    cites = {node.cite for node in parsed.nodes}
    assert "D.C. Code § 8-101.02" not in cites  # "Repealed."
    assert "D.C. Code § 1-301.62" not in cites  # "Recodified as § 1-306.01."
    assert not any("Perm" in cite or cite == "D.C. Code tit. 99" for cite in cites)


def test_the_printed_labels_tables_and_notes(parsed: Parsed) -> None:
    bodies = _bodies(parsed)
    # A number the Council added for citing only is not printed.
    assert bodies["D.C. Code § 41-152.01"].startswith("Subject to § 41-152.10, the following")
    table = bodies["D.C. Code § 1-609.03"]
    assert "Up to 6 months | 2 weeks of the employee’s basic pay" in table.splitlines()
    assert "\n(g) (1) Pursuant to regulations" in table
    assert "ARTICLE I PURPOSE" in bodies["D.C. Code § 7-1121"]
    assert "District of Columbia" in bodies["D.C. Code § 1-1231.15"].splitlines()


def test_every_node_has_its_parent_and_no_cite_repeats(parsed: Parsed) -> None:
    cites = [node.cite for node in parsed.nodes]
    assert len(cites) == len(set(cites))
    assert {n.parent_cite for n in parsed.nodes if n.parent_cite} <= set(cites)


def test_the_plan_takes_the_newest_publication() -> None:
    refs = [
        {"ref": "refs/heads/publication/2031-02-01", "object": {"sha": "new"}},
        {"ref": "refs/heads/publication/2026-05-23.2032-01-01", "object": {"sha": "snapshot"}},
        {"ref": "refs/heads/publication/2026-05-23", "object": {"sha": "old"}},
    ]
    assert dc.newest_publication(json.dumps(refs).encode()) == "new"
    recorded = (FIXTURES / "branches.json").read_bytes()
    assert dc.newest_publication(recorded) == "c7cc2f89d05667ca0e806ee95d742c9e509e10f5"
    with pytest.raises(RuntimeError):
        dc.newest_publication(b'{"message": "API rate limit exceeded"}')


def test_an_archive_missing_a_listed_file_stops_the_load() -> None:
    source = zipfile.ZipFile(FIXTURES / "code.zip")
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as partial:
        for name in source.namelist():
            if not name.endswith("8-1774.51.xml"):
                partial.writestr(name, source.read(name))
    with pytest.raises(KeyError):
        dc.CODE.parse(UNIT, buffer.getvalue())
    with pytest.raises(ValueError):
        dc.CODE.parse(UNIT, b"<html>rate limited</html>")


def test_bill_text_cites_reach_every_part_of_the_code() -> None:
    assert dc.CODE.cites_in_text(
        "D.C. Official Code § 28:9-102; D.C. Code § 28:2A-101; D.C. Official Code § 29A-101.01;"
        " D.C. Official Code § 8-1774.51(b)"
    ) == {
        "D.C. Code § 28:9-102",
        "D.C. Code § 28:2A-101",
        "D.C. Code § 29A-101.01",
        "D.C. Code § 8-1774.51",
    }


def _cut(parsed: Parsed) -> list[Section]:
    """The fixture's paragraphs as the chapter JSON gave them: one line, cut at 79 characters."""
    lines = [line for s in parsed.sections for line in s.body.splitlines() if len(line) > 120]
    return [replace(parsed.sections[0], cite=str(i), body=x[:79]) for i, x in enumerate(lines)]


def test_cut_text_is_told_from_whole_text(parsed: Parsed) -> None:
    cut = _cut(parsed)
    assert len(cut) >= 20
    assert looks_cut(cut)
    assert not looks_cut(parsed.sections)
    # Hard line breaks alone (Wyoming), or a missing final period alone (Wisconsin), are not cuts.
    wrapped = [
        replace(s, body=s.body + "\nand the rest of the sentence ends here, as law text does.")
        for s in cut
    ]
    assert not looks_cut(wrapped)
    assert not looks_cut([replace(s, body=s.body * 5) for s in cut])


def test_a_cut_unit_is_refused_before_anything_is_written(parsed: Parsed) -> None:
    load = SimpleNamespace(code=dc.CODE, run=None, conn=None)  # any write would fail on None
    with pytest.raises(ValueError, match="cut short"):
        loader._write_parsed(load, UNIT, Parsed(sections=_cut(parsed)), 1)  # type: ignore[arg-type]
