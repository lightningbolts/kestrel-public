"""Read an executive order's text from its PDF with pypdf (K-60, K-169).

Wrapped lines are joined into paragraphs. A PDF with less text than MIN_TEXT from a whole file is
a scan: its text is stored as none and the page links the official copy (decision 0071).
"""

from __future__ import annotations

import io
import re

from pypdf import PdfReader

# A line that starts a new paragraph in an order: a clause opener or a numbered item.
_OPENS = re.compile(
    r"^(WHEREAS|NOW,? THEREFORE|IN WITNESS|BY THE GOVERNOR|Signed and sealed|"
    r"\(?[0-9]{1,2}[.)]|\(?[a-zA-Z][.)] |[A-Z][.] )"
)
# Less text than this from a whole PDF means a scanned image with no text layer.
MIN_TEXT = 200


def parse_pdf(body: bytes) -> str | None:
    """The order's text from its PDF, wrapped lines joined into paragraphs. None for a scan."""
    reader = PdfReader(io.BytesIO(body))
    lines: list[str] = []
    for page in reader.pages:
        lines += [" ".join(ln.split()) for ln in (page.extract_text() or "").splitlines()]
        lines.append("")
    paragraphs: list[str] = []
    current: list[str] = []
    for ln in lines:
        if not ln or (current and _OPENS.match(ln)):
            if current:
                paragraphs.append(" ".join(current))
                current = []
            if not ln:
                continue
        current.append(ln)
        if ln.endswith((".", ":", ";")) and len(ln) < 60:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    text = "\n\n".join(paragraphs).strip()
    return text if len(text) >= MIN_TEXT else None
