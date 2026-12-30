"""K-691: Wyoming title PDFs parse the same from many threads at once.

PDFium is not thread-safe. On 2026-12-09 the four-thread statute parse pool failed every
Wyoming title with "Failed to load page" or "Data format error" though the stored PDFs were
whole. The recorded Title 27 fixture is parsed from eight threads, many times over.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from kestrel_ingest.statutes.states import FetchUnit, get_state

PDF = Path(__file__).parent / "fixtures" / "k654_wy" / "Title27.pdf"


def test_title_pdfs_parse_the_same_from_eight_threads() -> None:
    code = get_state("wy")
    unit = FetchUnit(url="https://wyoleg.gov/statutes/compress/Title27.pdf", kind="title")
    payload = PDF.read_bytes()
    want = [s.cite for s in code.parse(unit, payload).sections]
    with ThreadPoolExecutor(max_workers=8) as pool:
        got = list(pool.map(lambda _: code.parse(unit, payload), range(48)))
    assert all([s.cite for s in parsed.sections] == want for parsed in got)
