"""The Hawaii Legislature's pages the adapter reads (K-145, decision 0149 HI row).

Every URL is on `data.capitol.hawaii.gov`, the Legislature's own ASP.NET site. `www.` serves the
same pages but its Cloudflare rules answer 403 to the Kestrel User-Agent, even for robots.txt;
`data.` allows every path the adapter reads (`User-Agent: *`, `Allow: /`, only `*.axd`
disallowed).
"""

from __future__ import annotations

HOST = "https://data.capitol.hawaii.gov"

# The measure types the status reports list, and the chamber that numbers each one. A
# gubernatorial message (GM) is an appointment, not a measure, and is left out.
MEASURE_TYPES: dict[str, str] = {
    "HB": "hi-lower",
    "SB": "hi-upper",
    "HR": "hi-lower",
    "HCR": "hi-lower",
    "SR": "hi-upper",
    "SCR": "hi-upper",
}


def status_report(year: int, measure_type: str) -> str:
    """One page that lists every measure of a type with action this year, and its current
    status line (`active=true`; the full list is twice the size)."""
    return (
        f"{HOST}/advreports/advreport.aspx?year={year}&report=deadline&active=true"
        f"&rpt_type=&measuretype={measure_type.lower()}"
    )


def measure(year: int, measure_type: str, number: int) -> str:
    """A measure's page: its details, full status history (committee votes inline), versions
    and hearing notices."""
    return (
        f"{HOST}/session/measure_indiv.aspx?billtype={measure_type}&billnumber={number}&year={year}"
    )
