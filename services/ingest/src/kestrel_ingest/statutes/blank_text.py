"""Refuse to call a load of a code good when much of it came out blank (K-1191).

The first loads of Louisiana and Nevada stored about 38,000 sections with a heading and no text,
and ended as successes. A repealed or reserved section often has no text of its own, and its
heading says so, so only a blank section whose heading does not say so counts.
"""

from __future__ import annotations

import re

from kestrel_ingest.statutes.wa_rcw import Section

_ENOUGH = 20
# On 2026-12-27, Louisiana had 25%, Nevada 38% and West Virginia 3%. A sound load had under 1%.
_SHARE = 0.02
_SAYS_WHY = re.compile(
    r"repeal|reserved|expired|omitted|blank|redesignated|renumber|transferred|recompiled"
    r"|superseded|replaced|terminated|deleted|null|unassigned|void|obsolete|inoperative|vacant"
    r"|not codified|there is no",
    re.I,
)


def is_blank(section: Section) -> bool:
    """Whether a section has no text and its heading does not say why."""
    return not section.body.strip() and not _SAYS_WHY.search(section.title or "")


def too_many_blank(blank: int, read: int) -> bool:
    """Whether a load read this many sections and left too many of them without text."""
    return blank >= _ENOUGH and blank > read * _SHARE
