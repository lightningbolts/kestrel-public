"""K-184 California version text from the pubinfo `.lob` XML (decision 0272).

The XML files are the ones the recorded full dump of November 26, 2026 names for the fixture
bills (tests/fixtures/ca_leginfo, added with `record lobs`). No test calls the host (rule 14).
"""

from __future__ import annotations

import hashlib
import io
import zipfile
from collections import Counter
from pathlib import Path

import pytest
from kestrel_ingest.adapters.ca_leginfo.pubinfo import read_zip
from kestrel_ingest.adapters.ca_leginfo.text import BadXml, extract, read_texts
from kestrel_ingest.text.fetch import text_key
from kestrel_ingest.text.sections import split

FULL = Path(__file__).resolve().parents[1] / "fixtures" / "ca_leginfo" / "pubinfo_daily_Thu.zip"


def _xml(version_id: str) -> bytes:
    body = FULL.read_bytes()
    (row,) = [r for r in read_zip(body)["BILL_VERSION_TBL"] if r["bill_version_id"] == version_id]
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        return z.read(str(row["bill_xml"]))


def test_an_amended_version_reads_as_it_now_stands() -> None:
    text = extract(_xml("20250SB1698AMD")).text
    lines = text.split("\n")
    # The title as amended; the struck title ("An act relating to homelessness.") is gone.
    assert lines[0].startswith("An act to amend Section 65583 of the Government Code")
    assert "An act relating to homelessness." not in text
    # The struck section of the introduced text is gone too.
    assert "It is the intent of the Legislature to enact legislation" not in text
    assert lines[1] == "LEGISLATIVE COUNSEL'S DIGEST"
    assert "Vote: majority\tAppropriation: no\tFiscal Committee: yes\tLocal Program: yes" in lines
    assert "The people of the State of California do enact as follows:" in lines
    # A section's number starts the line of its first paragraph, as printed.
    assert "SECTION 1. (a) The Legislature finds and declares all of the following:" in lines
    i = lines.index("SEC. 2. Section 65583 of the Government Code is amended to read:")
    assert lines[i + 1].startswith("65583. The housing element shall consist of")
    # The source's own line breaks and tabs inside a paragraph are spaces.
    assert "\t" not in "\n".join(ln for ln in lines if not ln.startswith("Vote:"))
    assert "  " not in text
    headings = [s.heading for s in split(text)]
    assert headings == ["SECTION 1.", "SEC. 2.", "SEC. 3.", "SEC. 4.", "SEC. 5.", "SEC. 6."]


def test_a_resolution_reads_its_whereas_and_resolved_clauses() -> None:
    text = extract(_xml("20250ACR3899INT")).text
    lines = text.split("\n")
    assert lines[0] == "Relative to the 9/11 Remembrance Flag."
    assert lines[3] == "Fiscal Committee: no"
    assert lines[4].startswith("WHEREAS, The 9/11 Remembrance Flag is a symbol")
    assert lines[5].startswith(
        "Resolved by the Assembly of the State of California, the Senate thereof concurring,"
        " That the chief administrator"
    )
    assert [s.heading for s in split(text)] == ["Text"]


def test_every_recorded_version_has_text() -> None:
    body = FULL.read_bytes()
    rows = read_zip(body)["BILL_VERSION_TBL"]
    with zipfile.ZipFile(io.BytesIO(body)) as z:
        for row in rows:
            if str(row["bill_id"]).endswith("GRP1"):
                continue  # not a bill (decision 0160)
            text = extract(z.read(str(row["bill_xml"])))
            assert text.text.strip() and text.lines == () and text.page_count is None


def test_unreadable_xml_fails() -> None:
    with pytest.raises(BadXml):
        extract(b"<caml:MeasureDoc")
    with pytest.raises(BadXml):
        extract(b"<MeasureDoc/>")


class _Store:
    def __init__(self) -> None:
        self.put_keys: list[str] = []

    def put(self, key: str, body: bytes, media_type: str | None) -> None:
        self.put_keys.append(key)

    def get(self, key: str) -> bytes:
        raise AssertionError(key)


def test_the_same_xml_is_not_read_again() -> None:
    body = FULL.read_bytes()
    rows = read_zip(body)["BILL_VERSION_TBL"]
    store, counts = _Store(), Counter[str]()
    first = read_texts(store, body, rows, {}, "raw/ca-leginfo/x", counts)
    assert len(first) == len(rows) - 1 == counts["texts_read"]  # all but GRP 1
    assert counts["text_unreadable"] == 1
    sb16 = first["20250SB1698AMD"]
    expected = hashlib.sha256(extract(_xml("20250SB1698AMD")).text.encode()).digest()
    assert sb16["text_sha256"] == expected.hex()
    assert text_key(expected) in store.put_keys
    again_store, again = _Store(), Counter[str]()
    second = read_texts(again_store, body, rows, first, "raw/ca-leginfo/y", again)
    assert second == first  # the first zip's fields, its raw key included
    assert again_store.put_keys == [] and again["texts_read"] == 0
