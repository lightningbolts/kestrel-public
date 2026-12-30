"""New York's consolidated laws from the Senate's Open Legislation API (K-662, decision 0671).

`legislation.nysenate.gov/api/3/laws` lists every law; `/laws/{lawId}?full=true` returns one
whole law with its articles and sections. A full read is the list plus one request per law
(137 on 2026-12-08), so the plan is cheap and no page tree has to be walked. The API needs the
free `NEW_YORK_API_KEY` (decision 0045); without it the plan skips New York and leaves the
stored history alone (rule 1).

The key is added only to the request: a unit's `url` is the raw object's identity and never
holds it. `prepare` is the optional hook the loader calls for the keyed request, and the
recorded error names the key-free URL. The cite is `N.Y. Lab. Law § 296`.
"""

from __future__ import annotations

import json
import re
import sys

from kestrel_ingest.adapters.ny_nysenate import endpoints
from kestrel_ingest.statutes.states import FetchUnit, Parsed, StateNode
from kestrel_ingest.statutes.wa_rcw import Section

API = endpoints.API
LAWS = f"{API}/laws"
OFFICIAL = "https://www.nysenate.gov/legislation/laws"

# The law names and the short form New York's own cites use. The list is not exhaustive; an
# unknown law falls back to a readable abbreviation in the same shape.
LAW_SHORT: dict[str, str] = {
    "abandoned property": "Aband. Prop.",
    "agriculture & markets": "Agric. & Mkts.",
    "alcoholic beverage control": "Alco. Bev. Cont.",
    "banking": "Banking",
    "benevolent orders": "Benev. Orders",
    "business corporation": "Bus. Corp.",
    "civil practice law & rules": "Civ. Prac. Law & Rules",
    "civil rights": "Civ. Rights",
    "civil service": "Civ. Serv.",
    "cooperative corporations": "Coop. Corp.",
    "county": "County",
    "criminal procedure": "Crim. Proc.",
    "domestic relations": "Dom. Rel.",
    "economic development": "Econ. Dev.",
    "education": "Educ.",
    "elder": "Elder",
    "election": "Elec.",
    "energy": "Energy",
    "environmental conservation": "Envtl. Conserv.",
    "executive": "Exec.",
    "family court act": "Fam. Ct. Act",
    "general business": "Gen. Bus.",
    "general city": "Gen. City",
    "general construction": "Gen. Constr.",
    "general municipal": "Gen. Mun.",
    "general obligations": "Gen. Oblig.",
    "insurance": "Ins.",
    "judiciary": "Jud.",
    "labor": "Lab.",
    "mental hygiene": "Ment. Hyg.",
    "municipal home rule": "Mun. Home Rule",
    "not-for-profit corporation": "Not-for-Profit Corp.",
    "parks, recreation and historic preservation": "Parks, Rec. & Hist. Preserv.",
    "penal": "Penal",
    "private housing finance": "Priv. Hous. Fin.",
    "public authorities": "Pub. Auth.",
    "public buildings": "Pub. Bldgs.",
    "public health": "Pub. Health",
    "public housing": "Pub. Hous.",
    "public lands": "Pub. Lands",
    "public officers": "Pub. Off.",
    "public service": "Pub. Serv.",
    "racing, pari-mutuel wagering and breeding": "Racing, Pari-Mutuel Wagering & Breeding",
    "real property": "Real Prop.",
    "real property actions & proceedings": "Real Prop. Acti. & Proc.",
    "real property actions and proceedings": "Real Prop. Acti. & Proc.",
    "real property tax": "Real Prop. Tax",
    "retirement & social security": "Ret. & Soc. Sec.",
    "social services": "Soc. Serv.",
    "state": "State",
    "state finance": "State Fin.",
    "state technology": "State Tech.",
    "surrogate's court procedure": "Surr. Ct. Proc.",
    "tax": "Tax",
    "town": "Town",
    "transportation": "Transp.",
    "transportation corporations": "Transp. Corp.",
    "uniform commercial code": "U.C.C.",
    "vehicle & traffic": "Veh. & Traf.",
    "veterans' services": "Vet. Serv.",
    "village": "Village",
    "volunteer ambulance workers' benefit": "Vol. Amb. Workers' Ben.",
    "volunteer firefighters' benefit": "Vol. Firefighters' Ben.",
    "workers' compensation": "Workers' Comp.",
}

_LEVEL = {
    "article": "art.",
    "chapter": "ch.",
    "subchapter": "subch.",
    "title": "tit.",
    "subtitle": "subtit.",
    "part": "pt.",
    "subpart": "subpt.",
    "division": "div.",
    # Kinds outside `core.statute_nodes.level`'s closed set: stored as a part (K-693, decision
    # 0681), cited by their own label so they never take the law's own cite.
    "subarticle": "subart.",
    "rule": "rule",
    "joint_rule": "joint rule",
    "preamble": "preamble",
    "misc": "misc.",
}
_RULES = {"rule", "joint_rule"}
# The levels `core.statute_nodes` allows; any other kind is stored as a part.
_LEVELS = {"title", "subtitle", "division", "part", "subpart", "chapter", "subchapter", "article"}

_NUM = r"\d+[A-Za-z]?(?:[.-][A-Za-z0-9]+)*"
_OF = re.compile(
    rf"\b(?:Section|Sections|Sec\.?)\s+({_NUM})\s+of\s+(?:the\s+)?"
    r"([A-Z][A-Za-z'’&. ]*?)\s+Law\b",
    re.I,
)
_OF_LIST = re.compile(
    r"\bSections?\s+([0-9A-Za-z.,\sand]{1,120}?)\s+of\s+(?:the\s+)?"
    r"([A-Z][A-Za-z'’&. ]*?)\s+Law\b",
    re.I,
)
_LAW = re.compile(
    rf"\b([A-Z][A-Za-z'’&. ]*?)\s+Law\s*,?\s*(?:§{{1,2}}|sections?|secs?\.?)\s*({_NUM})",
    re.I,
)
_CITE = re.compile(
    rf"\bN\.?\s*Y\.?\s+([A-Z][A-Za-z'’&. ]*?)\s+Law\s*,\s*(?:§{{1,2}}|sections?)\s*({_NUM})",
    re.I,
)
# A bill amends a law by adding a section: "The public service law is amended by adding a new
# section 66-x to read as follows" (K-668).
_NEW_SECTION = re.compile(
    rf"\bthe\s+([A-Z][A-Za-z'’&. ]*?)\s+law\s+(?:is|are)\s+amended\s+by\s+adding\s+a\s+new\s+"
    rf"section\s+({_NUM})\b",
    re.I,
)


def _abbreviate(name: str) -> str:
    words: list[str] = []
    for word in name.split():
        if word in ("and", "&"):
            words.append("&")
        elif len(word) <= 4:
            words.append(word)
        else:
            words.append(f"{word[:4].rstrip('.')}.")
    return " ".join(words) or name


def _law_short(name: str) -> str:
    key = re.sub(r"\s+", " ", name.lower().replace("’", "'")).strip()
    return LAW_SHORT.get(key) or _abbreviate(name)


def _short_from_text(name: str) -> str | None:
    value = name.lower().replace(".", " ").replace("’", "'")
    value = re.sub(r"\s+", " ", value).strip()
    for prefix in ("the ", "new york ", "n y ", "state of new york "):
        value = value.removeprefix(prefix)
    value = value.removesuffix(" law").strip()
    if value in LAW_SHORT:
        return LAW_SHORT[value]
    for short in LAW_SHORT.values():
        key = short.lower().replace(".", " ").replace("’", "'")
        if re.sub(r"\s+", " ", key).strip() == value:
            return short
    return None


def _section(number: str) -> str:
    match = re.match(r"^(.*-)([a-z])$", number)
    return f"{match.group(1)}{match.group(2).upper()}" if match else number


def _cite(short: str, number: str) -> str:
    return f"N.Y. {short} Law § {_section(number)}"


def _body(text: str, heading: str) -> str:
    body = text.strip()
    body = re.sub(r"^\*?\s*§\s*[0-9A-Za-z.\-*]+\s*\.?\s*", "", body, count=1)
    body = re.sub(r"^\*?\s*Section\.?\s*[0-9A-Za-z.\-*]+\s*\.?\s*", "", body, count=1)
    if heading and body.lower().startswith(heading.lower()):
        body = body[len(heading) :].lstrip(" .")
    return " ".join(body.replace("\\n", " ").split())


def _sequence(value: object) -> int:
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, (int, str)):
        try:
            return int(value)
        except ValueError:
            return 0
    return 0


def _children(doc: dict[str, object]) -> list[dict[str, object]]:
    value = doc.get("documents")
    if isinstance(value, dict):
        items = value.get("items")
        return [item for item in items if isinstance(item, dict)] if isinstance(items, list) else []
    if isinstance(value, list):
        return [item for item in value if isinstance(item, dict)]
    return []


def _parse_laws(payload: bytes) -> Parsed:
    try:
        items = json.loads(payload)["result"]["items"]
    except (ValueError, KeyError, TypeError) as err:
        raise ValueError(f"not a law list: {err}") from err
    nodes: list[StateNode] = []
    for item in items:
        law_id = item.get("lawId")
        name = item.get("name")
        if not law_id or not name:
            continue
        short = _law_short(name)
        nodes.append(
            StateNode(
                level="title",
                cite=f"N.Y. {short} Law",
                parent_cite=None,
                sort_key=law_id,
                heading=name,
                official_url=f"{OFFICIAL}/{law_id}",
                depth=0,
            )
        )
    return Parsed(nodes=nodes)


def _parse_law(payload: bytes) -> Parsed:
    try:
        result = json.loads(payload)["result"]
        info = result["info"]
        root = result["documents"]
    except (ValueError, KeyError, TypeError) as err:
        raise ValueError(f"not a law: {err}") from err
    law_id = info.get("lawId") or root.get("lawId")
    name = info.get("name") or root.get("lawName")
    if not law_id or not name:
        raise ValueError("law has no id or name")
    short = _law_short(name)
    root_cite = f"N.Y. {short} Law"
    nodes: list[StateNode] = [
        StateNode(
            level="title",
            cite=root_cite,
            parent_cite=None,
            sort_key="00000000",
            heading=name,
            official_url=f"{OFFICIAL}/{law_id}",
            depth=0,
        )
    ]
    sections: list[Section] = []

    # A rules law numbers its sections again under each rule (CMA: rule 1 § 1, rule 2 § 1), so
    # a section under a rule is cited under it (K-693).
    def visit(doc: dict[str, object], parent: str, depth: int, scope: str | None = None) -> None:
        for child in _children(doc):
            kind = str(child.get("docType") or "").lower()
            number = str(child.get("docLevelId") or child.get("locationId") or "")
            heading = str(child.get("title") or "") or None
            sequence = _sequence(child.get("sequenceNo"))
            location = str(child.get("locationId") or number)
            url = f"{OFFICIAL}/{law_id}/{location}" if location else f"{OFFICIAL}/{law_id}"
            if kind == "section":
                cite = _cite(short, number) if scope is None else f"{scope} § {_section(number)}"
                sections.append(
                    Section(
                        cite=cite,
                        title=heading or "",
                        body=_body(str(child.get("text") or ""), heading or ""),
                        history=None,
                        notes=None,
                    )
                )
                nodes.append(
                    StateNode(
                        level="section",
                        cite=cite,
                        parent_cite=parent,
                        sort_key=f"{sequence:08d}",
                        heading=heading,
                        official_url=url,
                        depth=depth,
                    )
                )
                continue
            label = _LEVEL.get(kind) or kind.replace("_", " ")  # never the law's own cite
            cite = f"{root_cite} {label} {number}".strip() if label else root_cite
            nodes.append(
                StateNode(
                    level=kind if kind in _LEVELS else "part",
                    cite=cite,
                    parent_cite=parent,
                    sort_key=f"{sequence:08d}",
                    heading=heading,
                    official_url=url,
                    depth=depth,
                )
            )
            visit(child, cite, depth + 1, cite if kind in _RULES else scope)

    visit(root, root_cite, 1)
    return Parsed(nodes=nodes, sections=sections)


class NewYorkLaws:
    jurisdiction_id = "ocd-jurisdiction/country:us/state:ny/government"
    abbr = "ny"
    name = "New York Consolidated Laws"
    short = "N.Y. Law"
    prefixes = ("N.Y.", "New York")
    time_zone = "America/New_York"
    home_url = OFFICIAL
    source = "ny-code"
    hosts = ("legislation.nysenate.gov",)

    def prepare(self, unit: FetchUnit) -> tuple[str, dict[str, str]]:
        key = endpoints.api_key()
        if not key:
            return unit.url, unit.request_headers
        return endpoints.keyed(unit.url, key), unit.request_headers

    def plan(self, client: object) -> list[FetchUnit]:
        if not endpoints.api_key():
            print(
                "ny: NEW_YORK_API_KEY is not set; skipping the New York code (rule 1).",
                file=sys.stderr,
            )
            return []
        list_unit = FetchUnit(url=LAWS, kind="laws", group="N.Y. Law")
        fetch = getattr(client, "fetch_unit", None)
        raw = fetch(list_unit, prepare=self.prepare) if fetch else client.get(LAWS)  # type: ignore[attr-defined]
        if raw is None:
            raise RuntimeError(f"no law list at {LAWS}")
        payload = getattr(raw, "payload", raw)
        try:
            items = json.loads(payload)["result"]["items"]
        except (ValueError, KeyError, TypeError) as err:
            raise RuntimeError(f"not a law list: {err}") from err
        units: list[FetchUnit] = []
        for index, item in enumerate(items):
            law_id = item.get("lawId")
            name = item.get("name")
            if not law_id or not name:
                continue
            units.append(
                FetchUnit(
                    url=f"{API}/laws/{law_id}?full=true",
                    kind="law",
                    group=f"N.Y. {_law_short(name)} Law",
                    sort=index,
                )
            )
        return units

    def parse(self, unit: FetchUnit, payload: bytes) -> Parsed:
        if unit.kind == "laws":
            return _parse_laws(payload)
        if unit.kind == "law":
            return _parse_law(payload)
        raise ValueError(f"{unit.kind}: unknown unit")

    def cites_in_text(self, text: str) -> set[str]:
        found: set[str] = set()

        def add(short: str | None, number: str | None) -> None:
            if short and number:
                found.add(_cite(short, number))

        for match in _OF.finditer(text):
            add(_short_from_text(match.group(2)), match.group(1))
        for match in _OF_LIST.finditer(text):
            short = _short_from_text(match.group(2))
            if short:
                for number in re.split(r"\s*(?:,|and)\s*", match.group(1)):
                    if re.fullmatch(_NUM, number):
                        add(short, number)
        for pattern in (_LAW, _CITE):
            for match in pattern.finditer(text):
                add(_short_from_text(match.group(1)), match.group(2))
        for match in _NEW_SECTION.finditer(text):
            add(_short_from_text(match.group(1)), match.group(2))
        return found

    def reference_cites(self, body: str) -> set[str]:
        return self.cites_in_text(body)

    def path_slug(self, cite: str) -> str:
        if " § " in cite:
            head, number = cite.split(" § ", 1)
            for law_id, name in _LAW_IDS.items():
                if head == f"N.Y. {name} Law":
                    return f"{law_id}-{number}"
        for law_id, name in _LAW_IDS.items():
            if cite == f"N.Y. {name} Law":
                return law_id
        return re.sub(r"[^A-Za-z0-9.-]+", "-", cite).strip("-")


# A small reverse map for path slugs; the web registry already holds the full list.
_LAW_IDS = {
    "LAB": "Lab.",
    "CVR": "Civ. Rights",
    "GCN": "Gen. Constr.",
    "EXC": "Exec.",
    "PEN": "Penal",
    "EDN": "Educ.",
    "SOS": "Soc. Serv.",
    "CVS": "Civ. Serv.",
}


CODE = NewYorkLaws()
