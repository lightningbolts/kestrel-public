"""Census Bureau Vintage 2025 population estimates, carried down to 2020 census blocks
(decision 0084).

Sources, free bulk files from the Census Bureau with no key (AGENTS.md rule 1):

- `co-est2025-alldata.csv`: every state (summary level 040) and county (050), with the April 1,
  2020 estimates base (ESTIMATESBASE2020) and the July 1, 2025 estimate (POPESTIMATE2025).
- `sub-est2025.csv`: places and county subdivisions. Kestrel reads the place parts within a
  county (157), the minor civil divisions (061), and the place parts within an MCD (071). The
  file is Latin-1.
- `cc-est2025-agesex-72.csv`: Puerto Rico's municipios, which neither file above has. YEAR 1 is
  the April 1, 2020 base and YEAR 7 is July 1, 2025; POPESTIMATE is the total.

The method, for one state:

1. Each populated 2020 block gets the finest Vintage 2025 area that holds it and has an estimate.
   - In the 20 states with minor civil divisions (any 061 rows), a block in an estimated MCD gets
     the place part within that MCD (071), or else the rest of the MCD outside its place parts.
   - Every other block gets the place part within its county (157), or else the rest of the
     county outside its place parts. In an MCD state that covers places outside every MCD (St.
     Louis, the New York City boroughs) and townships the Census Bureau does not estimate.
   - An MCD or place part that crosses a county line has a row per county under one code; the
     rows are added together.
   - A census designated place has no estimate, so a block in one counts as the rest.
   - The files also carry that rest as a "Balance of" row (place code 99990). Kestrel works it
     out as the parent minus its named parts, which gives the same figure.
   - A part is a piece of a place inside one county or one MCD, so a place that crosses a county
     line is split along it, and no area crosses a county line.
2. The block's raw estimate is its 2020 count times that area's POPESTIMATE2025 ÷
   ESTIMATESBASE2020 (the base, not the 2020 count: the base adds the Census Bureau's later
   corrections). An area with no base, a base of 0, or a rest-of-area whose base or estimate
   falls below 0 uses its parent's ratio (the MCD, then the county's rest, then the county).
3. The raw estimates are scaled within each county so they add to the county's estimate, and
   counties add to the state. Connecticut's Vintage 2025 counties are its nine planning regions,
   which the 2020 blocks do not carry, so a Connecticut block's county is found through its
   county subdivision, which the planning regions are built from.
4. `blocks.py` sums the blocks into districts and rounds each plan by largest remainder, so
   every plan's districts add to the state's Vintage 2025 total.
"""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from typing import Any

POPEST = "https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/"
COUNTIES = POPEST + "counties/totals/co-est2025-alldata.csv"
SUBCOUNTIES = POPEST + "cities/totals/sub-est2025.csv"
PUERTO_RICO = POPEST + "puerto-rico/asrh/cc-est2025-agesex-72.csv"
URLS = (COUNTIES, SUBCOUNTIES, PUERTO_RICO)
VINTAGE = 2025
AS_OF = date(2025, 7, 1)
NO_PLACE = "99999"  # a 2020 block outside every place
BALANCE = "99990"  # the estimates files' "Balance of" row: the county or MCD outside its places
PR = "72"


def _rows(payload: bytes) -> list[dict[str, str]]:
    return list(csv.DictReader(io.StringIO(payload.decode("latin-1"))))


@dataclass
class Area:
    base: int = 0
    est: int = 0

    def ratio(self) -> float | None:
        return self.est / self.base if self.base > 0 and self.est >= 0 else None


def _add(d: dict[Any, Area], key: Any, a: Area) -> None:
    """Add an area under a key. A place or MCD that crosses a county line has one row per county
    under the same code (Chicago's piece in DuPage County has a base of 0), so the pieces add up
    rather than the last one winning."""
    have = d.setdefault(key, Area())
    have.base += a.base
    have.est += a.est


def _rests(parents: dict[str, Area], parts: dict[tuple[str, str], Area]) -> dict[str, float | None]:
    """Each parent's ratio outside its named parts (keys of `parts` are (parent, place))."""
    taken: dict[str, Area] = defaultdict(Area)
    for (parent, place), a in parts.items():
        if place == BALANCE:
            continue  # the file's own rest-of-area row; the sum below gives the same figure
        taken[parent].base += a.base
        taken[parent].est += a.est
    return {
        key: Area(a.base - taken[key].base, a.est - taken[key].est).ratio()
        for key, a in parents.items()
    }


@dataclass
class StateEstimates:
    """One state's areas: counties and their place parts (157) everywhere, and in an MCD state
    also the MCDs (061) and their place parts (071), keyed by county subdivision code."""

    statefp: str
    total: Area = field(default_factory=Area)
    counties: dict[str, Area] = field(default_factory=dict)
    county_parts: dict[tuple[str, str], Area] = field(default_factory=dict)
    county_rest: dict[str, float | None] = field(default_factory=dict)
    mcd: bool = False
    mcds: dict[str, Area] = field(default_factory=dict)
    mcd_county: dict[str, tuple[int, str]] = field(default_factory=dict)  # (base, county)
    mcd_parts: dict[tuple[str, str], Area] = field(default_factory=dict)
    mcd_rest: dict[str, float | None] = field(default_factory=dict)

    def finish(self) -> None:
        """Work out each rest-of-area ratio once every part is in."""
        self.county_rest = _rests(self.counties, self.county_parts)
        self.mcd_rest = _rests(self.mcds, self.mcd_parts)

    def area(self, county: str, cousub: str, place: str) -> tuple[str | None, float | None, str]:
        """A block's Vintage 2025 county, its ratio, and which area the ratio came from:
        'part', 'rest', or 'mcd' for an MCD or its pieces; 'place' or 'county_rest' for a
        piece of a county in an MCD state outside every estimated MCD; 'county'; or 'none'."""
        v_county = self.mcd_county[cousub][1] if cousub in self.mcd_county else None
        v_county = v_county or (county if county in self.counties else None)
        in_place = place != NO_PLACE
        if self.mcd and cousub in self.mcds:
            part = self.mcd_parts.get((cousub, place)) if in_place else None
            if part is not None and (r := part.ratio()) is not None:
                return v_county, r, "part"
            if (r := self.mcd_rest.get(cousub)) is not None:
                return v_county, r, "rest"
            if (r := self.mcds[cousub].ratio()) is not None:
                return v_county, r, "mcd"
        # Outside every estimated MCD: an independent city (St. Louis, the New York City
        # boroughs) or a township the Census Bureau does not estimate.
        part = self.county_parts.get((v_county, place)) if in_place and v_county else None
        if part is not None and (r := part.ratio()) is not None:
            return v_county, r, "place" if self.mcd else "part"
        if v_county and (r := self.county_rest.get(v_county)) is not None:
            return v_county, r, "county_rest" if self.mcd else "rest"
        c = self.counties.get(v_county) if v_county else None
        if c is not None and (r := c.ratio()) is not None:
            return v_county, r, "county"
        return v_county, None, "none"


def parse_vintage(
    counties: bytes, subcounties: bytes, puerto_rico: bytes | None
) -> dict[str, StateEstimates]:
    """Every state's areas, keyed by state FIPS code."""
    out: dict[str, StateEstimates] = {}

    def state(fp: str) -> StateEstimates:
        return out.setdefault(fp, StateEstimates(fp))

    for r in _rows(counties):
        a = Area(int(r["ESTIMATESBASE2020"]), int(r[f"POPESTIMATE{VINTAGE}"]))
        if r["SUMLEV"] == "040":
            state(r["STATE"]).total = a
        elif r["SUMLEV"] == "050":
            state(r["STATE"]).counties[r["COUNTY"]] = a
    for r in _rows(subcounties):
        s = state(r["STATE"])
        a = Area(int(r["ESTIMATESBASE2020"]), int(r[f"POPESTIMATE{VINTAGE}"]))
        if r["SUMLEV"] == "061":
            s.mcd = True
            _add(s.mcds, r["COUSUB"], a)
            # An MCD across a county line belongs to the county that holds most of its people.
            s.mcd_county[r["COUSUB"]] = max(
                s.mcd_county.get(r["COUSUB"], (-1, "")), (a.base, r["COUNTY"])
            )
        elif r["SUMLEV"] == "071":
            _add(s.mcd_parts, (r["COUSUB"], r["PLACE"]), a)
        elif r["SUMLEV"] == "157":
            _add(s.county_parts, (r["COUNTY"], r["PLACE"]), a)
    if puerto_rico is not None:
        pr = state(PR)
        for r in _rows(puerto_rico):
            if r["SUMLEV"] != "050":
                continue
            a = pr.counties.setdefault(r["MUNICIPIO"], Area())
            if r["YEAR"] == "1":
                a.base = int(r["POPESTIMATE"])
            elif r["YEAR"] == str(VINTAGE - 2018):  # YEAR 7 is July 1, 2025
                a.est = int(r["POPESTIMATE"])
        munis = pr.counties.values()
        pr.total = Area(sum(a.base for a in munis), sum(a.est for a in munis))
    for s in out.values():
        s.finish()
    return out


def block_estimates(
    s: StateEstimates, county: list[str], cousub: list[str], place: list[str], pop: list[int]
) -> tuple[list[float], dict[str, int]]:
    """Each block's Vintage 2025 estimate, as a fraction, and a count of the areas used. The
    blocks add to the state's estimate."""
    used: dict[str, int] = defaultdict(int)
    raw: list[float] = []
    where: list[str | None] = []
    for c, cs, pl, p in zip(county, cousub, place, pop, strict=True):
        v_county, ratio, kind = s.area(c, cs, pl)
        used[kind] += 1
        if ratio is None:
            st = s.total.ratio()
            ratio = st if st is not None else 1.0
        raw.append(p * ratio)
        where.append(v_county)
    # Scale within each county to the county's estimate.
    sums: dict[str | None, float] = defaultdict(float)
    for w, e in zip(where, raw, strict=True):
        sums[w] += e
    scale = {w: s.counties[w].est / t if w is not None and t > 0 else 1.0 for w, t in sums.items()}
    est = [e * scale[w] for w, e in zip(where, raw, strict=True)]
    # A block whose county is unknown, or a county with no blocks, leaves the state off its total;
    # scale the whole state to close the gap (logged by the caller through `used`).
    total = sum(est)
    if total > 0 and s.total.est > 0:
        k = s.total.est / total
        est = [e * k for e in est]
    used["no_county"] = sum(1 for w in where if w is None)
    used["county_no_blocks"] = sum(1 for c in s.counties if c not in sums and s.counties[c].est)
    return est, dict(used)


def largest_remainder(values: list[float], target: int) -> list[int]:
    """Whole numbers that add to `target`, each within 1 of its value. Ties go to the earlier
    value, so the result does not depend on summation order beyond 1e-6."""
    floors = [int(v) for v in values]
    left = target - sum(floors)
    order = sorted(range(len(values)), key=lambda i: (-round(values[i] - floors[i], 6), i))
    out = floors[:]
    if left >= 0:
        for i in order[:left]:
            out[i] += 1
    else:  # only when the values add to less than target - len; not expected
        for i in reversed(order[left:]):
            out[i] -= 1
    return out
