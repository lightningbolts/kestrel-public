"""The New Mexico Legislature's own pages, `www.nmlegis.gov` (K-147, decision 0382).

`robots.txt` (read 2026-11-30) disallows only `/*.axd` for every agent, with no Crawl-delay, so
the runner keeps the default 1 request per second (AGENTS.md rule 12).

* `LIST`: the Legislation Listing, an ASP.NET WebForms page. A GET returns the search form; one
  postback for a session returns every bill, memorial and resolution of it with its title,
  sponsors and coded action string (`[3] DP/a - PASSED/H (40-29)`), about 1.8 MB for the 812
  measures of 2026. That postback is the change list (decision 0382).
* `bill(...)`: one measure's page, with its dated actions, versions, sponsors and vote links.
* `folder(...)`: an IIS directory listing of a session folder. Each line carries the file's
  modified time and size, so a new vote PDF or a new version shows as a new line.
* `vote(...)`: one roll call PDF from the session's `votes` folder.

The postback needs the `__AntiXsrfToken` cookie the site's ASP.NET template keys its view state
on. The page takes any token the client sends and sets none when one is sent, so the runner sends
a fresh random token with both requests instead of keeping a cookie jar (`antixsrf_cookie`).
"""

from __future__ import annotations

import secrets
from urllib.parse import quote, urlencode

HOST = "https://www.nmlegis.gov"
LIST = f"{HOST}/Legislation/Legislation_List"
FORM_TYPE = "application/x-www-form-urlencoded"

# The session folders the runner lists (decision 0382): the roll calls, which the listing's
# action string does not always show at once, and the final versions, posted after the session
# when the listing may not change. Committee substitutes and amendments in context move the
# action string, so their folders are not listed. (The fixtures keep all five listings recorded.)
VOTES = "votes"
FINAL = "final"
FOLDERS = (VOTES, FINAL)


def antixsrf_cookie() -> dict[str, str]:
    return {"Cookie": f"__AntiXsrfToken={secrets.token_hex(16)}"}


def session_folder(year: int) -> str:
    """'26 Regular': the folder name of a regular session."""
    return f"{year % 100:02d} Regular"


def session_name(year: int) -> str:
    """'2026 Regular': the session's name in the listing's drop-down."""
    return f"{year} Regular"


def list_form(hidden: dict[str, str], session_value: str) -> bytes:
    """The postback body: one session, every category, 2,000 rows a page (the most offered)."""
    fields = {
        "__EVENTTARGET": "",
        "__EVENTARGUMENT": "",
        **hidden,
        "ctl00$MainContent$ddlSessionStart": session_value,
        "ctl00$MainContent$ddlSessionEnd": session_value,
        "ctl00$MainContent$chkSearchBills": "on",
        "ctl00$MainContent$chkSearchMemorials": "on",
        "ctl00$MainContent$chkSearchResolutions": "on",
        "ctl00$MainContent$ddlResultsPerPage": "2000",
        "ctl00$MainContent$btnSearch": "Go",
    }
    return urlencode(fields).encode()


def bill(year: int, bill_type: str, number: int) -> str:
    """'HJM', 2 -> chamber=H&legType=JM&legNo=2&year=26."""
    return (
        f"{HOST}/Legislation/Legislation?chamber={bill_type[0]}&legType={bill_type[1:]}"
        f"&legNo={number}&year={year % 100:02d}"
    )


def folder(year: int, name: str) -> str:
    return f"{HOST}/Sessions/{quote(session_folder(year))}/{quote(name)}/"


def file(year: int, folder_name: str, name: str) -> str:
    return f"{HOST}/Sessions/{quote(session_folder(year))}/{quote(folder_name)}/{quote(name)}"


def vote(year: int, name: str) -> str:
    return file(year, VOTES, name)
