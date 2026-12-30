"""Sections of a bill version, and the amendment drafting fixtures (spec section 16; K-17).

The web app's amendment test (apps/web/test/amendment-lines.test.ts) drafts against HB 1128's
recorded texts from `bases.json`: each version's sections and printed line table, as the worker
stores them. `test_bases_fixture_matches_the_worker` keeps that file equal to what the worker
computes from the recorded PDFs. To rewrite it after a change to the text or the section split:

    KESTREL_WRITE_FIXTURES=1 uv run pytest services/ingest/tests/text/test_sections.py

The expected amendment lines live in `amendment_cases.json`. `test_cited_lines_are_printed`
checks each one against the printed PDF independently of `pdf_lines`: pypdf's plain text mode
prints the margin number at the end of each line, and the words around each change (the anchor,
or the start of the struck text) must sit on the page and numbered line the amendment cites.
"""

from __future__ import annotations

import io
import json
import os
import re
from typing import Any

import pytest
from kestrel_ingest.text.pdf_lines import extract
from kestrel_ingest.text.sections import SECTION_VERSION, split
from pypdf import PdfReader

from .conftest import TEXT_FIXTURES, pdf

VERSIONS = ["1128", "1128-S", "1128-S2"]


def test_sections_cover_each_version() -> None:
    for version in VERSIONS:
        text = extract(pdf(version)).text
        sections = split(text)
        assert sections[0].heading == "Title" and sections[0].ordinal == 0
        assert sections[0].body.startswith("AN ACT Relating to establishing")
        assert [s.ordinal for s in sections] == list(range(len(sections)))
        for s in sections[1:]:
            assert s.heading == f"NEW SECTION. Sec. {s.ordinal}."
            assert s.change_kind == "new" and s.amends_cite is None
        for s in sections:
            assert text[s.char_start : s.char_end] == s.body
            assert not s.body.endswith(("\n", " "))
        # Sections follow one another; only the enacting clause sits outside them.
        gaps = [
            text[a.char_end : b.char_start] for a, b in zip(sections, sections[1:], strict=False)
        ]
        assert gaps[0].strip() == "BE IT ENACTED BY THE LEGISLATURE OF THE STATE OF WASHINGTON:"
        assert all(g == "\n" for g in gaps[1:])
        assert sections[-1].char_end == len(text)
    assert len(split(extract(pdf("1128")).text)) == 11
    assert len(split(extract(pdf("1128-S2")).text)) == 8


def test_amendatory_repealing_and_plain_headings() -> None:
    text = (
        "AN ACT Relating to wages; amending RCW 49.46.020; and repealing RCW 49.46.090.\n"
        "BE IT ENACTED BY THE LEGISLATURE OF THE STATE OF WASHINGTON:\n"
        "Sec. 1. RCW 49.46.020 and 2019 c 1 s 2 are each amended to read as follows:\n"
        "(1) Every employer shall pay ((ten)) twelve dollars.\n"
        "NEW SECTION. Sec. 2. The following acts or parts of acts are each repealed:\n"
        "(1) RCW 49.46.090 (Payment of wages) and 2010 c 8 s 1; and\n"
        "NEW SECTION. Sec. 3. RCW 49.46.100 is recodified as a section in chapter 49.48 RCW.\n"
        "Sec. 4. This act takes effect January 1, 2028."
    )
    s = split(text)
    assert [(x.ordinal, x.heading, x.change_kind, x.amends_cite) for x in s] == [
        (0, "Title", "none", None),
        (1, "Sec. 1.", "amend", "RCW 49.46.020"),
        (2, "NEW SECTION. Sec. 2.", "repeal", None),
        (3, "NEW SECTION. Sec. 3.", "recodify", None),
        (4, "Sec. 4.", "none", None),
    ]
    assert s[1].body.endswith("twelve dollars.")


def build() -> dict[str, Any]:
    out: dict[str, Any] = {"section_version": SECTION_VERSION, "versions": []}
    for version in VERSIONS:
        text = extract(pdf(version))
        out["versions"].append(
            {
                "key": version,
                "sections": [
                    {
                        "ordinal": s.ordinal,
                        "heading": s.heading,
                        "change_kind": s.change_kind,
                        "char_start": s.char_start,
                        "body": s.body,
                    }
                    for s in split(text.text)
                ],
                "lines": [[ln.page, ln.line, ln.char_start, ln.char_end] for ln in text.lines],
            }
        )
    return out


def test_bases_fixture_matches_the_worker() -> None:
    path = TEXT_FIXTURES / "bases.json"
    fresh = build()
    if os.environ.get("KESTREL_WRITE_FIXTURES"):
        path.write_text(json.dumps(fresh, ensure_ascii=False, separators=(",", ":")) + "\n")
    assert json.loads(path.read_text()) == fresh


CASES = json.loads((TEXT_FIXTURES / "amendment_cases.json").read_text())
_CITE = re.compile(r"^On page (\d+), (?:beginning on )?line (\d+)")


def _printed_line(version: str, page: int, line: int) -> str:
    """The text of one numbered line from pypdf's plain mode, where each line of bill text ends
    with its margin number. Numbers are taken in sequence (1, 2, 3, ...) down the page."""
    plain = PdfReader(io.BytesIO(pdf(version))).pages[page - 1].extract_text()
    expected = 1
    for raw in plain.splitlines():
        raw = raw.rstrip()
        if raw.endswith(str(expected)) and raw[: -len(str(expected))].strip():
            if expected == line:
                return re.sub(r"\s+", " ", raw[: -len(str(expected))]).strip()
            expected += 1
    raise AssertionError(f"{version} page {page} has no printed line {line}")


@pytest.mark.parametrize("case", CASES["cases"], ids=lambda c: c["name"])
def test_cited_lines_are_printed(case: dict[str, Any]) -> None:
    for expected in case["expected"]:
        m = _CITE.match(expected["text"])
        assert m, expected
        page, line = int(m.group(1)), int(m.group(2))
        assert (page, line) == (expected["page"], expected["line"])
        printed = _printed_line(case["version"], page, line)
        for text in expected["on_line"]:
            assert text in printed, (printed, text)


def test_case_edits_apply_once() -> None:
    bases = {v["key"]: v for v in build()["versions"]}
    for case in CASES["cases"]:
        [section] = [
            s for s in bases[case["version"]]["sections"] if s["ordinal"] == case["section"]
        ]
        assert section["body"].count(case["find"]) == 1, case["name"]


def test_a_version_with_no_numbered_section_is_one_text_section() -> None:
    text = "Joint Resolution\nResolved by the Senate and House,\nThat the rule is disapproved.\n"
    (only,) = split(text)
    assert (only.ordinal, only.heading, only.change_kind) == (1, "Text", "none")
    assert only.body == text[only.char_start : only.char_end] == text.rstrip("\n")
    wa = (
        "AN ACT Relating to a memorial.\nWHEREAS, the river runs;\n"
        "NOW, THEREFORE, be it resolved.\n"
    )
    title, body = split(wa)
    assert title.heading == "Title" and body.heading == "Text"
    assert body.body.startswith("WHEREAS")
    assert split("") == []
