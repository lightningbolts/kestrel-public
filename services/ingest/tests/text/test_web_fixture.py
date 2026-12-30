"""The web app's bill page test (apps/web/test/version-diff.test.tsx) renders the stored diffs of
HB 1128's three versions from `diffs.json`. This test keeps that file equal to what the worker
computes from the recorded PDFs. To rewrite it after a change to the diff:

    KESTREL_WRITE_FIXTURES=1 uv run pytest services/ingest/tests/text/test_web_fixture.py
"""

from __future__ import annotations

import json
import os
from typing import Any

from kestrel_ingest.text.diff import DIFF_VERSION
from kestrel_ingest.text.fetch import diff_record
from kestrel_ingest.text.pdf_lines import extract

from .conftest import TEXT_FIXTURES, pdf

LABELS = {"1128": "Original Bill", "1128-S": "Substitute Bill", "1128-S2": "Second Substitute"}


def build() -> dict[str, Any]:
    texts = {k: extract(pdf(k)) for k in LABELS}
    lines = {
        k: [(ln.page, ln.line, ln.char_start, ln.char_end) for ln in t.lines]
        for k, t in texts.items()
    }
    keys = list(LABELS)
    diffs = []
    for i, a in enumerate(keys):
        for b in keys[i + 1 :]:
            added, removed, hunks = diff_record(texts[a].text, texts[b].text, lines[a], lines[b])
            diffs.append(
                {"from": a, "to": b, "words_added": added, "words_removed": removed, "hunks": hunks}
            )
    return {
        "diff_version": DIFF_VERSION,
        "versions": [
            {"key": k, "label": label, "page_count": texts[k].page_count}
            for k, label in LABELS.items()
        ],
        "diffs": diffs,
    }


def test_web_fixture_matches_the_worker() -> None:
    path = TEXT_FIXTURES / "diffs.json"
    fresh = build()
    if os.environ.get("KESTREL_WRITE_FIXTURES"):
        path.write_text(json.dumps(fresh, indent=1, ensure_ascii=False) + "\n")
    assert json.loads(path.read_text()) == fresh
