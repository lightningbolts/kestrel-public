"""The paragraphs of a state's Word (.docx) rule file, with each paragraph's style (K-973,
decision 0870). Iowa and Louisiana publish their codes and registers this way; the styles are
how Louisiana marks a section, its notes, and a register item's parts.

A table row becomes one paragraph with its cells apart by " | ", as the WAC's tables are kept.
Read with the standard library only; the run reading of one paragraph is the bill text reader's
(`text.documents`), so a tracked deletion is left out here too.
"""

from __future__ import annotations

import io
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from xml.etree import ElementTree

from kestrel_ingest.text.documents import _docx_runs

_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
# A part larger than this unpacked is not a rule file.
MAX_PART_BYTES = 300 * 1024 * 1024


class DocxError(ValueError):
    """A payload that does not read as a Word file."""


@dataclass(frozen=True)
class Paragraph:
    style: str  # '' when the paragraph names none
    text: str


def _part(z: zipfile.ZipFile, name: str) -> ElementTree.Element:
    if z.getinfo(name).file_size > MAX_PART_BYTES:
        raise DocxError(f"{name} is too large")
    return ElementTree.fromstring(z.read(name))


def _clean(text: str) -> str:
    return " ".join(text.replace("\xa0", " ").split())


def _paragraph(el: ElementTree.Element) -> Paragraph:
    style = el.find(f"{_W}pPr/{_W}pStyle")
    name = style.get(f"{_W}val", "") if style is not None else ""
    return Paragraph(name, _clean("".join(_docx_runs(el))))


def _blocks(el: ElementTree.Element) -> Iterator[Paragraph]:
    for child in el:
        if child.tag == f"{_W}p":
            yield _paragraph(child)
        elif child.tag == f"{_W}tbl":
            for row in child.iter(f"{_W}tr"):
                cells = [
                    _clean(" ".join(_paragraph(p).text for p in cell.iter(f"{_W}p")))
                    for cell in row.findall(f"{_W}tc")
                ]
                if any(cells):
                    yield Paragraph("", " | ".join(cells))
        else:  # content controls and other wrappers
            yield from _blocks(child)


def paragraphs(payload: bytes) -> list[Paragraph]:
    """Every non-empty paragraph and table row of the main document, in order."""
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            body = _part(z, "word/document.xml").find(f"{_W}body")
            if body is None:
                raise DocxError("no document body")
            return [p for p in _blocks(body) if p.text]
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as err:
        raise DocxError(f"not a Word file: {err}") from err


def footers(payload: bytes) -> list[str]:
    """The text of each page footer: where Louisiana's register prints its publication date."""
    try:
        with zipfile.ZipFile(io.BytesIO(payload)) as z:
            return [
                _clean(" ".join(_paragraph(p).text for p in _part(z, n).iter(f"{_W}p")))
                for n in sorted(z.namelist())
                if n.startswith("word/footer") and n.endswith(".xml")
            ]
    except (zipfile.BadZipFile, KeyError, ElementTree.ParseError) as err:
        raise DocxError(f"not a Word file: {err}") from err
