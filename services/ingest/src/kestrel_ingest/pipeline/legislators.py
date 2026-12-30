"""The one legislator matcher: printed names to the members stored in core.person_roles (K-225,
decision 0306; it grew out of K-172's cast matcher, decision 0267).

Every row that names a legislator, a roll-call cast or a bill sponsor, is matched here when no
id linked it. A printed name is matched against the members seated in the row's chamber on
the row's date (a cast's vote date; a sponsor's date, else the bill's session), with accents
and case folded. These forms are tried, in order, and a row links only when exactly one member
fits:

1. full name, ignoring titles, middle names and initials, and suffixes (Jr., Sr., III, IV):
   "Arthur Orr", "Bobby D. Singleton", "Sampson, William B., IV";
2. "Last, First", with a title before the family name: "Stone, Jeff",
   "Rep. Longmuir, Donald W.", "Burton, Jefferson S.";
3. family name alone, when exactly one seated member has it: "Bjorkman", "Kump",
   "Delegate Amprey", "WEBB of Durham";
4. family name and first initial: "C. Wilson", "Jones, M", "Levy B", "Butler (M)";
5. the Congress form "Last (P-ST)", and a district in parentheses: "Crane(12)",
   "Jackson (11th)"; "(D-XX)" is a territory delegate;
6. a middle name or initial, a nickname in parentheses or quotes, or one from the nickname
   table: "C. Todd Gilbert", 'Denise "Mitzi" Epstein', "Bob Merski" (decision 0332);
7. a Spanish name printed with both family names when the member is stored with the first
   alone: "Jeison Rosa Ramos" is Jeison Rosa, by the first name only, never an initial
   (decision 0374).

A member's first names are the given name, the full name's first word, a quoted nickname, and
the first names of the other full names the people source gives for the member
(core.person_other_names): "Rafael Santos Ortiz" is Rafy Santos, whose Senate profile is
`rafael-santos-ortiz` (decision 0377).

A Puerto Rico sponsor row that names no sponsor ("Retirada por su Autor", "Nominado",
"Inspección Ocular: ...") is dropped before it is stored, " - Sistema Único de Trámite
Legislativo" after a name is cut (`sponsor_name`), and a party delegation ("Miembros PNP") is a
body, classed 'committee' (decision 0377).

A sponsor's printed title names its chamber when the source gives none ("Delegate Guzzone",
"Senator Guzzone"), and a primary sponsor whose name fits members of both chambers is the one
in the bill's origin chamber ("Smith" on a Senate bill), decision 0374.

A family name of two words may be printed as one of them ("Perez (D-WA)"), and a member whose
ended House role stores no state is tried after the members of the printed state.

A name whose UTF-8 bytes were read as Latin-1 (Nevada's "PK O'Neill" with a curly apostrophe,
stored as "PK O" + "\u00e2\u0080\u0099" + "Neill") is repaired before it is matched, when the
repaired text decodes cleanly (`repair_mojibake`). A member's other full names also give
family names, tried when no stored family name fits: "Michelee Cruz-Crawford" is Shelly
Crawford. When a bill lists two or more primary sponsors,
the origin chamber decides one only when every other primary is known to sit in the other
chamber: Tennessee lists a bill's companion's sponsor as a second primary (decision 0379).
When such a bill's companion (core.bill_relations) is stored in the other chamber with its own
prime sponsor linked, a primary whose name that sponsor fits is the companion's, and the
others are decided in the origin chamber (decision 0381).

A sponsor that is a body, not a person ("COMMITTEE ON JUDICIARY", "Executive Office of the
Governor", "GOVERNOR"), is never matched to a person: it links to the jurisdiction's committee
whose name is the same, or is classed `entity = 'committee'` or `'office'`, so it is not
counted as a missing person.

Linking happens when a row is written, in the writer's transaction (`commit.write_vote`,
`commit.sponsor_people`), and when a people import adds or changes a member
(`relink_chambers`): casts then only on the votes in the chambers and on the days that member
sat, before or after the change (`Span`, K-710, decision 0691). The command

    python -m kestrel_ingest.pipeline.legislators [--dry-run] [all | state ... | us]

is a one-off catch-up for rows stored before this matcher: it links casts and sponsors and
fills each linked cast's party and district from the role, chunked and committed as it goes.
Before it links a vote it deletes the stored copies of a cast the source printed twice
(`commit.drop_stored_repeats`, decision 0333).
It writes no events and no deliveries (rule 5) and never moves `changed_at`.
"""

from __future__ import annotations

import os
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from collections.abc import Iterable, Iterator, Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from datetime import date
from typing import Any, Literal

SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "v", "2nd", "3rd"})
TITLES = frozenset(
    {
        "rep",
        "representative",
        "sen",
        "senator",
        "del",
        "delegate",
        "assemblymember",
        "assemblyman",
        "assemblywoman",
        "councilmember",
        "mr",
        "mrs",
        "ms",
        "dr",
        "hon",
        "speaker",
        "president",
    }
)
# "Graham (R-SC)", "Amodei (NV) (R-NV)": the Congress clerks' form.
_PARTY_STATE = re.compile(r"\(([A-Za-z])-([A-Za-z]{2})\)\s*$")
# "Rep. Fitzpatrick, Brian K. [R-PA-1]", "Del. Norton, Eleanor Holmes [D-DC-At Large]": the
# Congress.gov sponsor form.
_BRACKET = re.compile(r"\[([A-Za-z]{1,2})-([A-Za-z]{2})(?:-([^\]]*))?\]\s*$")
_PAREN = re.compile(r"\([^)]*\)")
_QUOTED = re.compile(r"[\"“”][^\"“”]*[\"“”]")
# "WEBB of Durham": Maine prints a member as family name and town.
_OF_TOWN = re.compile(r"^(.+?)\s+of\s+\S.*$", re.IGNORECASE)
_ORDINAL = re.compile(r"(\d+)(?:st|nd|rd|th)")


def fold(text: str) -> str:
    """Lower case, no accents, letters and digits only, words split on one space. A hyphen or
    apostrophe inside a name joins it ("holk-jones" -> "holkjones", "o'brien" -> "obrien")."""
    plain = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode().lower()
    plain = re.sub(r"['’`-]", "", plain)
    return " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split())


def repair_mojibake(text: str) -> str:
    """The text with UTF-8 read as Latin-1 (or Windows-1252) undone, when the repaired text
    decodes cleanly: "PK O\u00e2\u0080\u0099Neill" and "PK O\u00e2\u20ac\u2122Neill" are
    "PK O\u2019Neill". A name that is already right ("H\u00e9ctor", "O\u2019Neill", plain ASCII)
    is returned as it is (decision 0379)."""
    if text.isascii():
        return text
    for encoding in ("latin-1", "cp1252"):
        try:
            fixed = text.encode(encoding).decode("utf-8")
        except UnicodeError:
            continue
        if fixed != text:
            return fixed
    return text


@dataclass(frozen=True)
class CastName:
    """What a printed cast name says: a first name (or initial) and family-name tokens, or a
    family name alone, and a party initial and state when the Congress form gave them."""

    first: str | None  # folded; one letter when the source printed an initial
    last: tuple[str, ...]  # folded family-name tokens, as printed
    party: str | None = None  # 'r', 'd', 'i'
    state: str | None = None  # 'sc'
    district: str | None = None  # '12', from Idaho's "Crane(12)"
    whole: str = ""  # every word joined: a family name of two words printed alone ("Van Hollen")
    # Other first names the print gives: a middle name or initial ("C. Todd Gilbert", "William
    # Brock Colvin", "Buxton, D. G."), a nickname in parentheses ("Kerry (Bubba) Underwood") or
    # quotes ('Denise "Mitzi" Epstein').
    others: tuple[str, ...] = ()


def parse(raw: str) -> CastName | None:
    """Parse one printed cast name. None for a name with no letters."""
    text = repair_mojibake(raw).strip()
    party = state = district = nickname = None
    m = _PARTY_STATE.search(text)
    if m:
        party, state = m.group(1).lower(), m.group(2).lower()
        text = text[: m.start()]
    m = _BRACKET.search(text)
    if m:
        party, state = m.group(1)[0].lower(), m.group(2).lower()
        if m.group(3) and m.group(3).strip().isdigit():
            district = str(int(m.group(3)))
        text = text[: m.start()]
    initial = None
    for inner in _PAREN.findall(text):
        word = fold(inner[1:-1])
        ordinal = _ORDINAL.fullmatch(word)
        if word.isdigit():
            district = str(int(word))  # "Crane(12)": the seat's district
        elif ordinal:
            district = str(int(ordinal.group(1)))  # "Jackson (11th)": Mississippi's district
        elif word.isalpha() and len(word) == 1:
            initial = word  # "Butler (M)": Alabama's first initial
        elif word.isalpha() and len(word) > 2:
            nickname = word  # "Kolbeck (Steve)"
    # 'Denise "Mitzi" Epstein', 'Hernandez, Elizabeth "Lisa"': the name the member goes by.
    quoted = [w for q in _QUOTED.findall(text) for w in fold(q).split()[:1] if len(w) > 1]
    text = _QUOTED.sub(" ", _PAREN.sub(" ", text))
    m = _OF_TOWN.match(text)
    if m and "," not in text:
        text = m.group(1)
    if "," in text:
        head, _, tail = text.partition(",")
        tail_words = fold(tail).split()
        if tail_words and all(w in SUFFIXES for w in tail_words):
            text = head  # "James Manning, Jr."
        else:
            # "Stone, Jeff" -> "Jeff Stone"; "Rep. Longmuir, Donald W." -> "Donald W. Longmuir"
            head_words = fold(head).split()
            while len(head_words) > 1 and head_words[0] in TITLES:
                head_words = head_words[1:]
            text = f"{tail} {' '.join(head_words)}"
    words = [w for w in fold(text).split() if w not in SUFFIXES]
    while len(words) > 1 and words[0] in TITLES:
        words = words[1:]
    if not words:
        return None
    whole = "".join(words)
    if len(words) > 1 and len(words[-1]) == 1 and len(words[0]) > 1:
        words = [words[-1], *words[:-1]]  # "Smith G", "Moran M.": family name, then initial
    if len(words) == 1:
        return CastName(nickname or initial, (words[0],), party, state, district, whole)
    first, rest = words[0], words[1:]
    # Middle initials go; a middle name stays as a candidate family-name token, since
    # "Michelle Lopes Maldonado" may be family name "Lopes Maldonado", and as another first
    # name, since "C. Todd Gilbert" goes by Todd.
    middle = rest[:-1]
    rest = [w for w in middle if len(w) > 1] + [rest[-1]]
    others = sorted({*middle, *quoted, *([nickname] if nickname else [])} - {first})
    return CastName(first, tuple(rest), party, state, district, whole, tuple(others))


@dataclass(frozen=True)
class Member:
    """One member seated in the chamber on the vote date."""

    person_id: str
    full_name: str
    given_name: str | None
    family_name: str | None
    party: str | None = None  # 'Republican'
    state: str | None = None  # 'SC', for Congress
    district: str | None = None  # the role's district code
    # Folded first names of the other full names the people source gives (decision 0377):
    # ('rafael',) for Rafy Santos.
    other_firsts: tuple[str, ...] = ()
    # Folded family names of those other full names, when they differ from the stored one
    # (decision 0379): ('cruzcrawford',) for Shelly Crawford, "Michelee Cruz-Crawford".
    other_families: tuple[str, ...] = ()


def other_first(name: str) -> str | None:
    """The folded first name of one of a member's other full names, when it is two or more
    letters: 'rafael' for "Rafael Santos Ortiz"; None for "R. Santos" or "Santos, R."."""
    parsed = parse(name)
    if parsed is None or parsed.first is None or len(parsed.first) < 2 or len(parsed.last) < 1:
        return None
    if parsed.whole == "".join(parsed.last):
        return None  # one word, or a first name read from parentheses
    return parsed.first


def other_firsts(names: Iterable[str] | None) -> tuple[str, ...]:
    """The distinct first names of these other full names, sorted."""
    return tuple(sorted({f for n in names or () if (f := other_first(n))}))


def other_family(name: str) -> str | None:
    """The folded family name of one of a member's other full names: 'cruzcrawford' for
    "Michelee Cruz-Crawford" and "Cruz-Crawford, Michelee"; None for a name of one word."""
    parsed = parse(name)
    if parsed is None or parsed.first is None or not parsed.last:
        return None
    if parsed.whole == "".join(parsed.last):
        return None  # one word, or a first name read from parentheses
    return "".join(parsed.last)


def other_families(names: Iterable[str] | None, family: str | None = None) -> tuple[str, ...]:
    """The distinct family names of these other full names, other than the stored `family`,
    sorted."""
    own = fold(family).replace(" ", "") if family else None
    return tuple(sorted({f for n in names or () if (f := other_family(n)) and f != own}))


def member(
    person_id: str,
    full_name: str,
    given_name: str | None,
    family_name: str | None,
    party: str | None = None,
    state: str | None = None,
    district: str | None = None,
    others: Iterable[str] | None = None,
) -> Member:
    """A Member with the first and family names of the other full names `others`."""
    names = list(others or ())
    return Member(
        person_id,
        full_name,
        given_name,
        family_name,
        party,
        state,
        district,
        other_firsts(names),
        other_families(names, family_name),
    )


def _family(m: Member) -> str:
    if m.family_name:
        return fold(m.family_name).replace(" ", "")
    words = [w for w in fold(m.full_name).split() if w not in SUFFIXES]
    return words[-1] if words else ""


def _firsts(m: Member) -> set[str]:
    """A member's first names: the given name, the full name's first word, a nickname the full
    name quotes ('Karen "Kacey" Carnegie'), and the first names of the member's other full
    names (decision 0377)."""
    names: set[str] = set(m.other_firsts)
    if m.given_name:
        g = fold(m.given_name).split()
        if g:
            names.add(g[0])
    full = fold(_QUOTED.sub(" ", m.full_name)).split()
    if full:
        names.add(full[0])
    for q in _QUOTED.findall(m.full_name):
        names.update(fold(q).split()[:1])
    return names


# Common English nicknames, each group one name (decision 0332). A printed first name fits a
# member whose first name is in a group with it: "Bob Merski" is Robert Merski, "Bill DeMora" is
# William DeMora, and "Long, R." is Bob Long. A name in two groups ("Chris") fits both.
_NICKNAME_GROUPS: tuple[frozenset[str], ...] = tuple(
    frozenset(g.split())
    for g in (
        "robert bob bobby rob robbie bert",
        "william bill billy will willie liam",
        "richard rick ricky dick rich richie",
        "james jim jimmy jamie",
        "john jack johnny jon",
        "jonathan jon",
        "joseph joe joey",
        "thomas tom tommy",
        "michael mike mikey mick",
        "charles charlie chuck chas",
        "anthony tony",
        "edward ed eddie ted ned",
        "theodore ted teddy",
        "edwin ed",
        "christopher chris kit",
        "christine chris tina christy",
        "christina chris tina",
        "kristopher kris",
        "daniel dan danny",
        "david dave davy",
        "donald don donnie",
        "douglas doug",
        "gerald jerry gerry",
        "gregory greg",
        "jeffrey jeff",
        "jeffery jeff",
        "kenneth ken kenny",
        "lawrence larry",
        "leonard len lenny",
        "matthew matt",
        "nicholas nick nicky",
        "patrick pat",
        "patricia pat patty trish tricia",
        "peter pete",
        "phillip phil",
        "philip phil",
        "raymond ray",
        "ronald ron ronnie",
        "samuel sam sammy",
        "samantha sam",
        "stephen steve",
        "steven steve",
        "timothy tim timmy",
        "walter walt",
        "alexander alex",
        "alexandra alex",
        "andrew andy drew",
        "benjamin ben",
        "bradley brad",
        "frederick fred freddie",
        "francis frank",
        "franklin frank",
        "gene eugene",
        "harold hal harry",
        "henry hank harry",
        "jacob jake",
        "joshua josh",
        "kathleen kathy kate",
        "katherine kathy kate katie kat",
        "catherine cathy kate",
        "elizabeth liz beth betsy betty lisa",
        "margaret maggie peggy meg",
        "deborah debbie deb",
        "susan sue susie",
        "suzanne sue",
        "jennifer jen jenny",
        "rebecca becky becca",
        "barbara barb",
        "cynthia cindy",
        "pamela pam",
        "judith judy",
        "victoria vicki vicky tori",
        "abraham abe",
        "albert al",
        "alan al",
        "allen al",
        "alfred al fred",
        "nathaniel nate nat",
        "nathan nate",
        "zachary zach zack",
        "vincent vince",
        "terrence terry",
        "terence terry",
        "randall randy",
        "rodney rod",
        "russell russ",
        "stanley stan",
        "gary gar",
        "frederic fred",
        "louis lou",
        "mitchell mitch",
        "dennis denny",
        "clifford cliff",
        "curtis curt",
        "leslie les",
        "maurice mo",
        "wesley wes",
        "jerome jerry",
        "johnathan john",
    )
)
_NICKNAMES: dict[str, frozenset[str]] = {}
for _group in _NICKNAME_GROUPS:
    for _n in _group:
        _NICKNAMES[_n] = _NICKNAMES.get(_n, frozenset()) | _group


def _same_names(names: set[str]) -> set[str]:
    """These first names and every name they are a nickname of, or that is theirs."""
    out = set(names)
    for n in names:
        out |= _NICKNAMES.get(n, frozenset())
    return out


def _family_words(m: Member) -> list[str]:
    return fold(m.family_name).split() if m.family_name else []


def _last_options(name: CastName) -> set[str]:
    """Family names the printed tokens may be: the last word, or the last two, three... words
    joined ("de vries" -> "devries"; "lopes maldonado" -> "lopesmaldonado" or "maldonado")."""
    return {"".join(name.last[i:]) for i in range(len(name.last))}


def _district(code: str | None) -> str | None:
    if not code:
        return None
    digits = re.sub(r"\D", "", code)
    return str(int(digits)) if digits else fold(code)


# Territory delegates: the House clerk prints "Plaskett (D-XX)" with no state.
TERRITORIES = frozenset({"as", "dc", "gu", "mp", "pr", "vi"})


def candidates(name: CastName, members: Sequence[Member]) -> list[str]:
    """The person ids this name fits by the first form that fits anyone; one id means a link.

    With a printed state, members of that state are tried first, then members whose state is
    not stored (a Congress role that ended has no district, so no state); "XX" is a territory
    delegate."""

    def fits(m: Member, state: str | None) -> bool:
        return (
            (not name.party or (m.party or "").lower()[:1] == name.party)
            and (not name.district or _district(m.district) == name.district)
            and (
                state is None
                or (
                    (m.state or "").lower() in TERRITORIES
                    if state == "xx"
                    else (m.state or "").lower() == state
                )
            )
        )

    pools = [[m for m in members if fits(m, name.state)]]
    if name.state and name.state != "xx":
        pools.append([m for m in members if m.state is None and fits(m, None)])
    for pool in pools:
        ids = _in_pool(name, pool)
        if ids:
            return ids
    return []


def _in_pool(name: CastName, pool: Sequence[Member]) -> list[str]:
    # Every printed word is the family name: "Van Hollen (D-MD)", "Avila Farias". Not when
    # the first name came from parentheses ("Butler (M)", "Kolbeck (Steve)"): it still applies.
    from_parens = name.first is not None and name.whole == "".join(name.last)
    whole = [] if from_parens else [m for m in pool if _family(m) == name.whole]
    if whole:
        return sorted({m.person_id for m in whole})
    lasts = _last_options(name)
    by_family = [m for m in pool if _family(m) in lasts]
    if not by_family:
        # A family name of two words printed as one of them: "Perez (D-WA)" for Marie
        # Gluesenkamp Perez, "Hernandez (D-XX)" for Pablo Jose Hernandez Rivera.
        by_family = [
            m
            for m in pool
            if len(_family_words(m)) > 1
            and (_family_words(m)[0] in lasts or _family_words(m)[-1] in lasts)
        ]
    if name.first is None:
        # Family name alone, when exactly one sitting member has it (or, for Congress, one
        # member of that party from that state).
        if by_family:
            return sorted({m.person_id for m in by_family})
        return sorted({m.person_id for m in _by_other_family(lasts, pool)})
    tiers: list[list[Member]] = []
    if len(name.first) > 1:
        tiers.append([m for m in by_family if name.first in _firsts(m)])
    others = {o for o in name.others if len(o) > 1}
    if others:
        tiers.append([m for m in by_family if others & _firsts(m)])
    printed = {name.first, *name.others} - {""}
    long_names = {n for n in printed if len(n) > 1}
    if long_names:
        tiers.append([m for m in by_family if _same_names(long_names) & _same_names(_firsts(m))])
    if len(name.first) > 1:
        # A first name printed in full (decision 0374). A middle name fits a first name that
        # starts with its first three letters ("Walter Gerard Runte" is Gerry Runte), not one
        # that shares only its initial: "Ensol Rodriguez Torres" is not Ramon Torres. A middle
        # initial fits only a member whose family name is every printed family word ("Carlos
        # J. Mendez Nunez" is Johnny Mendez Nunez; "Angel L. Bulerin Ramos" is not Lourdes
        # Ramos, nor "Sergio E. Estevez Velez" Elizabeth Rosa Velez).
        middles = {o[:3] for o in name.others if len(o) > 2}
        if middles:
            tiers.append([m for m in by_family if any(f[:3] in middles for f in _firsts(m))])
        whole_family = "".join(name.last)
        middle_initials = {o for o in name.others if len(o) == 1}
        first_initial = name.first[:1]

        def by_initial(m: Member) -> bool:
            initials = {first_initial}
            if _family(m) == whole_family:
                initials |= middle_initials
            return any(f[:1] in initials for f in _same_names(_firsts(m)))

        tiers.append([m for m in by_family if by_initial(m)])
    else:
        initials = {n[:1] for n in printed}
        tiers.append(
            [m for m in by_family if any(f[:1] in initials for f in _same_names(_firsts(m)))]
        )
    for tier in tiers:
        if tier:
            return sorted({m.person_id for m in tier})
    # Spanish names: the father's family name, then the mother's. A member stored with the
    # father's alone ("Jeison Rosa") is printed with both ("Jeison Rosa Ramos"). Only a first
    # name decides here, never an initial: "Hector G. Gonzalez Lopez" is not Gaby Gonzalez
    # (decision 0374).
    if len(name.first) < 2:
        return []
    long_names = _same_names({n for n in (name.first, *name.others) if len(n) > 1})
    heads = {"".join(name.last[:i]) for i in range(1, len(name.last))}
    if heads:
        found = {
            m.person_id
            for m in pool
            if _family(m) in heads and long_names & _same_names(_firsts(m))
        }
        if found:
            return sorted(found)
    # A family name only one of the member's other full names gives: "Michelee Cruz-Crawford"
    # is Shelly Crawford (decision 0379). As in the Spanish rule, only a first name decides.
    return sorted(
        {m.person_id for m in _by_other_family(lasts, pool) if long_names & _same_names(_firsts(m))}
    )


def _by_other_family(lasts: set[str], pool: Sequence[Member]) -> list[Member]:
    """The members one of whose other full names has one of these family names."""
    return [m for m in pool if lasts & set(m.other_families)]


def match_vote(
    casts: Iterable[tuple[str, str]], members: Sequence[Member], taken: Iterable[str] = ()
) -> dict[str, str]:
    """Cast id -> person id for one vote's unlinked casts, given as (cast id, printed name).
    A person two casts match, or one already on the vote (`taken`), is linked to neither."""
    found: dict[str, str] = {}
    for cast_id, raw in casts:
        name = parse(raw)
        if name is None:
            continue
        ids = candidates(name, members)
        if len(ids) == 1:
            found[cast_id] = ids[0]
    twice = Counter(found.values())
    blocked = set(taken)
    return {c: p for c, p in found.items() if twice[p] == 1 and p not in blocked}


# A printed cast that names no one (K-338, decision 0410): a clock time the source's parser read
# as a name ("7:56 a.m.", "5:47"), or text with no letter at all.
_CLOCK = re.compile(r"^\d{1,2}[:.]\d{2}(?:\s*[ap]\.?\s*m\.?)?$", re.IGNORECASE)
_LETTER = re.compile(r"[^\W\d_]")


def not_a_name(raw: str) -> bool:
    """True for a printed cast name that cannot be a member: a clock time, or no letter."""
    text = " ".join(raw.split())
    return _LETTER.search(text) is None or _CLOCK.match(text) is not None


# One printed family name: letters, with a hyphen or apostrophe inside ("Holk-Jones", "O'Neill").
_WORD = re.compile(r"^[^\W\d_]+(?:['’-][^\W\d_]+)*$")


def _whole_fits(name: CastName, words: Sequence[str], members: Sequence[Member]) -> bool:
    """Does one member fit the whole printed name? By a family name of all its words ("Van
    Hollen"), a full name that ends with the printed words ("Lewis Young" for Karen Lewis
    Young, stored with the family name Young), the family name then a first name ("Brownlee
    Paige"), or a first name printed in full with the family name ("Sue Shink"). A first
    initial alone does not count here: "Santana Shink" is two senators, not Sue Shink."""
    printed = " ".join(fold(w) for w in words)
    for m in members:
        if _family(m) == name.whole:
            return True
        full = " ".join(w for w in fold(_QUOTED.sub(" ", m.full_name)).split() if w not in SUFFIXES)
        if full == printed or full.endswith(" " + printed):
            return True
        rest = {fold(w) for w in words[1:]}
        if _family(m) == fold(words[0]) and _same_names(rest) & _same_names(_firsts(m)):
            return True
    if name.first is None or len(name.first) < 2:
        return False
    lasts = _last_options(name)
    firsts = _same_names({name.first})
    return any(_family(m) in lasts and firsts & _same_names(_firsts(m)) for m in members)


def split_members(raw: str, members: Sequence[Member]) -> list[tuple[str, str]] | None:
    """The members a cast names when its source printed several in one cast, as (printed family
    name, person id) in printed order (K-338, decision 0410): Michigan's Senate journal prints
    "Brinks Camilleri Cavanagh Chang" for four senators who voted alike. Only a name of two or
    more plain words, each of them the family name of exactly one of `members` (the members
    seated in the vote's chamber on its date), all different, and with no member fitting the
    whole name (`_whole_fits`). None for any other name."""
    words = raw.split()
    if len(words) < 2 or not all(_WORD.match(w) for w in words):
        return None
    if any(fold(w) in TITLES or fold(w) in SUFFIXES for w in words):
        return None
    whole = parse(raw)
    if whole is None or _whole_fits(whole, words, members):
        return None
    out: list[tuple[str, str]] = []
    for w in words:
        part = parse(w)
        ids = candidates(part, members) if part is not None else []
        if len(ids) != 1:
            return None
        out.append((w, ids[0]))
    if len({p for _, p in out}) < len(out):
        return None
    return out


# --- bodies: committees and offices that sponsor bills ------------------------------------------

Entity = Literal["person", "committee", "office"]

# A sponsor name that is a body. Committees first: "Joint Committee on Rules" is a committee,
# and so is "Committee on Governor's Office".
_COMMITTEE_WORDS = re.compile(
    r"\b(committee|subcommittee|commission|caucus|task force|delegation)\b"
)
_OFFICE_WORDS = re.compile(
    r"\b(governor|office|department|attorney general|secretary of state|treasurer|auditor"
    r"|comptroller|agency|by request|mayor|administration|board)\b"
)
# Words a committee name carries that do not tell committees apart.
_NAME_NOISE = frozenset(
    {
        "house",
        "senate",
        "assembly",
        "joint",
        "standing",
        "select",
        "committee",
        "committees",
        "on",
        "the",
        "permanent",
        "legislative",
    }
)


# A party's delegation as a sponsor: Puerto Rico's "Miembros PNP", "Miembros PPD" (decision 0377).
_DELEGATION = re.compile(r"^miembros [a-z]{2,4}$")


def body_kind(raw: str) -> Entity | None:
    """'committee' or 'office' when a sponsor name is a body, not a person; else None."""
    text = fold(raw)
    if _COMMITTEE_WORDS.search(text) or _DELEGATION.match(text):
        return "committee"
    if _OFFICE_WORDS.search(text):
        return "office"
    return None


def committee_key(name: str) -> str:
    """A committee name with chamber and filler words dropped: "COMMITTEE ON JUDICIARY",
    "Judiciary Committee", and "House Judiciary" are all "judiciary"."""
    return " ".join(w for w in fold(name).split() if w not in _NAME_NOISE)


@dataclass(frozen=True)
class Committee:
    committee_id: str
    chamber_id: str | None
    name: str
    active: bool


# The chamber a sponsor name's first word names: "Assembly Health and Wellness" (decision 0379).
_CHAMBER_WORDS = {"assembly": "lower", "house": "lower", "senate": "upper"}


def pick_committee(raw: str, committees: Sequence[Committee], chamber_id: str | None) -> str | None:
    """The committee a sponsor name names: the committee whose name has the same key,
    preferring the sponsor's chamber, then a joint committee, then any. Within a tier an active
    committee wins over a retired one, and the newest row of one name wins (a legislature that
    stores a committee once a session). Two different committees left is no link.

    A name that starts with a chamber ("Assembly Health and Wellness") also fits that chamber's
    committee whose name adds "Special" ("Health and Wellness Special", a special session's
    committee), when no committee's name fits as it is (decision 0379)."""
    key = committee_key(raw)
    if not key:
        return None
    fits = [c for c in committees if committee_key(c.name) == key]
    for tier in (
        [c for c in fits if chamber_id and c.chamber_id == chamber_id],
        [c for c in fits if c.chamber_id is None],
        fits,
    ):
        if not tier:
            continue
        live = [c for c in tier if c.active] or tier
        if len({c.chamber_id for c in live}) == 1:
            return max(c.committee_id for c in live)  # uuid v7 sorts by creation time
        return None
    words = fold(raw).split()
    kind = _CHAMBER_WORDS.get(words[0]) if len(words) > 1 else None
    if kind is None:
        return None
    special = [
        c
        for c in committees
        if (c.chamber_id or "").endswith(f"-{kind}")
        and " ".join(w for w in committee_key(c.name).split() if w != "special") == key
    ]
    live = [c for c in special if c.active] or special
    if len({c.chamber_id for c in live}) == 1:
        return max(c.committee_id for c in live)
    return None


# --- sponsors ------------------------------------------------------------------------------------

# Puerto Rico's sponsor list carries a measure's status or event where a name belongs
# ("Retirada por su Autor", "Nominado", "Inspección Ocular: Barrio ..."), and SUTRA's page
# title after a name ("Rafael Hernández Montañez - Sistema Único de Trámite Legislativo").
_NOT_SPONSORS = frozenset({"retirada por su autor", "retirado por su autor", "nominado"})
_NOT_SPONSOR_PREFIX = re.compile(r"^\s*inspecci[oó]n ocular\s*:", re.IGNORECASE)
_SUTRA_SUFFIX = re.compile(
    r"\s+-\s+Sistema\s+[ÚU]nico\s+de\s+Tr[áa]mite\s+Legislativo\s*$", re.IGNORECASE
)


def sponsor_name(raw: str) -> str | None:
    """The sponsor name to store for a printed one: None when it names no sponsor (a status or
    an event), else the name with SUTRA's page-title suffix cut (decision 0377) and UTF-8 read
    as Latin-1 repaired (`repair_mojibake`, decision 0379)."""
    if _NOT_SPONSOR_PREFIX.match(raw) or fold(raw) in _NOT_SPONSORS:
        return None
    name = _SUTRA_SUFFIX.sub("", repair_mojibake(raw)).strip()
    return name or None


@dataclass(frozen=True)
class Seat:
    """One member's role in a chamber of the bill's jurisdiction during its session."""

    chamber_id: str
    start: date
    end: date | None
    member: Member


@dataclass(frozen=True)
class SponsorName:
    key: Any  # the caller's handle: a snapshot index or a stored row id
    name_raw: str
    kind: str
    chamber_id: str | None = None  # the sponsor's chamber, when the source gave it
    on: date | None = None  # the sponsorship date, when the source gave it
    origin_chamber_id: str | None = None  # the bill's origin chamber
    removed: bool = False  # the source no longer lists it (a stored row with removed_on)


def _tiers(seats: Sequence[Seat], chamber_id: str | None, on: date | None) -> Iterator[list[Seat]]:
    pool = [s for s in seats if chamber_id is None or s.chamber_id == chamber_id]
    if on is not None:
        yield [s for s in pool if s.start <= on and (s.end is None or s.end > on)]
    yield pool


# A printed title that names a chamber: "Delegate Lewis", "Senator Watson" (decision 0374).
_TITLE_CHAMBERS = {
    "rep": "lower",
    "representative": "lower",
    "del": "lower",
    "delegate": "lower",
    "assemblymember": "lower",
    "assemblyman": "lower",
    "assemblywoman": "lower",
    "sen": "upper",
    "senator": "upper",
}


def titled_chamber(raw: str, seats: Sequence[Seat]) -> str | None:
    """The chamber a sponsor's printed title names, among these seats' chambers: 'md-lower'
    for "Delegate Lewis". None with no such title, or when no one chamber of that kind is
    among the seats (Nebraska's senators sit in a unicameral legislature)."""
    words = fold(raw).split()
    kind = _TITLE_CHAMBERS.get(words[0]) if words else None
    if kind is None:
        return None
    found = {s.chamber_id for s in seats if s.chamber_id.endswith(f"-{kind}")}
    return found.pop() if len(found) == 1 else None


def _fits(
    parsed: CastName, seats: Sequence[Seat], chamber_id: str | None, on: date | None
) -> list[str]:
    for tier in _tiers(seats, chamber_id, on):
        ids = candidates(parsed, [s.member for s in tier])
        if ids:
            return ids
    return []


def match_sponsor(name: SponsorName, seats: Sequence[Seat]) -> str | None:
    """The person one sponsor name is, or None. Tried in the sponsor's chamber when the source
    gives one or the printed title names one ("Delegate Lewis"), else in every chamber of the
    jurisdiction (a cosponsor can sit in the other chamber, so the bill's origin chamber
    decides nothing for a cosponsor), members seated on the sponsor's date first, then those
    seated during the session. The first set in which anyone fits decides: one fit is a link,
    two are none, except that a primary sponsor whom members of both chambers fit is tried
    again in the bill's origin chamber, where a bill's primary sponsor sits (decision 0374). A
    body's name never matches a person."""
    return _match(name, seats)[0]


def _match(name: SponsorName, seats: Sequence[Seat]) -> tuple[str | None, bool]:
    """`match_sponsor`'s person, and whether the bill's origin chamber decided it."""
    if body_kind(name.name_raw):
        return None, False
    parsed = parse(name.name_raw)
    if parsed is None:
        return None, False
    chamber = name.chamber_id or titled_chamber(name.name_raw, seats)
    ids = _fits(parsed, seats, chamber, name.on)
    if len(ids) > 1 and chamber is None and name.kind == "primary" and name.origin_chamber_id:
        ids = _fits(parsed, seats, name.origin_chamber_id, name.on)
        return (ids[0] if len(ids) == 1 else None), True
    return (ids[0] if len(ids) == 1 else None), False


def companion_sponsor(
    name: SponsorName, seats: Sequence[Seat], companions: AbstractSet[str]
) -> str | None:
    """The companion's prime sponsor a current primary sponsor's name is (decision 0381): the
    one person among `companions` that the name fits, when the name has no chamber of its own
    (given or printed in a title) and several members fit it. None otherwise."""
    if not companions or name.kind != "primary" or name.removed or body_kind(name.name_raw):
        return None
    if name.chamber_id or titled_chamber(name.name_raw, seats):
        return None
    parsed = parse(name.name_raw)
    if parsed is None:
        return None
    fits = set(_fits(parsed, seats, None, name.on))
    hits = fits & companions
    return hits.pop() if len(fits) > 1 and len(hits) == 1 else None


def match_sponsors(
    names: Iterable[SponsorName],
    seats: Sequence[Seat],
    taken: Iterable[tuple[str, str]] = (),
    primaries: Iterable[str] | None = None,
    companions: AbstractSet[str] = frozenset(),
) -> dict[Any, str]:
    """Key -> person id for one bill's unlinked sponsors. A person two names of one kind match,
    or one already a sponsor of that kind on the bill (`taken`: (person, kind) pairs), is linked
    to neither.

    The bill's origin chamber decides a primary sponsor only when every other primary sponsor
    of the bill is known to sit in another chamber (decision 0379). Tennessee lists a bill's
    companion's sponsor as a second primary, so with two primaries either may be the bill's
    own; "Johnson" and "Powers" on one House bill link neither. `primaries` are the persons
    linked as the bill's current primary sponsors (default: the primaries in `taken`); a
    removed sponsor is not another primary.

    `companions` are the persons linked as the own prime sponsors of the bill's companions in
    the other chamber (decision 0381). On a bill with two or more current primaries, a primary
    with no chamber of its own whose name several members fit, exactly one of them such a
    person, is the companion's sponsor: it links to that person and counts as known to sit in
    the companion's chamber, so the origin chamber may decide the others; when the
    companion's sponsors fit two of the bill's primaries, neither is taken. A bill with one
    primary lists its own sponsor (in the 2026-11 dump a single Tennessee primary and its
    companion's are different people, or share only a family name), so there `companions`
    changes nothing."""
    names = list(names)
    taken = list(taken)
    current = [n for n in names if n.kind == "primary" and not n.removed]
    linked = [p for p, kind in taken if kind == "primary"] if primaries is None else list(primaries)
    several = len(current) + len(set(linked)) >= 2
    found: dict[Any, tuple[str, str]] = {}
    by_origin: set[Any] = set()
    # The companion's sponsor is one of the bill's primaries: when its name fits more than one
    # of them, none is taken for it.
    claims = {
        n.key: p
        for n in (names if several else ())
        if (p := companion_sponsor(n, seats, companions)) is not None
    }
    if len(claims) > 1:
        claims = {}
    for n in names:
        if n.key in claims:
            found[n.key] = (claims[n.key], n.kind)
            continue
        person, via_origin = _match(n, seats)
        if person is not None:
            found[n.key] = (person, n.kind)
            if via_origin:
                by_origin.add(n.key)
    if by_origin:

        def chambers_of(person: str) -> set[str]:
            return {s.chamber_id for s in seats if s.member.person_id == person}

        def known(n: SponsorName) -> set[str]:
            chamber = n.chamber_id or titled_chamber(n.name_raw, seats)
            if chamber:
                return {chamber}
            if n.key in found and n.key not in by_origin:
                return chambers_of(found[n.key][0])
            return set()

        for key in list(by_origin):
            own = next(n for n in names if n.key == key)
            origin = own.origin_chamber_id
            others = [known(n) for n in current if n.key != key]
            others += [chambers_of(p) for p in linked]
            if any(not c or origin in c for c in others):
                del found[key]
    twice = Counter(found.values())
    blocked = set(taken)
    return {
        k: p for k, (p, kind) in found.items() if twice[(p, kind)] == 1 and (p, kind) not in blocked
    }


SESSION_SEATS = """
select r.chamber_id, r.start_date, r.end_date, p.id::text, p.full_name, p.given_name,
       p.family_name, r.party, upper(coalesce(substring(r.seat_label from '^([A-Za-z]{2}),'),
       substring(d.code from '^([A-Za-z]{2})-'))), d.code,
       array(select o.name from core.person_other_names o where o.person_id = p.id)
  from core.sessions x
  join core.chambers c on c.jurisdiction_id = x.jurisdiction_id
  join core.person_roles r on r.chamber_id = c.id
  join core.people p on p.id = r.person_id and p.merged_into is null
  left join core.districts d on d.id = r.district_id
 where x.id = %s::uuid
   and (x.end_date is null or r.start_date <= x.end_date
        or (not r.start_known and not exists (
              select 1 from core.person_roles o
               where o.person_id = r.person_id and o.id <> r.id and o.start_date < r.start_date
                 and coalesce(o.end_date, r.start_date) > x.end_date)))
   and (x.start_date is null or r.end_date is null or r.end_date > x.start_date)
"""


def session_seats(cur: Any, session_id: Any) -> list[Seat]:
    """Every role held in the session's jurisdiction during the session."""
    cur.execute(SESSION_SEATS, (str(session_id),))
    return [
        Seat(ch, start, end, member(pid, full, given, family, party, state, code, others))
        for ch, start, end, pid, full, given, family, party, state, code, others in cur.fetchall()
    ]


JURISDICTION_COMMITTEES = (
    "select id::text, chamber_id, name, active from core.committees"
    " where jurisdiction_id = %s and parent_id is null"
)


def jurisdiction_committees(cur: Any, jurisdiction_id: str) -> list[Committee]:
    """The jurisdiction's committees (not subcommittees), for sponsor names."""
    cur.execute(JURISDICTION_COMMITTEES, (jurisdiction_id,))
    return [Committee(*r) for r in cur.fetchall()]


OPEN_SPONSORS = """
select s.id::text, s.bill_id::text, s.name_raw, s.kind, s.added_on, b.session_id::text,
       b.origin_chamber_id, b.jurisdiction_id, s.removed_on is not null
  from core.bill_sponsors s join core.bills b on b.id = s.bill_id
 where s.bill_id = any(%s::uuid[]) and s.person_id is null and s.committee_id is null
   and s.entity = 'person'
"""


# The primary sponsors of each bill's companions in another chamber (decision 0381), both ways
# round (a relation either bill wrote): (bill, companion, companion's origin chamber, sponsor
# row, person, name, sponsorship date, removed).
COMPANION_PRIMARIES = """
select x.bill_id::text, c.id::text, c.origin_chamber_id, s.id::text, s.person_id::text,
       s.name_raw, s.added_on, s.removed_on is not null
  from (select r.bill_id, r.related_bill_id as other from core.bill_relations r
         where r.bill_id = any(%s::uuid[]) and r.kind = 'companion'
           and r.related_bill_id is not null
        union
        select r.related_bill_id, r.bill_id from core.bill_relations r
         where r.related_bill_id = any(%s::uuid[]) and r.kind = 'companion') x
  join core.bills b on b.id = x.bill_id
  join core.bills c on c.id = x.other and c.session_id = b.session_id
   and c.origin_chamber_id is distinct from b.origin_chamber_id
  join core.bill_sponsors s on s.bill_id = c.id and s.kind = 'primary'
   and s.entity = 'person' and s.committee_id is null
"""


def companion_primaries(
    cur: Any, bill_ids: Sequence[str], seats: Sequence[Seat]
) -> dict[str, set[str]]:
    """Bill id -> the persons who are the own prime sponsors of its companions in the other
    chamber of the same session (decision 0381): a current primary of the companion, linked,
    or linked now by the matcher (decisions 0374 and 0379, with no companion rule of its own),
    who sits in the companion's origin chamber. `seats` are the session's."""
    ids = sorted({str(b) for b in bill_ids})
    if not ids:
        return {}
    cur.execute(COMPANION_PRIMARIES, (ids, ids))
    rows = cur.fetchall()
    by_companion: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    bills: dict[str, set[str]] = defaultdict(set)
    for bill, companion, origin, row, person, name, added, removed in rows:
        bills[companion].add(bill)
        by_companion[companion].append((origin, row, person, name, added, removed))
    out: dict[str, set[str]] = defaultdict(set)
    for companion, sponsors in by_companion.items():
        origin = sponsors[0][0]
        persons = {p for _, _, p, _, _, removed in sponsors if p and not removed}
        names = [
            SponsorName(row, name, "primary", None, added, origin, removed)
            for _, row, p, name, added, removed in sponsors
            if not p
        ]
        taken = [(p, "primary") for p in persons]
        persons |= set(match_sponsors(names, seats, taken, persons).values())
        own = {
            p
            for p in persons
            if any(s.member.person_id == p and s.chamber_id == origin for s in seats)
        }
        for bill in bills[companion]:
            out[bill] |= own
    return dict(out)


def link_bill_sponsors(
    cur: Any, bill_ids: Sequence[Any], *, dry_run: bool = False, people: bool = True
) -> dict[str, int]:
    """Link these bills' stored sponsors that have no person and no committee: a person by the
    matcher (unless `people` is false: the writer just matched them), else a committee by name,
    else class a body as 'committee' or 'office'. Quiet: no event and no change to `changed_at`
    (decision 0102). Returns the rows changed, by kind of change."""
    from kestrel_ingest.pipeline.commit import set_sponsor_bodies, set_sponsor_people

    out = {"sponsors_linked": 0, "sponsors_to_committees": 0, "sponsors_classed": 0}
    ids = sorted({str(b) for b in bill_ids})
    if not ids:
        return out
    cur.execute(OPEN_SPONSORS, (ids,))
    rows = cur.fetchall()
    if not rows:
        return out
    taken: dict[str, set[tuple[str, str]]] = defaultdict(set)
    primaries: dict[str, set[str]] = defaultdict(set)
    if people:
        cur.execute(
            "select bill_id::text, person_id::text, kind, removed_on is null"
            " from core.bill_sponsors where bill_id = any(%s::uuid[]) and person_id is not null",
            (sorted({r[1] for r in rows}),),
        )
        for bill, person, kind, current in cur.fetchall():
            taken[bill].add((person, kind))
            if current and kind == "primary":
                primaries[bill].add(person)
    by_bill: dict[str, list[tuple[Any, ...]]] = defaultdict(list)
    for r in rows:
        by_bill[r[1]].append(r)
    seats: dict[str, list[Seat]] = {}
    committees: dict[str, list[Committee]] = {}
    links: list[tuple[str, str]] = []
    bodies: list[tuple[str, str | None, str]] = []
    # A bill with two or more current primaries, one of them open, may be settled by its
    # companion's sponsor (decision 0381): read once per session for the batch.
    companions: dict[str, set[str]] = {}
    if people:
        several: dict[str, list[str]] = defaultdict(list)
        for bill, sponsors in by_bill.items():
            current = sum(1 for r in sponsors if r[3] == "primary" and not r[8])
            if current and current + len(primaries[bill]) >= 2:
                several[sponsors[0][5]].append(bill)
        for session, bills in several.items():
            if session not in seats:
                seats[session] = session_seats(cur, session)
            companions.update(companion_primaries(cur, bills, seats[session]))
    for bill, sponsors in by_bill.items():
        session, origin, jurisdiction = sponsors[0][5], sponsors[0][6], sponsors[0][7]
        found: dict[Any, str] = {}
        if people:
            if session not in seats:
                seats[session] = session_seats(cur, session)
            names = [
                SponsorName(r[0], r[2], r[3], None, r[4], origin, bool(r[8])) for r in sponsors
            ]
            found = match_sponsors(
                names, seats[session], taken[bill], primaries[bill], companions.get(bill, set())
            )
            links.extend(found.items())
        if jurisdiction not in committees:
            committees[jurisdiction] = jurisdiction_committees(cur, jurisdiction)
        for r in sponsors:
            if r[0] in found:
                continue
            kind = body_kind(r[2])
            committee = pick_committee(r[2], committees[jurisdiction], origin)
            if committee is not None:
                bodies.append((r[0], committee, "committee"))
            elif kind is not None:
                bodies.append((r[0], None, kind))
    out["sponsors_to_committees"] = sum(1 for _, c, _ in bodies if c is not None)
    out["sponsors_classed"] = sum(1 for _, c, _ in bodies if c is None)
    if dry_run:
        out["sponsors_linked"] = len(links)
        return out
    out["sponsors_linked"] = set_sponsor_people(cur, links)
    set_sponsor_bodies(cur, bodies)
    return out


# --- after a roster change, and the one-off catch-up ----------------------------------------------

BATCH = 500  # votes or bills per statement and commit
SCAN = 2000  # vote or bill ids per statement when finding the open ones (K-255)

# Each lookup first takes the chambers' vote or bill ids through their own index
# (votes_chamber_date, bills_jur_stage), then reads casts or sponsors `SCAN` ids a statement
# through the index by vote or bill. One join over all of core.vote_casts ran a seq scan of the
# whole table for every jurisdiction and hit the 2-minute statement timeout on Utah (K-255).
_CHAMBER_VOTES = """
select id::text from core.votes
 where chamber_id = any(%s) and (%s::date is null or voted_on >= %s::date)
"""
_LIVE_VOTES = """
select id::text from core.votes
 where chamber_id = any(%s) and removed_at is null and (%s::date is null or voted_on >= %s::date)
"""
_OPEN_VOTES = """
select distinct vote_id::text from core.vote_casts
 where person_id is null and vote_id = any(%s::uuid[])
"""
_CHAMBER_BILLS = """
select b.id::text from core.bills b join core.sessions x on x.id = b.session_id
 where b.jurisdiction_id in (select jurisdiction_id from core.chambers where id = any(%s))
   and (%s::date is null or x.end_date is null or x.end_date >= %s::date)
"""
_OPEN_BILLS = """
select distinct bill_id::text from core.bill_sponsors
 where person_id is null and committee_id is null and entity = 'person'
   and bill_id = any(%s::uuid[])
"""
_UNFILLED = """
select vote_id::text, count(*) from core.vote_casts
 where person_id is not null and (party_at_vote is null or district_at_vote is null)
   and vote_id = any(%s::uuid[])
 group by vote_id
"""


def _scan(cur: Any, ids_sql: str, rows_sql: str, params: tuple[Any, ...]) -> list[tuple[Any, ...]]:
    """The rows `rows_sql` returns for the ids `ids_sql` selects, `SCAN` ids a statement."""
    cur.execute(ids_sql, params)
    ids = sorted(r[0] for r in cur.fetchall())
    out: list[tuple[Any, ...]] = []
    for i in range(0, len(ids), SCAN):
        cur.execute(rows_sql, (ids[i : i + SCAN],))
        out.extend(tuple(r) for r in cur.fetchall())
    return out


def open_votes(cur: Any, chambers: Sequence[str], since: date | None) -> list[str]:
    """The live votes (on or after `since`) in these chambers with a cast not linked to a
    person, sorted."""
    params = (list(chambers), since, since)
    return sorted(r[0] for r in _scan(cur, _LIVE_VOTES, _OPEN_VOTES, params))


@dataclass(frozen=True)
class Span:
    """Days in one chamber over which a people import changed who sat or what they are
    called (K-710, decision 0691): from `start` up to, not including, `end`. `date.min` and
    `date.max` are no bound."""

    chamber_id: str
    start: date
    end: date


def role_spans(roles: Iterable[tuple[str, date, date | None, bool]]) -> list[Span]:
    """The spans over which these roles, (chamber, start, end, start known), seat their
    member as the name matcher reads a role (`cast_names._MEMBERS`): up to the end, or with no
    bound while it is held, and from the start, or with no bound when the source did not give
    it, since such a role reaches back to the member's earlier role (decision 0334)."""
    return [Span(c, s if known else date.min, e or date.max) for c, s, e, known in roles]


def merge_spans(spans: Iterable[Span], chambers: Sequence[str], since: date | None) -> list[Span]:
    """These spans in `chambers`, cut to start no earlier than `since`, with the spans of one
    chamber that overlap or touch joined; sorted by chamber and start."""
    floor = since or date.min
    out: list[Span] = []
    for s in sorted(spans, key=lambda s: (s.chamber_id, s.start)):
        if s.chamber_id not in chambers:
            continue
        start = max(s.start, floor)
        if start >= s.end:
            continue
        last = out[-1] if out else None
        if last is not None and last.chamber_id == s.chamber_id and start <= last.end:
            out[-1] = Span(last.chamber_id, last.start, max(last.end, s.end))
        else:
            out.append(Span(s.chamber_id, start, s.end))
    return out


# The live votes in each span, through votes_chamber_date: one range read per span.
_SPAN_VOTES = """
select v.id::text
  from unnest(%s::text[], %s::date[], %s::date[]) as s(chamber_id, start_on, end_on)
  join core.votes v on v.chamber_id = s.chamber_id
       and v.voted_on >= s.start_on and v.voted_on < s.end_on
 where v.removed_at is null
"""


def open_votes_in(cur: Any, spans: Sequence[Span]) -> list[str]:
    """The live votes dated in these spans (`merge_spans`: no two overlap) with a cast not
    linked to a person, sorted. No statement for no span."""
    if not spans:
        return []
    params = (
        [s.chamber_id for s in spans],
        [s.start for s in spans],
        [s.end for s in spans],
    )
    return sorted(r[0] for r in _scan(cur, _SPAN_VOTES, _OPEN_VOTES, params))


def open_bills(cur: Any, chambers: Sequence[str], since: date | None) -> list[str]:
    """The bills of these chambers' jurisdictions (whose session ran on or after `since`) with a
    person sponsor not yet linked, sorted."""
    params = (list(chambers), since, since)
    return sorted(r[0] for r in _scan(cur, _CHAMBER_BILLS, _OPEN_BILLS, params))


def unfilled_casts(cur: Any, chambers: Sequence[str], since: date | None) -> list[tuple[str, int]]:
    """(vote id, casts) for the votes (on or after `since`) in these chambers with a linked cast
    missing party or district, sorted by vote id."""
    params = (list(chambers), since, since)
    rows = _scan(cur, _CHAMBER_VOTES, _UNFILLED, params)
    return sorted(((v, int(n)) for v, n in rows), key=lambda r: r[0])


def earliest(since: date | None, roles: Iterable[Any]) -> date | None:
    """The earlier of `since` and the first `start_date` among `roles`: how far back a people
    import relinks after it adds or changes a member. A role whose start the source did not
    give reaches back with no bound (`date.min`), as the matcher counts it (decision 0334)."""
    starts: list[date] = [
        r.start_date if getattr(r, "start_known", True) else date.min
        for r in roles
        if r.start_date is not None
    ]
    if not starts:
        return since
    first = min(starts)
    return first if since is None else min(since, first)


def relink_chambers(
    conn: Any,
    chambers: Sequence[str],
    since: date | None = None,
    *,
    spans: Sequence[Span] | None = None,
    commit: bool = False,
    dry_run: bool = False,
    fill: bool = False,
) -> dict[str, int]:
    """Link the unlinked casts (of votes on or after `since`) and sponsors (of bills whose
    session ran on or after `since`) in these chambers' jurisdictions, `BATCH` votes or bills a
    statement. A people import calls it after it added or changed a member, in the same run.
    With `fill`, also fill party and district on linked casts missing either (the catch-up),
    at most `cast_parties.MAX_CASTS` casts an update. With `commit`, each batch commits (the
    production runs, decision 0273); with `dry_run`, each rolls back. Writes no events.

    `spans` (K-710, decision 0691): the chambers and days whose seated members the import
    changed, before or after its write (`role_spans`). Casts are then relinked only on the
    live votes dated in them (and on or after `since`): a cast's match reads only the members
    seated in its vote's chamber on its date and the vote's own casts, and every cast was tried
    against the roster it was written or last relinked under, so no other vote can link
    anything new. Sponsors are still relinked from `since` across the jurisdiction (the
    decision says why). No span means nothing changed: nothing is read. None (the catch-up and
    the Washington roster) relinks every vote from `since`."""
    from kestrel_ingest.people.cast_parties import MAX_CASTS, batches
    from kestrel_ingest.pipeline.cast_names import link_cast_names
    from kestrel_ingest.pipeline.commit import drop_stored_repeats, fill_missing_cast_roles

    counts: Counter[str] = Counter()
    chamber_list = list(chambers)
    if spans is not None and not spans:
        return {}

    def done() -> None:
        if dry_run:
            conn.rollback()
        elif commit:
            conn.commit()

    if spans is None:
        votes = open_votes(conn.cursor(), chamber_list, since)
    else:
        votes = open_votes_in(conn.cursor(), merge_spans(spans, chamber_list, since))
    for i in range(0, len(votes), BATCH):
        batch = votes[i : i + BATCH]
        # A cast the source printed twice blocks both copies; drop the stored copy first.
        counts["repeat_casts_dropped"] += drop_stored_repeats(conn.cursor(), batch, dry_run=dry_run)
        counts["casts_linked"] += link_cast_names(conn.cursor(), batch, dry_run=dry_run)
        done()
    bills = open_bills(conn.cursor(), chamber_list, since)
    for i in range(0, len(bills), BATCH):
        counts.update(link_bill_sponsors(conn.cursor(), bills[i : i + BATCH], dry_run=dry_run))
        done()
    if fill:
        pairs = unfilled_casts(conn.cursor(), chamber_list, since)
        for batch in batches(pairs, MAX_CASTS):
            if dry_run:
                counts["casts_filled"] += sum(n for v, n in pairs if v in set(batch))
                continue
            counts["casts_filled"] += fill_missing_cast_roles(conn.cursor(), batch)
            done()
    return {k: v for k, v in counts.items() if v}


def main(argv: list[str] | None = None) -> int:
    from kestrel_ingest.backfill.seed import BY_ABBR, STATES, US_CHAMBERS, state_chambers
    from kestrel_ingest.db import connect

    args = sys.argv[1:] if argv is None else argv
    dry_run = "--dry-run" in args
    codes = [a.lower() for a in args if a != "--dry-run"]
    if codes in ([], ["all"]):
        codes = [s.abbr for s in STATES] + ["us"]
    unknown = [c for c in codes if c not in BY_ABBR and c != "us"]
    if unknown:
        print(
            f"usage: legislators [--dry-run] [all | state ...]; unknown: {unknown}", file=sys.stderr
        )
        return 2
    url = os.environ.get("KESTREL_NORMALIZER_DATABASE_URL")
    if not url:
        print("KESTREL_NORMALIZER_DATABASE_URL is not set (see .env.example)", file=sys.stderr)
        return 2
    # A session-level timeout for the whole run, so this keeps the session pooler (decision 0340).
    conn = connect(url, session=True)
    try:
        conn.cursor().execute("set statement_timeout = '2min'")
        conn.commit()
        for code in codes:
            chambers = US_CHAMBERS if code == "us" else state_chambers(BY_ABBR[code])
            ids = [c.id for c in chambers]
            print(
                code,
                relink_chambers(conn, ids, commit=True, dry_run=dry_run, fill=True),
                flush=True,
            )
    finally:
        conn.rollback()
        conn.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
