"""K-692: an Idaho chapter whose PDF is missing is read from its section pages.

On 2026-12-09 Idaho's title page linked the 2026 chapter 44-28 PDF, which answered 404, so the
load wrote no code row. The chapter's index and its four section pages were recorded from
legislature.idaho.gov that day. No network and no database.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.statutes import __main__ as cli
from kestrel_ingest.statutes.states import FetchUnit, get_state
from kestrel_ingest.statutes.states.id import section_page_urls

FIX = Path(__file__).parent / "fixtures" / "k692_id"
ROOT = "https://legislature.idaho.gov/statutesrules/idstat/Title44/T44CH28/"
PDF = "https://legislature.idaho.gov/wp-content/uploads/statutesrules/idstat/Title44/T44CH28.pdf"
UNIT = FetchUnit(url=PDF, kind="chapter", group="Idaho Code tit. 44, ch. 28")


def _pages() -> dict[str, bytes]:
    pages = {ROOT: (FIX / "T44CH28.html").read_bytes()}
    for n in range(2801, 2805):
        pages[f"{ROOT}SECT44-{n}/"] = (FIX / f"SECT44-{n}.html").read_bytes()
    return pages


class _Loader:
    def __init__(self, pages: dict[str, bytes]) -> None:
        self.pages = pages
        self.asked: list[str] = []

    def get(self, url: str) -> RawObject | None:
        self.asked.append(url)
        body = self.pages.get(url)
        return None if body is None else RawObject(len(self.asked), url, b"\0" * 32, body)


def test_the_index_links_each_section_page_once() -> None:
    urls = section_page_urls((FIX / "T44CH28.html").read_text())
    assert urls == [f"{ROOT}SECT44-{n}/" for n in range(2801, 2805)]


def test_the_section_pages_parse_into_the_chapter() -> None:
    code = get_state("id")
    loader = _Loader(_pages())
    raw = code.fetch_fallback(UNIT, loader)
    assert raw is not None and raw.id == 1  # the index page's raw row
    got = code.parse(UNIT, raw.payload)
    assert [n.cite for n in got.nodes[:2]] == ["Idaho Code tit. 44", "Idaho Code tit. 44, ch. 28"]
    assert got.nodes[0].heading == "LABOR"
    assert got.nodes[1].heading == "PORTABLE BENEFIT PLAN ACT"
    assert [s.cite for s in got.sections] == [f"Idaho Code § 44-{n}" for n in range(2801, 2805)]
    first = got.sections[0]
    assert first.title == "SHORT TITLE"
    assert (
        first.body == 'This act shall be known and may be cited as the "Portable Benefit Plan Act."'
    )
    assert all("TITLE 44" not in s.body and "History" not in s.body for s in got.sections)


def test_a_missing_section_page_gives_no_chapter() -> None:
    pages = _pages()
    del pages[f"{ROOT}SECT44-2803/"]
    assert get_state("id").fetch_fallback(UNIT, _Loader(pages)) is None


class _Run:
    def __init__(self) -> None:
        self.id = 1
        self.errors: list[tuple[str, str]] = []
        self.counts: defaultdict[str, int] = defaultdict(int)

    def error(self, where: str, message: str) -> None:
        self.errors.append((where, message))


def _loader(status: int) -> tuple[cli.StatuteLoader, _Run]:
    run = _Run()
    loader = cli.StatuteLoader(None, None, run, "id-code", object())  # type: ignore[arg-type]

    def _get_ok(url: str, *a: Any) -> Any:
        raise cli.FetchFailed(f"{url}: HTTP {status}")

    loader._get_ok = _get_ok  # type: ignore[method-assign]
    return loader, run


def test_a_404_takes_the_fallback_and_records_no_error() -> None:
    loader, run = _loader(404)
    fallback_raw = RawObject(7, PDF, b"\0" * 32, b"x")
    assert loader.fetch_unit(UNIT, fallback=lambda unit, ld: fallback_raw) is fallback_raw
    assert run.errors == []
    assert run.counts["units_fallback"] == 1


def test_another_failure_does_not_take_the_fallback() -> None:
    loader, run = _loader(500)
    called: list[str] = []
    got = loader.fetch_unit(UNIT, fallback=lambda unit, ld: called.append(unit.url))  # type: ignore[func-returns-value]
    assert got is None and called == []
    assert run.errors == [(PDF, f"FetchFailed: {PDF}: HTTP 500")]


def test_a_failed_fallback_keeps_the_404() -> None:
    loader, run = _loader(404)
    assert loader.fetch_unit(UNIT, fallback=lambda unit, ld: None) is None
    assert run.errors == [(PDF, f"FetchFailed: {PDF}: HTTP 404")]
