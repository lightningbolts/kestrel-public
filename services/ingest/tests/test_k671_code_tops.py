"""K-671: every state code's top level is its real titles, not one code wrapper or its chapters.

The parser tests replay the recorded fixtures only (rule 14). Colorado and North Dakota stored
one wrapper root; New Jersey stored a division wrapper. D.C., Florida, and Iowa stored no title
level at all. Each state below either has several title roots or gives every chapter in its
fixture a title parent that is also returned.
"""

from __future__ import annotations

import io
import zipfile
from pathlib import Path

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.statutes.states import (
    FetchUnit,
    Parsed,
    co,
    dc,
    fl,
    ia,
    nd,
    nj,
)

FIXTURES = Path(__file__).parent / "fixtures"


def fixture(directory: str, name: str) -> bytes:
    return (FIXTURES / directory / name).read_bytes()


class _Head:
    status = 200
    etag = '"index-etag"'
    last_modified = "Tue, 01 Dec 2026 20:12:43 GMT"

    def head(self, url: str) -> _Head:
        return self


class _Source:
    """A loader's plan-time client: recorded pages by URL and an optional HEAD."""

    def __init__(self, pages: dict[str, bytes], *, head: bool = False) -> None:
        self.pages = pages
        self.client = _Head() if head else None

    def get(self, url: str) -> RawObject:
        if url not in self.pages:
            raise KeyError(url)
        return RawObject(1, url, b"", self.pages[url])


def _roots(parsed: Parsed) -> list:
    return [node for node in parsed.nodes if node.parent_cite is None]


def _nj_payload() -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as archive:
        archive.writestr("STATUTES.TXT", fixture("k657_nj", "statutes.txt"))
    return buffer.getvalue()


def _co_parsed() -> list[Parsed]:
    return [
        co.CODE.parse(FetchUnit(url=co.ZIP, kind="code"), payload)
        for payload in (
            fixture("k653_co", "crs2026-title-08.zip"),
            fixture("k653_co", "crs2026-title-14.zip"),
        )
    ]


def _nd_parsed() -> Parsed:
    return nd.CODE.parse(
        FetchUnit(url=nd.JSON, kind="code"),
        fixture("k653_nd", "century_code.json"),
    )


def _nj_parsed() -> Parsed:
    return nj.CODE.parse(
        FetchUnit(url=nj.ZIP, kind="statutes"),
        _nj_payload(),
    )


def _unit_from_plan(module: object, unit: int = 0) -> FetchUnit:
    """The planned unit for the fixture that holds this state's chapter page."""
    if module is dc:
        units = dc.CODE.plan(_Source({dc.BRANCHES: fixture("k1190_dc", "branches.json")}))
    elif module is fl:
        units = fl.CODE.plan(
            _Source(
                {
                    fl.INDEX: fixture("k653_fl", "index.html"),
                    f"{fl.INDEX}?App_mode=Display_Index&Title_Request=XXXI": fixture(
                        "k653_fl", "title31.html"
                    ),
                }
            )
        )
    else:
        units = ia.CODE.plan(
            _Source(
                {
                    ia.INDEX: fixture("k657_ia", "index.html"),
                    "https://www.legis.iowa.gov/law/iowaCode/chapters?title=I&year=2026": fixture(
                        "k657_ia", "chapters_I.html"
                    ),
                    "https://www.legis.iowa.gov/law/iowaCode/chapters?title=VI&year=2026": fixture(
                        "k657_ia", "chapters_VI.html"
                    ),
                }
            )
        )
    return units[unit]


def _dc_parsed() -> Parsed:
    return dc.CODE.parse(_unit_from_plan(dc), fixture("k1190_dc", "code.zip"))


def _fl_parsed() -> Parsed:
    return fl.CODE.parse(_unit_from_plan(fl), fixture("k653_fl", "chapter440.html"))


def _ia_parsed() -> Parsed:
    return ia.CODE.parse(_unit_from_plan(ia, 1), fixture("k657_ia", "chapter216.xml"))


def _assert_title_roots(parsed: Parsed) -> None:
    roots = _roots(parsed)
    assert roots, "the code lists no roots"
    assert all(root.level == "title" for root in roots), [(root.level, root.cite) for root in roots]
    chapters = [node for node in parsed.nodes if node.level == "chapter"]
    assert chapters, "the fixture returned no chapter"
    cites = {node.cite: node for node in parsed.nodes}
    for chapter in chapters:
        parent = cites.get(chapter.parent_cite)
        assert parent is not None, f"{chapter.cite} has a parent not returned"
        assert parent.level == "title", f"{chapter.cite} is not under a title"
        assert parent in roots


def test_colorado_titles_are_the_roots() -> None:
    roots = [root for parsed in _co_parsed() for root in _roots(parsed)]
    assert len({root.cite for root in roots}) > 1
    assert all(root.level == "title" for root in roots)
    assert "C.R.S." not in {root.cite for root in roots}


def test_north_dakota_titles_are_the_roots() -> None:
    parsed = _nd_parsed()
    roots = _roots(parsed)
    assert len(roots) > 1
    assert all(root.level == "title" for root in roots)
    assert "N.D. Cent. Code" not in {root.cite for root in roots}
    assert all(node.parent_cite != "N.D. Cent. Code" for node in parsed.nodes)


def test_new_jersey_titles_are_the_roots() -> None:
    parsed = _nj_parsed()
    roots = _roots(parsed)
    assert len(roots) > 1
    assert all(root.level == "title" for root in roots)
    assert "N.J. Stat. Ann." not in {root.cite for root in roots}
    assert all(node.parent_cite != "N.J. Stat. Ann." for node in parsed.nodes)


def test_district_of_columbia_has_a_title_above_its_chapter() -> None:
    parsed = _dc_parsed()
    headings = {root.cite: root.heading for root in _roots(parsed)}
    assert headings["D.C. Code tit. 2"] == "Government Administration."
    assert len(headings) > 1
    _assert_title_roots(parsed)


def test_florida_has_a_title_above_its_chapter() -> None:
    parsed = _fl_parsed()
    assert [root.cite for root in _roots(parsed)] == ["Fla. Stat. tit. XXXI"]
    assert _roots(parsed)[0].heading == "LABOR"
    _assert_title_roots(parsed)


def test_iowa_has_a_title_above_its_chapter() -> None:
    parsed = _ia_parsed()
    assert [root.cite for root in _roots(parsed)] == ["Iowa Code tit. VI"]
    assert _roots(parsed)[0].heading == "HUMAN SERVICES"
    _assert_title_roots(parsed)
