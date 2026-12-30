"""The committee an action, a committee vote, or a hearing names (K-227, decision 0308).

Most sources name a committee only in text. This module reads the name and finds the one stored
committee it fits, and every writer uses it in the transaction that writes the row:

- A referral names the committee it sends the bill to: "REFERRED TO CODES", "Referred to the
  committee on The Judiciary", "Second Reading referred to Rules", "Ref To Com On Rules and
  Operations of the Senate", "Assigned to Executive Committee", "Re-referred to Com. on APPR.",
  "Remitido a Comisión de Calendarios de la Cámara".
- A report is the committee's own act. It is linked to the committee it names ("Reported from
  Finance and Appropriations (21-Y 0-N)", "Appropriations: Favorable"), else to the committee
  the bill was last referred to in the same chamber ("From committee: Do pass.", "Reptd Fav",
  "Bill reported favorably by committee and referred to the committee on House Ways and Means":
  the committee named there is the next one, not the one reporting).
- Committee votes use the voting body first, then reports and earlier referrals when
  unnamed (pipeline.vote_committees, decision 0771).

A name fits a committee by short name, by the name with chamber and filler words dropped
("House Committee on Ways and Means" and "WAYS AND MEANS" are one key, `committee_key`), or, when
neither fits, as an abbreviation ("B. & P.", "REV. & TAX.", "PUB. S.", "APPR"): each abbreviated
word starts the matching word of the committee's name, or a code of three to five capitals
("RLS", "HSG") is its one word with letters left out. The action's chamber is tried first, then
joint committees (no chamber). A committee that sat in the bill's session (seats or a hearing)
wins over one that did not; rosters are loaded for the current session only, so a bill of an
earlier session falls back to the committee of that name on file (decision 0118 required a seat
in the session). Two committees left is no link.

The committee list is read once per run for each (jurisdiction, session), not once per bill
(`committee_scope`, `committees`; K-707, decision 0688).
"""

from __future__ import annotations

import hashlib
import re
import threading
import weakref
from collections import OrderedDict
from collections.abc import Callable, Iterable, Iterator, Sequence
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from kestrel_ingest.pipeline.legislators import committee_key, fold

__all__ = [
    "CommitteeRow",
    "Committees",
    "action_committees",
    "actor_ref",
    "committee_scope",
    "committees",
    "committees_cached",
    "committees_changed",
    "is_report",
    "is_referral",
    "load_committees",
    "load_committees_checked",
    "referral_ref",
    "resolve",
]

REPORT_CLASSES = frozenset(
    {
        "committee-passage",
        "committee-passage-favorable",
        "committee-passage-unfavorable",
        "committee-failure",
    }
)

# What follows one of these is the committee a bill is sent to.
_REFERRAL = re.compile(
    r"(?:\b(?:re-?)?refer(?:red|s|ral)?(?:\s+back)?\s+to\b|\bref\.?\s+to\b|\bre-ref\.?\b"
    r"|\bassigned\s+to\b|\b(?:re-?)?committed\s+to\b|\bremitid[oa]\s+a\b|\breferid[oa]\s+a\b)",
    re.IGNORECASE,
)
# A report that names the committee making it.
_REPORTED_FROM = re.compile(
    r"\breported\s+(?:\w+\s+)?(?:from|by)\s+(?!committee\b)(?:the\s+)?(.+)$", re.IGNORECASE
)
_COLON_REPORT = re.compile(
    r"^(?!from\s+committee)([A-Z][^:]{2,80}):\s*(?:favorable|unfavorable|do pass|reported)",
    re.IGNORECASE,
)
# Where a committee name ends: a sentence end, a note in parentheses, a clause.
_END = re.compile(
    # A period ends the name at the end of the line or before a new sentence, not inside an
    # abbreviation ("Com. on B. & P.", "PUB. S.").
    r"\s*(?:\.\s*$|\.\s+(?=[(\[]|(?-i:[A-Z][a-z]))|[;:(\[]"
    r"|\s+(?:and|with|for)\s+(?:re-?refer|refer|recommend)"
    r"|,\s*(?:referral sheet|as amended|with|on|by)\b|\s+on\s+\d)",
    re.IGNORECASE,
)
# Words in front of the name.
_LEAD = re.compile(
    r"^(?:the\s+)?(?:(?:standing|select|joint)\s+)?(?:com(?:mittees?|ms?|s)?\.?\s*(?:on|for)\s+"
    r"|comisi[oó]n(?:\(es\))?\s+(?:de\s+)?|s/c\s+)?(?:the\s+)?",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class CommitteeRow:
    committee_id: str
    chamber_id: str | None
    name: str
    short_name: str | None
    active: bool
    sat: bool  # seats or a hearing in the session asked about


def _clip(text: str) -> str | None:
    text = _LEAD.sub("", text.strip())
    m = _END.search(text)
    name = (text[: m.start()] if m else text).strip(" .,'\"")
    return name or None


def referral_ref(text: str) -> str | None:
    """The committee a referral sends the bill to, as printed; None when none is named."""
    found = list(_REFERRAL.finditer(text))
    if not found:
        return None
    return _clip(text[found[-1].end() :])  # the last referral in the line is where it went


def actor_ref(text: str) -> str | None:
    """The committee a report line names as the one reporting, or None."""
    m = _COLON_REPORT.match(text.strip())
    if m:
        return _clip(m.group(1))
    m = _REPORTED_FROM.search(text)
    if m:
        return _clip(m.group(1))
    return None


def is_report(classification: Iterable[str]) -> bool:
    return any(c in REPORT_CLASSES for c in classification)


def is_referral(classification: Iterable[str]) -> bool:
    return "referral-committee" in classification


# Joining words, and Puerto Rico's chamber words ("de la Cámara", "del Senado").
_JOINS = frozenset({"and", "y", "de", "la", "del", "camara", "senado"})


def _key(name: str) -> str:
    return " ".join(w for w in committee_key(name).split() if w not in _JOINS)


def _abbreviates(ref: str, name: str) -> bool:
    """'B. & P.' and 'Business and Professions'; 'REV. & TAX.' and 'Revenue and Taxation';
    'RLS' and 'Rules': each abbreviated word starts the committee's word in the same place, or
    a code of capitals is the committee's one word with letters left out."""
    parts = _key(ref).split()
    words = _key(name).split()
    # "RLS", "HSG": a code of three to five capitals may leave letters out of one word.
    short_code = bool(re.fullmatch(r"[A-Z]{3,5}", ref.strip()))
    if not parts or len(parts) != len(words):
        return False
    for p, w in zip(parts, words, strict=True):
        if w.startswith(p):
            continue
        if len(parts) == 1 and short_code and p[0] == w[0] and _subsequence(p, w):
            continue
        return False
    return True


def _subsequence(short: str, word: str) -> bool:
    it = iter(word)
    return all(ch in it for ch in short)


def resolve(
    ref: str | None, committees: Sequence[CommitteeRow], chamber_id: str | None
) -> str | None:
    """The one committee a printed name fits, or None. When `committees` is a cached list
    (`Committees`) and the name fits none of it, the list is read again once for that name,
    so a committee another writer stored since the list was read still resolves."""
    found = _resolve(ref, committees, chamber_id)
    if found is None and isinstance(committees, Committees) and committees.reload_for(ref):
        found = _resolve(ref, committees, chamber_id)
    return found


def _resolve(
    ref: str | None, committees: Sequence[CommitteeRow], chamber_id: str | None
) -> str | None:
    if not ref:
        return None
    key = _key(ref)
    if not key:
        return None
    folded = fold(ref).replace(" ", "")
    fits = [c for c in committees if c.short_name and fold(c.short_name).replace(" ", "") == folded]
    if not fits:
        fits = [c for c in committees if _key(c.name) == key]
    if not fits:
        fits = [c for c in committees if _abbreviates(ref, c.name)]
    # "JHA, FIN", "REV. & TAX. and PUB. S.": a referral to several committees names the first
    # to hear it first. "and" splits only abbreviations, so "Judiciary and Public Safety" never
    # falls back to "Judiciary".
    first = re.split(r",|\s+and\s+" if "." in ref else ",", ref, maxsplit=1)[0]
    if not fits and first.strip() and first != ref:
        return _resolve(first, committees, chamber_id)
    for tier in (
        [c for c in fits if chamber_id and c.chamber_id == chamber_id],
        [c for c in fits if c.chamber_id is None],
        [] if chamber_id else fits,
    ):
        if not tier:
            continue
        best = [c for c in tier if c.sat] or [c for c in tier if c.active] or tier
        ids = {c.committee_id for c in best}
        return ids.pop() if len(ids) == 1 else None
    return None


LOAD_COMMITTEES = """
select c.id::text, c.chamber_id, c.name, c.short_name, c.active,
       exists (select 1 from core.committee_members m
                where m.committee_id = c.id and m.session_id = %s::uuid)
       or exists (select 1 from core.hearings h
                   where h.committee_id = c.id and h.session_id = %s::uuid)
  from core.committees c
 where c.jurisdiction_id = %s and c.parent_id is null
   and starts_with(c.source_key, 'unresolved-vote:') is not true
"""


def load_committees(cur: Any, jurisdiction_id: str, session_id: Any) -> list[CommitteeRow]:
    """The jurisdiction's committees (not subcommittees), each marked when it sat in the
    session."""
    cur.execute(LOAD_COMMITTEES, (str(session_id), str(session_id), jurisdiction_id))
    return [CommitteeRow(*r) for r in cur.fetchall()]


# --- a checked read (K-1050) ---------------------------------------------------------------------
#
# commit_meeting read LOAD_COMMITTEES whole for each scheduled meeting it wrote, every minute in
# some 40 hearing feeds: about 1.15 million reads and 81 million rows in fifteen days.
# `load_committees_checked` keeps the last list read for each (jurisdiction, session) and asks the
# database for a checksum of the same rows (one row); only when it differs is the list read again.
# The checksum covers every column of every row, so the answer is the list a fresh read gives at
# that moment, whoever wrote what since (only the row order may differ; `resolve` does not depend
# on it). It is computed in Python from the rows kept, so rows and checksum always agree.

# Each value as '<length>:<text>' ('-' for null, 'true'/'false' for a boolean), the rows in id
# order (bytewise) joined by ','. `_checksum` builds the same string.
LOAD_COMMITTEES_SUM = f"""
select md5(coalesce(string_agg(
         coalesce(length(r.id) || ':' || r.id, '-')
         || coalesce(length(r.chamber_id) || ':' || r.chamber_id, '-')
         || coalesce(length(r.name) || ':' || r.name, '-')
         || coalesce(length(r.short_name) || ':' || r.short_name, '-')
         || coalesce(length(r.active::text) || ':' || r.active::text, '-')
         || coalesce(length(r.sat::text) || ':' || r.sat::text, '-'),
         ',' order by r.id collate "C"), ''))
  from ({LOAD_COMMITTEES}) as r (id, chamber_id, name, short_name, active, sat)
"""

_CHECKED_MAX = 512
_CHECKED: OrderedDict[tuple[str, str], tuple[str, list[CommitteeRow]]] = OrderedDict()


def _checksum(rows: Iterable[CommitteeRow]) -> str:
    def value(v: Any) -> str:
        if v is None:
            return "-"
        text = ("true" if v else "false") if isinstance(v, bool) else str(v)
        return f"{len(text)}:{text}"

    joined = ",".join(
        "".join(
            value(v) for v in (r.committee_id, r.chamber_id, r.name, r.short_name, r.active, r.sat)
        )
        for r in sorted(rows, key=lambda r: r.committee_id.encode())
    )
    return hashlib.md5(joined.encode()).hexdigest()  # noqa: S324 - a change check, not security


def load_committees_checked(cur: Any, jurisdiction_id: str, session_id: Any) -> list[CommitteeRow]:
    """`load_committees`, sent whole only when its rows changed since this process last read
    them (above)."""
    key = (jurisdiction_id, str(session_id))
    with _LOCK:
        held = _CHECKED.get(key)
    if held is not None:
        cur.execute(LOAD_COMMITTEES_SUM, (str(session_id), str(session_id), jurisdiction_id))
        if cur.fetchone()[0] == held[0]:
            return list(held[1])
    rows = load_committees(cur, jurisdiction_id, session_id)
    with _LOCK:
        _CHECKED[key] = (_checksum(rows), list(rows))
        _CHECKED.move_to_end(key)
        while len(_CHECKED) > _CHECKED_MAX:
            _CHECKED.popitem(last=False)
    return rows


# --- the run's committee lists (K-707, decision 0688) ------------------------------------------
#
# LOAD_COMMITTEES ran once per bill: 724,780 calls and 53.7 million rows on production in eleven
# days, for lists that change a few times a session. Inside `committee_scope` (the committer
# opens one for each bill it writes), `committees` reads a (jurisdiction, session) list once per
# run and connection and hands the same rows to every later bill of the run. It is read again:
#
# * after this process writes a committee, a seat, or a hearing of the jurisdiction
#   (`committees_changed`, called by every such write in pipeline.commit). Until the writing
#   transaction has ended, the jurisdiction's lists are read for one bill at a time and never
#   kept for the run, so a rolled-back write never leaves a committee in the cache. The
#   transaction counts as ended when a later scope starts on a connection with none open;
# * when a printed name fits no committee on the list (`resolve`): the list is read once more
#   for that name, so a committee another process stored during the run still resolves. A name
#   that still fits none is not read again for the rest of the run;
# * by the next run: a run's lists are dropped with its connection, or when it is one of more
#   than `_KEEP_RUNS` runs on the connection.
#
# A seat or hearing another process writes during the run (which can change which of two
# same-named committees wins) is seen from the next run, or the next read again above.

_KEEP_RUNS = 4


@dataclass
class _Entry:
    rows: list[CommitteeRow]
    tried: set[str] = field(default_factory=set)  # names that already caused a read again


@dataclass
class _Scope:
    entries: dict[tuple[str, str], _Entry]  # the run's lists, kept across its bills
    local: dict[tuple[str, str], _Entry] = field(default_factory=dict)  # this bill's only


_LOCK = threading.Lock()
# connection -> run id -> (jurisdiction, session) -> list. Weak, so a closed connection's lists
# go with it, and two databases (a test's scratch copies) never share one.
_RUNS: weakref.WeakKeyDictionary[Any, OrderedDict[Any, dict[tuple[str, str], _Entry]]] = (
    weakref.WeakKeyDictionary()
)
_SCOPE: ContextVar[_Scope | None] = ContextVar("committee_scope", default=None)
# Jurisdictions ("*" for all) whose committees, seats, or hearings this thread wrote in a
# transaction that may not have ended yet.
_THREAD = threading.local()


def _dirty() -> set[str]:
    found: set[str] | None = getattr(_THREAD, "dirty", None)
    if found is None:
        found = _THREAD.dirty = set()
    return found


@contextmanager
def committee_scope(conn: Any, run_id: Any) -> Iterator[None]:
    """Share the committee lists `committees` reads among the bills of one run on `conn`. A
    scope inside another keeps the outer one."""
    if _SCOPE.get() is not None:
        yield
        return
    with _LOCK:
        runs: OrderedDict[Any, dict[tuple[str, str], _Entry]]
        try:
            runs = _RUNS.setdefault(conn, OrderedDict())
        except TypeError:  # a connection that takes no weak reference: no sharing
            runs = OrderedDict()
        entries = runs.pop(run_id, None) or {}
        runs[run_id] = entries
        while len(runs) > _KEEP_RUNS:
            runs.popitem(last=False)
    if not getattr(conn, "_in_transaction", True):
        # Every write this thread made before now was committed or rolled back.
        _dirty().clear()
    token = _SCOPE.set(_Scope(entries))
    try:
        yield
    finally:
        _SCOPE.reset(token)


def committees_changed(jurisdiction_id: str | None = None) -> None:
    """Called after a write to core.committees, core.committee_members, or core.hearings of
    this jurisdiction (None: of any, or not known). Drops its cached lists everywhere in this
    process, and keeps it from being cached until the writing transaction has ended."""
    _dirty().add(jurisdiction_id or "*")
    scope = _SCOPE.get()
    with _LOCK:
        maps = [entries for runs in list(_RUNS.values()) for entries in runs.values()]
        if scope is not None:
            maps.extend((scope.entries, scope.local))
        for entries in maps:
            for key in [k for k in entries if jurisdiction_id is None or k[0] == jurisdiction_id]:
                entries.pop(key, None)


def _held(jurisdiction_id: str) -> bool:
    dirty = _dirty()
    return "*" in dirty or jurisdiction_id in dirty


def committees_cached(jurisdiction_id: str, session_id: Any) -> bool:
    """True when `committees` would answer from the run's lists without a read."""
    scope = _SCOPE.get()
    if scope is None:
        return False
    key = (jurisdiction_id, str(session_id))
    if _held(jurisdiction_id):
        return key in scope.local
    with _LOCK:
        return key in scope.entries


def committees(cur: Any, jurisdiction_id: str, session_id: Any) -> list[CommitteeRow]:
    """`load_committees`, read once per run inside `committee_scope` (see above); outside one,
    checked every time and sent whole only when it changed (`load_committees_checked`)."""
    scope = _SCOPE.get()
    if scope is None:
        return load_committees_checked(cur, jurisdiction_id, session_id)
    key = (jurisdiction_id, str(session_id))
    held = _held(jurisdiction_id)
    with _LOCK:
        entry = (scope.local if held else scope.entries).get(key)
    if entry is None:
        entry = _Entry(load_committees(cur, jurisdiction_id, session_id))
        with _LOCK:
            (scope.local if held else scope.entries)[key] = entry

    def reload() -> list[CommitteeRow]:
        return load_committees(cur, jurisdiction_id, session_id)

    return Committees(entry, reload)


class Committees(list[CommitteeRow]):
    """A cached committee list that `resolve` may read again once for a name it does not fit."""

    def __init__(self, entry: _Entry, reload: Callable[[], list[CommitteeRow]]) -> None:
        super().__init__(entry.rows)
        self._entry = entry
        self._reload = reload

    def reload_for(self, ref: str | None) -> bool:
        """Read the list again for a name that fit none of it, once per name and run. True
        when the list changed (so the name is worth trying again)."""
        if not ref or ref in self._entry.tried:
            return False
        self._entry.tried.add(ref)
        rows = self._reload()
        if rows == list(self):
            return False
        self._entry.rows = rows
        self[:] = rows
        return True


def action_committees(
    actions: Sequence[tuple[str | None, str, Sequence[str], str | None]],
    committees: Sequence[CommitteeRow],
) -> list[str | None]:
    """For one bill's actions in order, each as (chamber, description, classification, the
    committee the source named or None), the committee each action is linked to, or None.
    A committee the source named wins. Else a report takes the committee it names, else the
    committee of the last referral in its chamber, and a referral the committee it names."""
    last: dict[str | None, str] = {}
    out: list[str | None] = []
    for chamber, text, classes, given in actions:
        committee = given
        if committee is None and is_report(classes):
            committee = resolve(actor_ref(text), committees, chamber) or last.get(chamber)
        elif committee is None and is_referral(classes):
            committee = resolve(referral_ref(text), committees, chamber)
        if committee is not None and is_referral(classes) and not is_report(classes):
            last[chamber] = committee
        elif is_referral(classes) and is_report(classes):
            # "Do pass and re-refer to Com. on APPR.": reported by one, sent to the next.
            nxt = resolve(referral_ref(text), committees, chamber)
            if nxt is not None:
                last[chamber] = nxt
        out.append(committee)
    return out
