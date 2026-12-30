"""The cross-check for the block counts in `blocks.py` (decision 0084). It writes nothing.

Source: the 2020 Census 119th Congressional District Summary File (CD119), a free bulk file from
the Census Bureau with no key. It is the 2020 census retabulated to the districts of the 119th
Congress and the 2024 state legislative plans: one zip per state, D.C., and Puerto Rico, such as
`.../119th-congressional-district-summary-file/Washington/wa2020.cd19.zip`.

- Only the zip's geographic header (`wageo2020.cd19`) is read. It is pipe-delimited in the
  layout every 2020 Census product shares (GEO_FIELDS), and its POP100 field is the census count
  of each geography. The data segments are not needed.
- Summary levels 500 (congressional district), 610 (state senate), and 620 (state house) are
  kept, whole geographies only (GEOCOMP '00'). A record's GEOCODE is the TIGER GEOID.
- **The plan check.** A count is compared only when its chamber and GEOID match and the stored
  shape has the same area as the geography the count is for: ST_Area of the TIGER shape within
  AREA_TOLERANCE of the record's land plus water area. A district redrawn after the file's plans
  keeps its number but not its area, so it is skipped. TIGER internal points are not a usable
  check: they move between TIGER vintages for districts that did not change.
- For each matched district the stored block sum must equal the file's count, or come within
  CHECK_TOLERANCE of it. A larger gap, or a matched district with no stored count, is logged.
"""

from __future__ import annotations

import io
import re
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from typing import Any

from kestrel_ingest.backfill.rawstore import RawObject
from kestrel_ingest.backfill.runs import Run
from kestrel_ingest.backfill.seed import FIPS_TO_POSTAL
from kestrel_ingest.districts.tiger import UNDEFINED, sld_chamber

# The 2020 Census geographic header record layout (the same in every 2020 product, per the
# CD119 README), in file order.
GEO_FIELDS = (
    "FILEID STUSAB SUMLEV GEOVAR GEOCOMP CHARITER CIFSN LOGRECNO GEOID GEOCODE REGION DIVISION"
    " STATE STATENS COUNTY COUNTYCC COUNTYNS COUSUB COUSUBCC COUSUBNS SUBMCD SUBMCDCC SUBMCDNS"
    " ESTATE ESTATECC ESTATENS CONCIT CONCITCC CONCITNS PLACE PLACECC PLACENS TRACT BLKGRP BLOCK"
    " AIANHH AIHHTLI AIANHHFP AIANHHCC AIANHHNS AITS AITSFP AITSCC AITSNS TTRACT TBLKGRP ANRC"
    " ANRCCC ANRCNS CBSA MEMI CSA METDIV NECTA NMEMI CNECTA NECTADIV CBSAPCI NECTAPCI UA UATYPE"
    " UR CD116 CD118 CD119 CD120 CD121 SLDU18 SLDU22 SLDU24 SLDU26 SLDU28 SLDL18 SLDL22 SLDL24"
    " SLDL26 SLDL28 VTD VTDI ZCTA SDELM SDSEC SDUNI PUMA AREALAND AREAWATR BASENAME NAME FUNCSTAT"
    " GCUNI POP100 HU100 INTPTLAT INTPTLON LSADC PARTFLAG UGA"
).split()
LAYERS = {"500": "cd", "610": "sldu", "620": "sldl"}
GEO_MEMBER = re.compile(r"^[a-z]{2}geo2020\.cd\d\d$")
# Unchanged districts match to within 0.03% between TIGER vintages; a redrawn district in the
# sample states (Mississippi's 2025 remedial plans) was off by 0.15% or more.
AREA_TOLERANCE = 0.001
# A block sum may differ from the file's count where a later TIGER vintage moved a boundary line
# across a block's internal point. In the all-state dry run the largest gap was 1.08% (a
# Minnesota House district); see decision 0084.
CHECK_TOLERANCE = 0.015
# The Census Bureau's firewall answers a refused request with HTTP 200 and a short HTML page
# titled "Request Rejected" (decision 0109).
REJECTED = b"Request Rejected"
ZIP_MAGIC = b"PK\x03\x04"
CSV_HEADER = b"SUMLEV,"  # the first column of every Vintage 2025 estimates file


def payload_problem(url: str, payload: bytes) -> str | None:
    """Why a Census payload is not the file its URL names, or None when it is. A zip must be a
    zip and an estimates file must start with its header; a firewall page is neither."""
    head = payload[:4096]
    if REJECTED in head:
        return f"refused: a {len(payload)}-byte 'Request Rejected' page from the Census firewall"
    if url.endswith(".zip") and not payload.startswith(ZIP_MAGIC):
        kind = "an HTML page" if head.lstrip()[:1] == b"<" else "not a zip"
        return f"not the Census file: {kind}, {len(payload)} bytes"
    if url.endswith(".csv") and not payload.lstrip(b"\xef\xbb\xbf").startswith(CSV_HEADER):
        return f"not the Census file: no SUMLEV header, {len(payload)} bytes"
    return None


@dataclass(frozen=True)
class Count:
    chamber_id: str
    geoid: str
    name: str
    population: int
    area_m2: int  # land plus water


def parse_geo(payload: bytes) -> Iterator[Count]:
    """The district counts in one state's summary file zip."""
    z = zipfile.ZipFile(io.BytesIO(payload))
    members = [n for n in z.namelist() if GEO_MEMBER.match(n)]
    if len(members) != 1:
        raise ValueError(f"expected one geographic header, found {members}")
    with z.open(members[0]) as raw:
        for n, line in enumerate(io.TextIOWrapper(raw, encoding="latin-1", newline=""), 1):
            fields = line.rstrip("\r\n").split("|")
            if len(fields) != len(GEO_FIELDS):
                raise ValueError(f"line {n}: {len(fields)} fields, expected {len(GEO_FIELDS)}")
            rec = dict(zip(GEO_FIELDS, fields, strict=True))
            layer = LAYERS.get(rec["SUMLEV"])
            if layer is None or rec["GEOCOMP"] != "00":
                continue
            statefp, geoid = rec["STATE"], rec["GEOCODE"]
            abbr = FIPS_TO_POSTAL.get(statefp)
            if abbr is None or not geoid.startswith(statefp) or UNDEFINED.match(geoid[2:]):
                continue
            yield Count(
                chamber_id="us-lower" if layer == "cd" else sld_chamber(abbr, layer),
                geoid=geoid,
                name=rec["NAME"],
                population=int(rec["POP100"]),
                area_m2=int(rec["AREALAND"]) + int(rec["AREAWATR"]),
            )


def check_count(conn: Any, run: Run, c: Count) -> None:
    """Compare one summary-file count with the stored block sum of each district it matches."""
    cur = conn.cursor()
    cur.execute(
        "select id, population, abs(ST_Area(geom) - %s) / %s from core.districts"
        " where chamber_id = %s and geoid = %s",
        (c.area_m2, max(c.area_m2, 1), c.chamber_id, c.geoid),
    )
    rows = cur.fetchall()
    if not rows:
        run.counts["check_no_district"] += 1
        return
    for _, stored, off in rows:
        if float(off) > AREA_TOLERANCE:
            run.counts["check_plan_differs"] += 1
        elif stored is None:
            run.counts["check_no_count"] += 1
            run.error(f"{c.chamber_id} {c.geoid}", f"no stored count; the file says {c.population}")
        elif stored == c.population:
            run.counts["check_same"] += 1
        else:
            off_by = abs(stored - c.population) / max(c.population, 1)
            run.counts["check_close" if off_by <= CHECK_TOLERANCE else "check_far"] += 1
            run.counts["check_people_moved"] += abs(stored - c.population)
            if off_by > CHECK_TOLERANCE:
                run.error(
                    f"{c.chamber_id} {c.geoid}",
                    f"stored {stored}, the file says {c.population} ({off_by:.4%})",
                )


def check_population(conn: Any, run: Run, raws: list[RawObject]) -> None:
    """The cross-check: read the summary file and write nothing but the run log."""
    for raw in raws:
        if not raw.url.endswith(".zip"):
            continue
        problem = payload_problem(raw.url, raw.payload)
        if problem:
            run.counts["refused"] += 1
            run.error(raw.url, problem)
            continue
        try:
            counts = list(parse_geo(raw.payload))
        except (ValueError, zipfile.BadZipFile) as err:  # one bad state must not stop the rest
            run.error(raw.url, f"{type(err).__name__}: {err}")
            continue
        for c in counts:
            check_count(conn, run, c)
