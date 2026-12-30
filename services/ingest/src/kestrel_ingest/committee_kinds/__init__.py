"""One committee kind classifier for every jurisdiction (K-171, decision 0264).

`core.committees.kind` is 'rules', 'fiscal', 'policy', or 'other', read from the committee's
name. The seat chart colors each member by the highest kind among their seats this session
(KIND_SQL in apps/web/lib/data/votePage.ts), so the same name must give the same kind in every
state.

- rules: a Rules committee ('Rules', 'Rules and Administration', 'Rules and Executive
  Appointments'), but not one that reviews agency regulations ('Administrative Rules Review').
- fiscal: Appropriations, Ways and Means, Finance, Budget, Revenue, Taxation, Fiscal Review,
  and the like. 'Financial Services' and 'Campaign Finance' are policy.
- other: a body that hears no bills (a task force, commission, council, caucus, or board).
- policy: everything else.

A subcommittee takes its parent's kind: an Appropriations subcommittee is fiscal.

Washington keeps its own table (wa.json, by WSLWS acronym), because its cutoff calendar treats
Transportation and Capital Budget as fiscal; `kind_for` returns the adapter's kind there.
"""

from __future__ import annotations

import re
from typing import Literal

from kestrel_ingest.identity import WA

Kind = Literal["policy", "fiscal", "rules", "other"]

# Jurisdictions whose adapter sets the kind from a source table, not the name.
OWN_TABLE = frozenset({WA})

_NOT_RULES = re.compile(r"\badministrative rules?\b|\brules review\b|\bjoint rules\b")
_RULES = re.compile(r"\brules\b")
_NOT_FISCAL = re.compile(
    r"\bcampaign finance\b|\bschool finance\b|\bfinance authority\b|\bmortgage finance\b"
)
_FISCAL = re.compile(
    r"\bappropriations?\b|\bways and means\b|\bfinance\b|\bbudget\b|\brevenues?\b"
    r"|\btax(?:es|ation)?\b|\bfiscal\b|\bestimates\b"
)
_OTHER = re.compile(
    r"\btask force\b|\bcommission\b|\bcouncil\b|\bcaucus\b|\bboard\b|\bsister state\b"
)


def _norm(name: str) -> str:
    text = name.lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def classify(name: str, parent_kind: str | None = None) -> Kind:
    """The kind of a committee named `name`. A subcommittee passes its parent's kind."""
    if parent_kind in ("policy", "fiscal", "rules", "other"):
        return parent_kind  # type: ignore[return-value]
    text = _norm(name)
    if _RULES.search(text) and not _NOT_RULES.search(text):
        return "rules"
    if _FISCAL.search(_NOT_FISCAL.sub(" ", text)):
        return "fiscal"
    # DC names its committees 'Council Health', 'Council Housing': those hear bills.
    if _OTHER.search(text) and not text.startswith("council "):
        return "other"
    return "policy"


def kind_for(jurisdiction_id: str, name: str, given: str, parent_kind: str | None = None) -> str:
    """The kind to store: the adapter's own (`given`) where the jurisdiction keeps a table,
    else the shared classifier."""
    if jurisdiction_id in OWN_TABLE:
        return given
    return classify(name, parent_kind)


def match_name(name: str) -> str:
    """A committee name reduced for matching one source's committee to another's: lower case,
    '&' as 'and', punctuation dropped, and a leading 'committee on' or a trailing 'committee'
    removed. 'Agriculture, Land Use, Natural Resources, and Water' and 'Agriculture, Land Use,
    Natural Resources and Water' match."""
    text = _norm(name)
    text = re.sub(r"^(?:house |senate |joint )?committee (?:on |of )?(?:the )?", "", text)
    text = re.sub(r" committee$", "", text)
    return " ".join(re.sub(r"\band\b", " ", text).split())
