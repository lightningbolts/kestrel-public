"""K-674: the Code Reviser files article and part headings among a chapter's sections, under
numbers no rule predicts (26.26A.00099, 11.104B.5499999). They hold centered heading lines and
none of the section fields, and app.leg.wa.gov shows them with no text. A load counts them and
skips them; it does not log them as errors, so a clean RCW run reads "succeeded".

The fixtures are the real files, recorded once (rule 14).
"""

from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.statutes import wa_rcw
from kestrel_ingest.statutes.__main__ import Walk

FIXTURES = Path(__file__).parent / "fixtures" / "k674_rcw"
SECTION = Path(__file__).parent / "fixtures" / "k168_rcw" / "s4946020.htm"
HEADINGS = ["s2626A00099.htm", "s2626A42099.htm", "s11104B5499999.htm"]


@pytest.mark.parametrize("name", HEADINGS)
def test_a_heading_file_reads_as_a_heading(name: str) -> None:
    assert wa_rcw.is_heading_file((FIXTURES / name).read_bytes())


def test_a_section_file_is_not_a_heading() -> None:
    assert not wa_rcw.is_heading_file(SECTION.read_bytes())


def test_an_unknown_layout_is_not_a_heading() -> None:
    """A file with neither the section fields nor only centered lines still fails loudly."""
    assert not wa_rcw.is_heading_file(b"<html><body><p>Something new</p></body></html>")
    with pytest.raises(wa_rcw.RcwParseError):
        wa_rcw.parse_section(b"<html><body><p>Something new</p></body></html>", "RCW 1.01.010")


def test_a_load_counts_heading_files_and_logs_no_error() -> None:
    errors: list[tuple[str, str]] = []

    @contextmanager
    def item(where: str) -> Any:
        try:
            yield
        except Exception as err:  # the real Run logs and goes on
            errors.append((where, f"{type(err).__name__}: {err}"))

    run = SimpleNamespace(
        id=1, counts=Counter(), error=lambda w, m: errors.append((w, m)), item=item
    )
    files = {f"https://example.test/{name}": (FIXTURES / name).read_bytes() for name in HEADINGS}
    walk = Walk(
        conn=None,
        run=run,  # type: ignore[arg-type]
        get=lambda url: RawObject(1, url, b"", files[url]),
        commit=lambda: None,
    )
    items = []
    for n, url in enumerate(files):
        entry = wa_rcw.Entry(url=url, name=f"RCW 26 . 26A .0009{n}", is_dir=False, stamp=f"s{n}")
        node = wa_rcw.Node("section", f"RCW 26.26A.0009{n}", "RCW 26.26A", f"0026.26A.0009{n}")
        items.append((entry, node))
    walk._process_files(items)
    assert errors == []
    assert run.counts["heading_files"] == 3
