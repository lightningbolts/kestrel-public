"""The bulk files each K-04 source reads (spec section 2). URLs only; no parsing here."""

from __future__ import annotations

import json
import re
from collections.abc import Callable

from kestrel_ingest.backfill.seed import FIPS_TO_POSTAL

GOVINFO = "https://www.govinfo.gov/bulkdata/BILLSTATUS"
BILL_TYPES = ("hr", "s", "hjres", "sjres", "hconres", "sconres", "hres", "sres")
LEGISLATORS = "https://unitedstates.github.io/congress-legislators"
TIGER = "https://www2.census.gov/geo/tiger"
CENSUS_CD = (
    "https://www2.census.gov/programs-surveys/decennial/2020/data/"
    "{congress}th-congressional-district-summary-file/"
)
CENSUS_PL = (
    "https://www2.census.gov/programs-surveys/decennial/2020/data/01-Redistricting_File--PL_94-171/"
)
PEOPLE_LISTING = "https://api.github.com/repos/openstates/people/contents/data/{state}/legislature"
# New Hampshire's floterial House districts are absent from Census SLDL. NH GRANIT (the state
# GIS office) publishes their 2022 shapes, and RSA 662:5 gives each district's seats (K-606).
NH_FLOTERIAL_URL = (
    "https://nhgeodata.unh.edu/hosting/rest/services/Hosted/APB_ElectoralDistricts/"
    "FeatureServer/9/query?where=1%3D1&outFields=floathse22&returnGeometry=true"
    "&f=geojson&outSR=4269"
)
NH_SEATS_URL = "https://gc.nh.gov/rsa/html/LXIII/662/662-5.htm"


def billstatus_urls(congress: int) -> list[str]:
    return [f"{GOVINFO}/{congress}/{t}/BILLSTATUS-{congress}-{t}.zip" for t in BILL_TYPES]


def legislators_urls() -> list[str]:
    return [f"{LEGISLATORS}/legislators-current.yaml", f"{LEGISLATORS}/legislators-historical.yaml"]


def legislators_committee_urls() -> list[str]:
    return [
        f"{LEGISLATORS}/committees-current.yaml",
        f"{LEGISLATORS}/committee-membership-current.yaml",
    ]


def tiger_cd_urls(year: int, congress: int) -> list[str]:
    return [
        f"{TIGER}/TIGER{year}/CD/tl_{year}_{fips}_cd{congress}.zip"
        for fips in sorted(FIPS_TO_POSTAL)
    ]


def tiger_sld_index(year: int, layer: str) -> str:
    return f"{TIGER}/TIGER{year}/{layer.upper()}/"


def tiger_sld_urls(year: int, layer: str, index_html: bytes, states: set[str] | None) -> list[str]:
    """SLDU or SLDL zips listed in the TIGER directory index, optionally for some states."""
    names = sorted(set(re.findall(rf"tl_{year}_(\d\d)_{layer}\.zip", index_html.decode())))
    base = tiger_sld_index(year, layer)
    out = []
    for fips in names:
        if states is not None and FIPS_TO_POSTAL.get(fips) not in states:
            continue
        out.append(f"{base}tl_{year}_{fips}_{layer}.zip")
    return out


def census_cd_index(congress: int) -> str:
    return CENSUS_CD.format(congress=congress)


def _census_state_dir(postal: str) -> str:
    """A state's directory name in the 2020 Census data tree: its full name with underscores
    ('Washington/', 'District_of_Columbia/', 'Puerto_Rico/')."""
    from kestrel_ingest.backfill.seed import BY_ABBR

    return BY_ABBR[postal].name.replace(" ", "_") + "/"


def _census_states(states: set[str] | None) -> list[str]:
    """Every state, D.C., and Puerto Rico in postal-code order, or the postal codes given."""
    from kestrel_ingest.backfill.seed import BY_ABBR

    return sorted(s for s in (states if states is not None else BY_ABBR) if s in BY_ABBR)


def census_pl_zip_urls(states: set[str] | None) -> list[str]:
    """The PL 94-171 state zips at the Census Bureau's fixed path,
    `<CENSUS_PL><State_Name>/<postal>2020.pl.zip` (decision 0109). The URLs are built, not read
    from the directory index: from the worker server the index came back as a firewall page."""
    return [f"{CENSUS_PL}{_census_state_dir(s)}{s}2020.pl.zip" for s in _census_states(states)]


def census_cd_zip_urls(congress: int, states: set[str] | None) -> list[str]:
    """The summary file state zips, `<index><State_Name>/<postal>2020.cd<NN>.zip`."""
    base = census_cd_index(congress)
    nn = f"{congress % 100:02d}"
    return [f"{base}{_census_state_dir(s)}{s}2020.cd{nn}.zip" for s in _census_states(states)]


def people_listing_url(state: str) -> str:
    return PEOPLE_LISTING.format(state=state)


def nh_floterial_urls() -> list[str]:
    """The RSA 662:5 seats page, then NH GRANIT's floterial shapes; run after tiger-sld."""
    return [NH_SEATS_URL, NH_FLOTERIAL_URL]


def people_file_urls(listing: bytes) -> list[str]:
    """The raw YAML URLs in a GitHub contents listing of data/<state>/legislature."""
    entries = json.loads(listing)
    return sorted(
        e["download_url"] for e in entries if e.get("type") == "file" and e["name"].endswith(".yml")
    )


Lister = Callable[[bytes], list[str]]
