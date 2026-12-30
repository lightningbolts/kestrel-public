"""K-1191: Louisiana, Nevada and West Virginia sections keep their text (decision 0968).

The fixtures are whole pages recorded from the three states' own sites on 2026-12-27; no test
calls a live source.
"""

from __future__ import annotations

import contextlib
from collections import Counter
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest
from kestrel_ingest.statutes import __main__ as loader
from kestrel_ingest.statutes import parallel, store
from kestrel_ingest.statutes.blank_text import is_blank, too_many_blank
from kestrel_ingest.statutes.states import FetchUnit, Parsed, la, nv, wv
from kestrel_ingest.statutes.wa_rcw import Section

FIXTURES = Path(__file__).parent / "fixtures" / "k1191_law"


def _la(doc: str) -> Section:
    unit = FetchUnit(url=f"https://legis.la.gov/legis/LawPrint.aspx?d={doc}", kind="section")
    return la.CODE.parse(unit, (FIXTURES / f"la_{doc}.html").read_bytes()).sections[0]


def _nv() -> dict[str, Section]:
    unit = FetchUnit(url="https://www.leg.state.nv.us/NRS/NRS-447.html", kind="chapter")
    parsed = nv.CODE.parse(unit, (FIXTURES / "nv_447.html").read_bytes())
    return {s.cite: s for s in parsed.sections}


def _wv(article: str) -> dict[str, Section]:
    chapter, art = article.split("-")
    unit = FetchUnit(
        url=f"{wv.AJAX}?action=get_all_sections&chp={chapter}&art={art}", kind="article"
    )
    parsed = wv.CODE.parse(unit, (FIXTURES / f"wv_{article}.json").read_bytes())
    return {s.cite: s for s in parsed.sections}


def test_a_louisiana_section_whose_paragraphs_are_spans_is_whole() -> None:
    section = _la("78397")
    assert (section.cite, section.title) == ("La. R.S. 14:30", "First degree murder")
    lines = section.body.splitlines()
    assert lines[0] == "A. First degree murder is the killing of a human being:"
    # One paragraph is one line, however the page's source wraps it.
    assert lines[1].startswith("(1) When the offender has specific intent to kill")
    assert lines[1].endswith("cruelty to the elderly and persons with infirmities.")
    assert section.history is not None and "Acts 2026, No. 120, §1." in section.history
    assert "Acts 1973" not in section.body


def test_a_louisiana_chapter_caption_is_not_the_section_heading() -> None:
    section = _la("97020")
    assert (section.cite, section.title) == ("La. R.S. 40:1061", "Abortion; prohibition")
    assert section.body.startswith("A. The provisions of this Act shall become effective")
    assert section.body.endswith("cited, as the Human Life Protection Act.")
    assert section.history is not None and section.history.startswith("Acts 2006, No. 467")
    assert section.notes is not None and section.notes.startswith("NOTE: Former R.S. 40:1061")


def test_a_nevada_section_keeps_the_words_beside_its_heading() -> None:
    sections = _nv()
    assert len(sections) == 27
    assert all(s.body for s in sections.values())
    only = sections["Nev. Rev. Stat. § 447.003"]
    assert only.title == "Definitions."
    assert only.body.startswith("As used in this chapter, unless the context otherwise requires")
    listed = sections["Nev. Rev. Stat. § 447.007"]
    assert listed.title == "“Health authority” defined."
    assert listed.body.splitlines()[0] == "“Health authority” means:"
    assert listed.body.splitlines()[1].startswith("1. The officers and agents of the Division")


def test_a_blank_heading_does_not_end_a_west_virginia_section() -> None:
    sections = _wv("8-21")
    section = sections["W. Va. Code § 8-21-8"]
    assert section.title == "Purchase, lease or condemnation of real property."
    assert section.body.startswith("The board is hereby granted the power and authority to acquire")
    assert all(s.body for s in sections.values())
    # Paragraphs written as small headings are paragraphs.
    lines = _wv("48-31")["W. Va. Code § 48-31-104"].body.splitlines()
    assert lines[0].startswith("(a) A court may issue an order")
    assert lines[1].startswith("(b) If a court has issued a temporary order")


def test_a_repealed_west_virginia_section_says_so() -> None:
    section = _wv("25-1")["W. Va. Code § 25-1-1"]
    assert section.title == "Repealed"
    assert section.body == "Repealed\nActs, 2018 Reg. Sess., Ch. 107."


def _section(n: int, title: str, body: str) -> Section:
    return Section(cite=f"T § {n}", title=title, body=body, history=None, notes=None)


def test_a_blank_section_counts_unless_its_heading_says_why() -> None:
    assert is_blank(_section(1, "Definitions", " "))
    assert not is_blank(_section(1, "Definitions", "Text."))
    assert not is_blank(_section(1, "Repealed by Acts 1978", ""))
    assert not is_blank(_section(1, "[Reserved]", ""))
    assert too_many_blank(38, 100)
    assert not too_many_blank(19, 100)
    assert not too_many_blank(170, 28_630)


@pytest.mark.parametrize(("blank", "status"), [(30, "error"), (0, "good")])
def test_a_load_that_lost_its_text_is_not_a_success(
    blank: int, status: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    wrote: list[str] = []

    def mark_removed(*_: object) -> int:
        wrote.append("removed")
        return 0

    monkeypatch.setattr(store, "record_statutes_batch", lambda *a: ({}, set()))
    monkeypatch.setattr(store, "mark_removed", mark_removed)
    monkeypatch.setattr(store, "write_state_code", lambda *a: wrote.append("code"))
    monkeypatch.setattr(store, "refresh_section_counts", lambda *a: 0)
    monkeypatch.setattr(store, "refresh_child_counts", lambda *a: 0)
    monkeypatch.setattr(store, "cites_absent", lambda *a: 0)
    for name in ("refresh_references", "refresh_links", "refresh_activity"):
        monkeypatch.setattr(store, name, lambda *a, **k: {})
    monkeypatch.setattr(loader, "_long", lambda conn: None)
    errors: list[tuple[str, str]] = []
    run = SimpleNamespace(id=1, counts=Counter(), errors=errors, error=lambda *a: errors.append(a))
    conn = SimpleNamespace(commit=lambda: None)
    load = parallel.CodeLoad(code=la.CODE, conn=conn, run=run)  # type: ignore[arg-type]
    parsed = Parsed(
        sections=[_section(n, "Definitions", "" if n < blank else "Text.") for n in range(100)]
    )
    loader._write_parsed(load, FetchUnit(url="u", kind="section"), parsed, 1)
    loader._finish_state(load)
    if status == "error":
        assert "30 of 100 sections have no text" in errors[0][1]
        assert wrote == []
    else:
        assert not errors
        assert wrote == ["removed", "code"]


@pytest.mark.parametrize(
    ("flags", "kind"),
    [
        ([], "live"),
        (["--force"], "live"),
        (["--load-only"], "backfill"),
        (["--repair"], "backfill"),
    ],
)
def test_a_load_that_repairs_stored_text_is_a_backfill(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, flags: list[str], kind: str
) -> None:
    """A backfill writes no event (rule 5), so followers are not told the law changed."""
    made: list[str] = []

    class Stop(Exception):
        pass

    def run(conn: object, adapter: str, kind: str, jurisdiction: str) -> None:
        made.append(kind)
        raise Stop

    monkeypatch.setenv("KESTREL_STATUTES_LOCK_DIR", str(tmp_path))
    monkeypatch.setattr("kestrel_ingest.backfill.db.connect", lambda *a, **k: MagicMock())
    monkeypatch.setattr("kestrel_ingest.backfill.rawstore.default_store", lambda: None)
    monkeypatch.setattr(loader, "ensure_state", lambda conn, abbr: None)
    monkeypatch.setattr(loader, "_live_client", lambda offline: None)
    monkeypatch.setattr(loader, "Run", run)
    with contextlib.suppress(Stop, SystemExit):
        loader.main(["states", "--only", "nv", *flags])
    assert made == [kind]
