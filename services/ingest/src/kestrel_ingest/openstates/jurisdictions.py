"""Facts about each jurisdiction the Open States dump covers, kept here instead of importing
Open States code (AGENTS.md rule 22).

`timezone` is the zone of the capital, where the legislature sits; legislative dates use it
(rule 7). Chamber ids follow core.chambers as backfill/seed.py seeds them: '<abbr>-lower',
'<abbr>-upper', and '<abbr>-legislature' for a one-house body, except the DC Council, which is
'dc-council'.
"""

from __future__ import annotations

from dataclasses import dataclass

# One-house chambers whose id is not '<abbr>-legislature' (backfill/seed.py state_chambers).
ONE_HOUSE_SUFFIX = {"dc": "council"}

ET = "America/New_York"
CT = "America/Chicago"
MT = "America/Denver"
PT = "America/Los_Angeles"


@dataclass(frozen=True)
class Jurisdiction:
    abbr: str
    name: str
    kind: str  # core.jurisdictions.kind
    fips: str
    timezone: str
    legislature_name: str
    lower_title: str | None  # member title in the lower house; None for a one-house body
    upper_title: str  # member title in the upper house, or in the one house

    @property
    def id(self) -> str:
        level = {"state": "state", "district": "district", "territory": "territory"}[self.kind]
        return f"ocd-jurisdiction/country:us/{level}:{self.abbr}/government"

    @property
    def unicameral(self) -> bool:
        return self.lower_title is None

    @property
    def one_house_suffix(self) -> str:
        """The chamber id suffix of a one-house body: 'dc-council', 'ne-legislature'."""
        return ONE_HOUSE_SUFFIX.get(self.abbr, "legislature")

    def chamber_id(self, classification: str) -> str | None:
        """The core chamber for an Open States organization classification."""
        if self.unicameral and classification in ("legislature", "upper"):
            return f"{self.abbr}-{self.one_house_suffix}"
        if classification in ("lower", "upper"):
            return f"{self.abbr}-{classification}"
        if classification == "legislature":
            return f"{self.abbr}-joint"
        return None


def _j(
    abbr: str,
    name: str,
    fips: str,
    tz: str,
    body: str,
    lower: str | None = "Representative",
    upper: str = "Senator",
    kind: str = "state",
) -> Jurisdiction:
    return Jurisdiction(abbr, name, kind, fips, tz, f"{name} {body}", lower, upper)


_ASM = "Assembly Member"
_DEL = "Delegate"

JURISDICTIONS = {
    j.abbr: j
    for j in (
        _j("al", "Alabama", "01", CT, "Legislature"),
        _j("ak", "Alaska", "02", "America/Juneau", "Legislature"),
        _j("az", "Arizona", "04", "America/Phoenix", "Legislature"),
        _j("ar", "Arkansas", "05", CT, "General Assembly"),
        _j("ca", "California", "06", PT, "Legislature", _ASM),
        _j("co", "Colorado", "08", MT, "General Assembly"),
        _j("ct", "Connecticut", "09", ET, "General Assembly"),
        _j("de", "Delaware", "10", ET, "General Assembly"),
        _j("dc", "District of Columbia", "11", ET, "Council", None, "Councilmember", "district"),
        _j("fl", "Florida", "12", ET, "Legislature"),
        _j("ga", "Georgia", "13", ET, "General Assembly"),
        _j("hi", "Hawaii", "15", "Pacific/Honolulu", "Legislature"),
        _j("id", "Idaho", "16", "America/Boise", "Legislature"),
        _j("il", "Illinois", "17", CT, "General Assembly"),
        _j("in", "Indiana", "18", "America/Indiana/Indianapolis", "General Assembly"),
        _j("ia", "Iowa", "19", CT, "General Assembly"),
        _j("ks", "Kansas", "20", CT, "Legislature"),
        _j("ky", "Kentucky", "21", ET, "General Assembly"),
        _j("la", "Louisiana", "22", CT, "Legislature"),
        _j("me", "Maine", "23", ET, "Legislature"),
        _j("md", "Maryland", "24", ET, "General Assembly", _DEL),
        _j("ma", "Massachusetts", "25", ET, "General Court"),
        _j("mi", "Michigan", "26", "America/Detroit", "Legislature"),
        _j("mn", "Minnesota", "27", CT, "Legislature"),
        _j("ms", "Mississippi", "28", CT, "Legislature"),
        _j("mo", "Missouri", "29", CT, "General Assembly"),
        _j("mt", "Montana", "30", MT, "Legislature"),
        _j("ne", "Nebraska", "31", CT, "Legislature", None),
        _j("nv", "Nevada", "32", PT, "Legislature", _ASM),
        _j("nh", "New Hampshire", "33", ET, "General Court"),
        _j("nj", "New Jersey", "34", ET, "Legislature", _ASM),
        _j("nm", "New Mexico", "35", MT, "Legislature"),
        _j("ny", "New York", "36", ET, "Legislature", _ASM),
        _j("nc", "North Carolina", "37", ET, "General Assembly"),
        _j("nd", "North Dakota", "38", CT, "Legislative Assembly"),
        _j("oh", "Ohio", "39", ET, "General Assembly"),
        _j("ok", "Oklahoma", "40", CT, "Legislature"),
        _j("or", "Oregon", "41", PT, "Legislative Assembly"),
        _j("pa", "Pennsylvania", "42", ET, "General Assembly"),
        _j("ri", "Rhode Island", "44", ET, "General Assembly"),
        _j("sc", "South Carolina", "45", ET, "General Assembly"),
        _j("sd", "South Dakota", "46", CT, "Legislature"),
        _j("tn", "Tennessee", "47", CT, "General Assembly"),
        _j("tx", "Texas", "48", CT, "Legislature"),
        _j("ut", "Utah", "49", MT, "Legislature"),
        _j("vt", "Vermont", "50", ET, "General Assembly"),
        _j("va", "Virginia", "51", ET, "General Assembly", _DEL),
        _j("wa", "Washington", "53", PT, "Legislature"),
        _j("wv", "West Virginia", "54", ET, "Legislature", _DEL),
        _j("wi", "Wisconsin", "55", CT, "Legislature", _ASM),
        _j("wy", "Wyoming", "56", MT, "Legislature"),
        _j(
            "pr",
            "Puerto Rico",
            "72",
            "America/Puerto_Rico",
            "Legislative Assembly",
            kind="territory",
        ),
    )
}

BY_ID = {j.id: j for j in JURISDICTIONS.values()}
