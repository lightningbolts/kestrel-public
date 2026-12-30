"""Refuse law text that a source cut short (K-1190).

The D.C. Code's chapter JSON cuts every paragraph at about 80 characters. It loaded without an
error, and Kestrel showed cut sentences as the law for three weeks. Cut text has two marks at
once: no line is long, and most sections stop in the middle of a sentence. A code with hard line
breaks (Wyoming) has only the first, and a code stored without its final period (Wisconsin) has
only the second, so both must hold.
"""

from __future__ import annotations

from collections.abc import Sequence

from kestrel_ingest.statutes.wa_rcw import Section

# On 2026-12-27, 96% of the cut D.C. sections ended mid-sentence, against 1% of Wyoming's.
_LONGEST_CUT_LINE = 200
_ENDING_LONG = 60  # a shorter last line may be a table cell or a list entry
_ENOUGH = 20
_SHARE = 0.5
_ENDINGS = ".;:!?)]\"'”’*"


def looks_cut(sections: Sequence[Section]) -> bool:
    """Whether this batch of sections reads as text cut at a fixed length."""
    endings = 0
    open_endings = 0
    for section in sections:
        lines = [line.rstrip() for line in section.body.splitlines() if line.strip()]
        if any(len(line) > _LONGEST_CUT_LINE for line in lines):
            return False
        if lines and len(lines[-1]) > _ENDING_LONG:
            endings += 1
            open_endings += lines[-1][-1] not in _ENDINGS
    return endings >= _ENOUGH and open_endings / endings > _SHARE
