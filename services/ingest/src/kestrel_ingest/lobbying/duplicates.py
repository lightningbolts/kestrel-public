"""List the organizations that are likely one, by a strict rule, for a person to read (K-1034,
decision 0905).

    python -m kestrel_ingest.lobbying.duplicates list --out duplicates.csv

It reads only, in one read-only transaction, and merges nothing: the organizations it lists stay
separate on the site. It writes the pairs to `--out`, what the rule matched but left out to
`<out>-left-out.csv`, and the groups that would move a place's total if they were ever joined, with
the figures, to `<out>-totals-move.csv`. Nothing runs it by itself.

Two names (`core.orgs.normalized_name`) match only when they differ by small words alone, by one
added word that is exactly the other name's initials, or by spaces alone. A score is never proof.
`block` then refuses a pair whose numbers, chapter, place or "on behalf of" part differ.
"""

from __future__ import annotations

import argparse
import csv
import re
import sys
import time
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field
from datetime import datetime
from functools import cache
from itertools import combinations
from pathlib import Path
from typing import Any

from kestrel_ingest.backfill.seed import US
from kestrel_ingest.lobbying.orgs import _PAREN, _TRAILER
from kestrel_ingest.orgs import _ALSO_KNOWN, _NON_WORD

# --- the rule: names ----------------------------------------------------------------------------

SMALL = frozenset(
    "and of the for in inc llc co company corp corporation ltd".split()
)  # joining words, and company suffixes standing anywhere
SMALL_WORDS, INITIALS, SPACING = "small words", "initials added", "spacing"
MIN_INITIALS = 3
MIN_SPACING_WORDS = 3  # 'UC Health' and 'UCHealth' are two health systems

STATES = {
    "al": "alabama", "ak": "alaska", "az": "arizona", "ar": "arkansas", "ca": "california",
    "co": "colorado", "ct": "connecticut", "de": "delaware", "dc": "district of columbia",
    "fl": "florida", "ga": "georgia", "hi": "hawaii", "id": "idaho", "il": "illinois",
    "in": "indiana", "ia": "iowa", "ks": "kansas", "ky": "kentucky", "la": "louisiana",
    "me": "maine", "md": "maryland", "ma": "massachusetts", "mi": "michigan", "mn": "minnesota",
    "ms": "mississippi", "mo": "missouri", "mt": "montana", "ne": "nebraska", "nv": "nevada",
    "nh": "new hampshire", "nj": "new jersey", "nm": "new mexico", "ny": "new york",
    "nc": "north carolina", "nd": "north dakota", "oh": "ohio", "ok": "oklahoma", "or": "oregon",
    "pa": "pennsylvania", "ri": "rhode island", "sc": "south carolina", "sd": "south dakota",
    "tn": "tennessee", "tx": "texas", "ut": "utah", "vt": "vermont", "va": "virginia",
    "wa": "washington", "wv": "west virginia", "wi": "wisconsin", "wy": "wyoming",
    "pr": "puerto rico", "gu": "guam", "vi": "virgin islands", "as": "american samoa",
    "mp": "northern mariana islands",
}  # fmt: skip
# 'in' and 'co' are small words too. Filed so, either may be the state, and a doubt blocks: after a
# comma, a bracket or 'of', as the first word, in capitals anywhere ('& CO' and 'CO-OP' are none),
# or 'in' as the last word.
_FILED_STATE = (
    re.compile(r"[,(]\s*(IN|CO)\b"),
    re.compile(r"(?:^\W*|[,(]\s*|\bof\s+)(in|co)\b(?![.-])", re.IGNORECASE),
    re.compile(r"(?<!& )(?<!AND )\b(IN|CO)\b(?![.-])"),
    re.compile(r"\b(in)\W*$", re.IGNORECASE),
)
_ENDING = re.compile(r"\b(?:and )?(?:inc|llc|co|company|corp|corporation|ltd)\b")
_BEHALF = re.compile(r"\bon behalf\b|\bo/?b/?o\b", re.IGNORECASE)
# What names one of several numbered or lettered bodies: 'Local 12', 'chapter B', 'no 1a'.
_NUMBERED = frozenset({"no", "number", "chapter", "local", "district"})


@cache
def places() -> tuple[frozenset[str], int]:
    """Every state, its abbreviation, county and incorporated city, as normalized names, and the
    most words one has. Counties and cities: Census Bureau, 2024 Gazetteer (public domain)."""
    text = (Path(__file__).parent / "us_places.txt").read_text(encoding="utf-8")
    names = set(text.split("\n")) - {""}
    names |= set(STATES.values()) | (set(STATES) - SMALL)
    return frozenset(names), max(len(n.split()) for n in names)


@dataclass(frozen=True)
class Org:
    id: str
    name: str  # as filed
    norm: str
    pdc: str | None = None
    created: datetime | None = None

    @property
    def words(self) -> list[str]:
        return self.norm.split()


def core(norm: str) -> tuple[str, ...]:
    return tuple(w for w in norm.split() if w not in SMALL)


def initials(norm: str) -> str:
    """'texas alliance for child and family services' -> 'tacfs'; '' for fewer than three."""
    found = "".join(w[0] for w in core(norm))
    return found if len(found) >= MIN_INITIALS and found.isalpha() else ""


def without_initials(norm: str) -> list[str]:
    """The names `norm` would be with its first or last word added as that name's initials."""
    first, _, after = norm.partition(" ")
    before, _, last = norm.rpartition(" ")
    return [rest for extra, rest in ((first, after), (last, before))
            if rest and extra == initials(rest)]  # fmt: skip


def match(a: Org, b: Org) -> str | None:
    """The rule that makes two names one, or None."""
    if core(a.norm) and core(a.norm) == core(b.norm):
        return SMALL_WORDS
    if b.norm in without_initials(a.norm) or a.norm in without_initials(b.norm):
        return INITIALS
    if min(len(a.words), len(b.words)) >= MIN_SPACING_WORDS and a.norm.replace(
        " ", ""
    ) == b.norm.replace(" ", ""):
        return SPACING
    return None


def _numbers(text: str) -> list[int]:
    return [int(n) for n in re.findall(r"[0-9]+", text)]


def _numbered(norm: str) -> list[str]:
    """The number and letter of each numbered body: 'chapter no 1 a' and 'chapter 1a' -> ['1a']."""
    out: list[str] = []
    after = False  # the last word was 'no', 'chapter', 'local', 'district', or part of a number
    open_ = False  # it was part of a number
    for w in norm.split():
        has_digit = any(c.isdigit() for c in w)
        if has_digit or (after and len(w) == 1):
            if open_:
                out[-1] += w
            else:
                out.append(w.lstrip("0") or w)  # a whole number: '011' is 11
            after = open_ = True
        else:
            after, open_ = w in _NUMBERED, False
    return out


def place_names(org: Org) -> set[str]:
    """The places in the name as filed, before normalizing drops 'PA' or 'NV' as a company suffix
    or a note as no part of the name, and in the normalized name."""
    known, longest = places()
    filed = _NON_WORD.sub(" ", re.sub("[.'’]", "", org.name.lower())).split()
    found = {
        " ".join(words[i : i + n])
        for words in (filed, org.words)
        for n in range(1, longest + 1)
        for i in range(len(words) - n + 1)
        if " ".join(words[i : i + n]) in known
    }
    return found | {m.lower() for p in _FILED_STATE for m in p.findall(org.name)}


def block(a: Org, b: Org) -> str | None:
    """Why two names are not certainly one, whichever rule matched, or None."""
    if _numbers(a.norm) != _numbers(b.norm) or _numbers(a.name) != _numbers(b.name):
        return "different numbers"
    if _numbered(a.norm) != _numbered(b.norm):
        return "different chapter, local or district"
    only = place_names(a) ^ place_names(b)
    if only:
        return f"a place in only one name: {', '.join(sorted(only))}"
    if bool(_BEHALF.search(a.name) or _BEHALF.search(a.norm)) != bool(
        _BEHALF.search(b.name) or _BEHALF.search(b.norm)
    ):
        return "'on behalf of' in only one name"
    return None


def fullness(name: str) -> tuple[int, int, bool]:
    """More words, then more letters, then not all capitals. A note that is no part of the name
    ('formerly ...', 'contracted through ...') counts for nothing."""
    text = _TRAILER.sub("", _ALSO_KNOWN.sub("", _PAREN.sub(" ", name)))
    words = [w for w in text.split() if any(c.isalnum() for c in w)]
    return len(words), sum(c.isalpha() for c in text), text != text.upper()


# --- the listing --------------------------------------------------------------------------------

ORGS_SQL = (
    "select id::text, name, normalized_name, pdc_filer_id, created_at from core.orgs"
    " where merged_into is null"
)
REPORTS_SQL = (
    "select p.org_id::text, p.jurisdiction_id, sum(p.reports)::int from core.lobby_org_periods p"
    " where p.org_id = any(%s::uuid[]) group by 1, 2"
)
# The pairs a reviewer decided: every row but an open one.
REVIEWED_SQL = (
    "select normalized_name, candidate_org_id::text from core.org_match_queue"
    " where normalized_name = any(%s) and candidate_org_id is not null and status <> 'open'"
)
# Each organization and all merged into it before, at any depth: whose family, its link, its PDC id.
FAMILY_SQL = """
with recursive f(id, lead, into_, pdc, depth) as (
  select id, id, merged_into, pdc_filer_id, 0 from core.orgs where id = any(%s::uuid[])
  union all
  select o.id, f.lead, o.merged_into, o.pdc_filer_id, f.depth + 1
  from f join core.orgs o on o.merged_into = f.id where f.depth < 20)
select id::text, lead::text, into_::text, pdc from f order by id
"""
# What joining each group would do to the federal totals (rollups.FED_BASE and FED_TOTALS: the same
# rule, over the filings that name a member as client or registrant, before and after). A state's
# total adds up report rows and never reads their organization, so joining two can move none.
MOVES_SQL = """
with fam as materialized (
  select * from unnest(%s::uuid[], %s::uuid[], %s::int[]) x(id, lead, grp)),
cl as materialized (
  select c.id, f.lead, f.grp
  from fam f join core.lda_clients c on c.org_id = f.id),
rg as materialized (
  select r.id, f.lead, f.grp from fam f join core.lda_registrants r on r.org_id = f.id),
named as (
  select f.filing_uuid from cl join core.lda_filings f on f.client_id = cl.id
  union
  select f.filing_uuid from rg join core.lda_filings f on f.registrant_id = rg.id),
l as (
  select distinct on (f.registrant_id, f.client_id, f.filing_year, f.filing_period)
    f.registrant_id, f.client_id, f.period_start as ps, f.income, f.expenses, f.no_activity
  from named n join core.lda_filings f on f.filing_uuid = n.filing_uuid
  where f.kind <> 'registration'
  order by f.registrant_id, f.client_id, f.filing_year, f.filing_period,
           f.posted_at desc, f.filing_uuid desc),
u as materialized (
  select v.merged, l.ps, l.income, l.expenses, l.no_activity, cl.grp,
         case when v.merged then cl.grp::text else cl.lead::text end as client,
         case when v.merged then rg.grp::text else rg.lead::text end as firm,
         -- Null, as in FED_BASE, when the registrant has no organization and the client has one.
         coalesce(c.self_select, false) or (c.org_id is not null and case
           when r.org_id is null then null when cl.id is null or rg.id is null then false
           when v.merged then cl.grp = rg.grp else cl.lead = rg.lead end) as self_filed
  from l join core.lda_clients c on c.id = l.client_id
  join core.lda_registrants r on r.id = l.registrant_id
  left join cl on cl.id = l.client_id
  left join rg on rg.id = l.registrant_id
  cross join (values (false), (true)) v(merged)),
firms as (
  select distinct merged, firm, ps from u
  where not self_filed and firm is not null and coalesce(income, 0) > 0),
spend as (
  select u.merged, u.grp, u.client, u.ps,
         coalesce(sum(u.expenses) filter (where u.self_filed and not u.no_activity),
                  sum(u.income) filter (where not u.self_filed and f.firm is null)) as spend
  from u left join firms f on f.merged = u.merged and f.firm = u.client and f.ps = u.ps
  where u.grp is not null group by 1, 2, 3, 4),
t as (
  select grp, ps, sum(spend) filter (where not merged) as before,
         sum(spend) filter (where merged) as after
  from spend group by 1, 2)
select t.grp, t.ps::text, t.before, t.after, p.spend,
       coalesce(p.spend, 0) + coalesce(t.after, 0) - coalesce(t.before, 0)
from t left join core.lobby_jurisdiction_periods p
  on p.jurisdiction_id = %s and p.period_start = t.ps
where coalesce(t.before, 0) <> coalesce(t.after, 0)
   or (t.before is distinct from t.after and coalesce(p.spend, 0) = 0) order by 1, 2
"""


@dataclass(frozen=True)
class Pair:
    a: Org
    b: Org
    rule: str

    @property
    def key(self) -> frozenset[str]:
        return frozenset((self.a.id, self.b.id))


@dataclass
class Group:
    number: int
    orgs: list[Org]
    pairs: list[Pair]
    survivor: Org
    shown: str
    moves: list[tuple[Any, ...]] = field(default_factory=list)

    @property
    def merged(self) -> list[Org]:
        return [o for o in self.orgs if o.id != self.survivor.id]


@dataclass
class Listing:
    orgs: int = 0
    groups: list[Group] = field(default_factory=list)
    moving: list[Group] = field(default_factory=list)  # a place's total would move
    left_out: list[tuple[Pair, str]] = field(default_factory=list)
    reports: dict[str, dict[str, int]] = field(default_factory=dict)  # org -> place -> reports
    places: dict[str, str] = field(default_factory=dict)  # jurisdiction id -> its short key

    def shared(self, pair: Pair) -> list[str]:
        both = self.reports.get(pair.a.id, {}).keys() & self.reports.get(pair.b.id, {}).keys()
        return sorted(both, key=lambda j: self.places.get(j, j))


def candidates(orgs: Iterable[Org]) -> Iterator[Pair]:
    """Every pair the rule matches, each once, in one pass: each name is looked up, never
    compared with every other."""
    by_norm: dict[str, Org] = {}
    by_core: dict[tuple[str, ...], list[Org]] = defaultdict(list)
    by_letters: dict[str, list[Org]] = defaultdict(list)
    seen: set[frozenset[str]] = set()
    for o in orgs:
        by_norm[o.norm] = o
        if key := core(o.norm):
            by_core[key].append(o)
        if len(o.words) >= MIN_SPACING_WORDS:
            by_letters[o.norm.replace(" ", "")].append(o)

    def once(a: Org, b: Org) -> Iterator[Pair]:
        a, b = sorted((a, b), key=lambda o: o.id)
        rule = match(a, b)
        if a.id != b.id and rule and frozenset((a.id, b.id)) not in seen:
            seen.add(frozenset((a.id, b.id)))
            yield Pair(a, b, rule)

    for bucket in (*by_core.values(), *by_letters.values()):
        for a, b in combinations(bucket, 2):
            yield from once(a, b)
    for o in by_norm.values():
        for rest in without_initials(o.norm):
            if rest in by_norm:
                yield from once(o, by_norm[rest])


def _components(pairs: Iterable[Pair]) -> list[list[Pair]]:
    lead: dict[str, str] = {}

    def find(x: str) -> str:
        while lead.setdefault(x, x) != x:
            x = lead[x]
        return x

    pairs = list(pairs)
    for p in pairs:
        lead[find(p.a.id)] = find(p.b.id)
    out: dict[str, list[Pair]] = defaultdict(list)
    for p in pairs:
        out[find(p.a.id)].append(p)
    return list(out.values())


def _members(pairs: Iterable[Pair]) -> list[Org]:
    return sorted({o.id: o for p in pairs for o in (p.a, p.b)}.values(), key=lambda o: o.id)


def _complete(pairs: list[Pair]) -> bool:
    n = len(_members(pairs))
    return len(pairs) == n * (n - 1) // 2


def find(conn: Any) -> Listing:
    """Everything `list` writes, read only."""
    cur = conn.cursor()
    out = Listing()
    cur.execute(ORGS_SQL)
    orgs = [Org(*row) for row in cur.fetchall()]
    out.orgs = len(orgs)
    matched = list(candidates(orgs))
    del orgs
    members = _members(matched)
    ids = [o.id for o in members]
    cur.execute(REPORTS_SQL, (ids,))
    for org, place, n in cur.fetchall():
        out.reports.setdefault(str(org), {})[str(place)] = int(n)
    cur.execute(
        "select id, abbr from core.jurisdictions"
        " where kind in ('federal', 'state', 'territory', 'district')"
    )
    out.places = {str(j): str(abbr) for j, abbr in cur.fetchall()}
    by_norm = {o.norm: o.id for o in members}
    cur.execute(REVIEWED_SQL, (list(by_norm),))
    reviewed = {frozenset((by_norm[str(norm)], str(other))) for norm, other in cur.fetchall()}
    cur.execute(FAMILY_SQL, (ids,))
    family = [tuple(r) for r in cur.fetchall()]
    pdcs: dict[str, set[str]] = defaultdict(set)
    for _, lead, _, pdc in family:
        pdcs[lead] |= {pdc} if pdc else set()

    kept: list[Pair] = []
    for p in matched:
        why = block(p.a, p.b)
        if why:
            out.left_out.append((p, why))
        else:
            kept.append(p)
    number = 0
    for whole in _components(kept):
        if not _complete(whole):
            out.left_out += [(p, "it matches several names that do not all match") for p in whole]
            continue
        if not all(out.shared(p) for p in whole):
            for p in whole:
                why = "not every pair of its group reports in one place"
                out.left_out.append((p, why if out.shared(p) else "no place where both report"))
        elif len(set().union(*(pdcs[o.id] for o in _members(whole)))) > 1:
            out.left_out += [(p, "both carry a PDC id") for p in whole]
        elif any(p.key in reviewed for p in whole):
            out.left_out += [(p, "a reviewer already decided this pair") for p in whole]
        else:
            number += 1
            out.groups.append(_group(number, whole, out.reports))

    by_number = {g.number: g for g in out.groups}
    group = {o.id: g.number for g in out.groups for o in g.orgs}
    kin = [(i, lead, group[lead]) for i, lead, *_ in family if lead in group]
    cur.execute(MOVES_SQL, (*([k[n] for k in kin] for n in range(3)), US))
    for grp, *figures in cur.fetchall():
        by_number[int(grp)].moves.append(tuple(figures))
    out.moving = [g for g in out.groups if g.moves]
    out.groups = [g for g in out.groups if not g.moves]
    return out


def _group(number: int, pairs: list[Pair], reports: dict[str, dict[str, int]]) -> Group:
    orgs = _members(pairs)
    # Most reports, then the older row.
    survivor = min(
        orgs, key=lambda o: (-sum(reports.get(o.id, {}).values()), str(o.created or ""), o.id)
    )
    fullest = max(fullness(o.name) for o in orgs)
    named = [o for o in orgs if fullness(o.name) == fullest]
    shown = survivor if survivor in named else named[0]
    return Group(number, orgs, pairs, survivor, shown.name)


# --- the files ----------------------------------------------------------------------------------

COLUMNS = ("group", "id_a", "name_a", "pdc_a", "id_b", "name_b", "pdc_b",
           "survivor_id", "survivor_name", "shown_name", "rule", "company_ending_only",
           "shared_places", "reports_there_a", "reports_in_all_a", "reports_there_b",
           "reports_in_all_b", "totals_move")  # fmt: skip


def _ending_only(p: Pair) -> bool:
    """'Acme Growers' and 'Acme Company Growers' can be two companies."""
    a, b = (" ".join(_ENDING.sub(" ", o.norm).split()) for o in (p.a, p.b))
    return a == b


def _row(found: Listing, g: Group, p: Pair) -> dict[str, str]:
    shared = found.shared(p)
    row = {
        "group": str(g.number), "survivor_id": g.survivor.id,
        "survivor_name": g.survivor.name, "shown_name": g.shown, "rule": p.rule,
        "company_ending_only": "yes" if _ending_only(p) else "",
        "shared_places": ", ".join(found.places.get(j, j) for j in shared),
        "totals_move": "yes" if g.moves else "no",
    }  # fmt: skip
    for side, o in (("a", p.a), ("b", p.b)):
        per = found.reports.get(o.id, {})
        row |= {f"id_{side}": o.id, f"name_{side}": o.name, f"pdc_{side}": o.pdc or ""}
        row[f"reports_there_{side}"] = ", ".join(f"{found.places.get(j, j)} {per[j]}"
                                                 for j in shared)  # fmt: skip
        row[f"reports_in_all_{side}"] = str(sum(per.values()))
    return row


def _order(g: Group) -> tuple[bool, str]:
    """The pairs that differ by a company ending alone first, together; then by name."""
    return not any(map(_ending_only, g.pairs)), g.orgs[0].norm


def _write(path: Path, columns: tuple[str, ...], rows: Iterable[dict[str, str]]) -> None:
    with path.open("w", newline="", encoding="utf-8") as f:
        out = csv.DictWriter(f, columns)
        out.writeheader()
        out.writerows(rows)


def write_files(found: Listing, out: Path) -> tuple[Path, Path]:
    left, moving = (
        out.with_name(f"{out.stem}-{what}{out.suffix}") for what in ("left-out", "totals-move")
    )
    listed = sorted(found.groups, key=_order)
    _write(out, COLUMNS, (_row(found, g, p) for g in listed for p in g.pairs))
    _write(
        left,
        ("reason", "rule", "shared_places", "id_a", "name_a", "id_b", "name_b"),
        (
            {
                "reason": why, "rule": p.rule, "id_a": p.a.id, "name_a": p.a.name,
                "id_b": p.b.id, "name_b": p.b.name,
                "shared_places": ", ".join(found.places.get(j, j) for j in found.shared(p)),
            }
            for p, why in sorted(
                found.left_out, key=lambda x: (not found.shared(x[0]), x[1], x[0].a.norm)
            )
        ),
    )  # fmt: skip
    figures = ("place", "period_start", "group_before", "group_after", "place_before",
               "place_after")  # fmt: skip
    _write(
        moving,
        (*COLUMNS, *figures),
        (
            {**_row(found, g, p), **dict(zip(figures, ("us", *map(str, m)), strict=True))}
            for g in found.moving for p in g.pairs for m in g.moves
        ),
    )  # fmt: skip
    return left, moving


def summary(found: Listing) -> list[str]:
    pairs = [p for g in found.groups for p in g.pairs]
    rules = Counter(p.rule for p in pairs)
    per_place = Counter(found.places.get(j, j) for p in pairs for j in found.shared(p))
    reasons = Counter(why.split(":")[0] for _, why in found.left_out)
    return [
        f"{found.orgs} organizations: {len(pairs)} pairs in {len(found.groups)} groups",
        "by rule: " + (", ".join(f"{k} {n}" for k, n in rules.most_common()) or "none"),
        "by place: " + (", ".join(f"{k} {n}" for k, n in per_place.most_common()) or "none"),
        "left out: " + (", ".join(f"{k} {n}" for k, n in reasons.most_common()) or "none"),
        f"totals would move: {len(found.moving)} groups",
        f"differ by a company ending alone: {sum(map(_ending_only, pairs))} pairs (listed first)",
    ]


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m kestrel_ingest.lobbying.duplicates")
    commands = parser.add_subparsers(dest="command", required=True)
    listing = commands.add_parser("list", help="write the likely pairs to a file; changes nothing")
    listing.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(list(argv) if argv is not None else None)
    from kestrel_ingest.backfill.db import connect

    started = time.monotonic()
    conn = connect()
    try:
        # The first statement, so it binds the one transaction every read below runs in. Kept to
        # the transaction, not set on the session, because a pooled connection outlives this one.
        conn.cursor().execute("set transaction isolation level repeatable read, read only")
        found = find(conn)
        conn.rollback()
    finally:
        conn.close()
    left, moving = write_files(found, args.out)
    print("\n".join(summary(found)))
    print(f"wrote {args.out}, {left} and {moving} in {time.monotonic() - started:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
