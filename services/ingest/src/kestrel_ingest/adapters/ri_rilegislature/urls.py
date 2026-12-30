"""The Rhode Island General Assembly's own hosts this adapter reads (K-153).

`status.rilegislature.gov` (bill status) is disallowed by its robots.txt and is never fetched.
`votes.rilegislature.gov` and `webserver.rilegislature.gov` publish no robots.txt (404), so
PoliteClient allows them, at 1 request per second per host (rule 12).
"""

from __future__ import annotations

from datetime import date

VOTES = "https://votes.rilegislature.gov"
TEXT = "https://webserver.rilegislature.gov"
HOUSES = ("House", "Senate")
CHAMBER_ID = {"House": "ri-lower", "Senate": "ri-upper"}


def list_url(house: str) -> str:
    """The chamber's session days of the current session year."""
    return f"{VOTES}/Votes/{house}"


def day_url(house: str, day: date) -> str:
    return f"{VOTES}/Votes/{house}/Session/{day:%Y%m%d}"


def report_url(house: str, report_id: int) -> str:
    return f"{VOTES}/Votes/{house}/Report/{report_id}"


def text_index_url(house: str, year: int) -> str:
    """The text index of a session year. The site spells the Senate folder `Billtext`."""
    yy = f"{year % 100:02d}"
    top = "BillText" if house == "House" else "Billtext"
    return f"{TEXT}/{top}{yy}/{house}Text{yy}/{house}Text{yy}.html"


def text_base(house: str, year: int) -> str:
    """The folder the index's relative links resolve against."""
    return text_index_url(house, year).rsplit("/", 1)[0]
