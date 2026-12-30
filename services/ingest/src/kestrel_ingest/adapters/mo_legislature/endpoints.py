"""Missouri's official, keyless sources (K-126, decision 0149 MO row, decision 0151).

* The Senate (`www.senate.mo.gov`, robots.txt disallows only `/Trade/` and `/DistrictWebApps/`):
  - `Actions/DailyActions?selectedId=YYYYMMDD&year=&sessiontype=R`, every bill acted on that day,
    Senate bills and House bills alike, with each action's text. This is the change list.
  - `Bills/BillInformation?year=&billid=`, a Senate bill's page, and its `handler=Actions`
    (dated actions, House actions on the bill included) and `handler=BillText` (versions).
  - `Bills/BillList?year=&session=R`, every Senate bill of the session, for the backfill.
* The House (`documents.house.mo.gov/xml/`, `Crawl-delay: 20`; its instructions ask for no poll
  more often than every half hour; the files are rebuilt on the hour):
  - `<code>-BillList.XML` (every House bill), `<code>-CalendarList.XML` (the current daily
    calendar), `<code>-UpcomingHearingList.XML` (hearings from today on), and one
    `<code>-<type><number>.xml` per bill, with dated actions in both chambers.
  - `<code>` is the year's last two digits and the session: `261` is the 2026 regular session.
* The journals (K-350, decision 0421), which print every floor roll call with each member's name:
  - the House's `documents.house.mo.gov/BillTracking/bills<code>/jrnpdf/jrn<NNN>.pdf`, one PDF
    per legislative day, numbered from `jrn001` (the House bill XML links each roll call there);
  - the Senate's list `www.senate.mo.gov/journallist/?SelectedYear=<year>`, which links each
    day's PDF under `/<yy>info/Journals/`.
* `house.mo.gov` itself is never fetched (`Crawl-delay: 120`, and it disallows `/*?`). The Senate
  page links House bills there; the adapter reads the House XML instead.
"""

from __future__ import annotations

from datetime import date, timedelta

from kestrel_ingest.backfill.seed import BY_ABBR, jurisdiction_id

MO = jurisdiction_id(BY_ABBR["mo"])
TZ = "America/Chicago"
SOURCE = "mo-legislature"  # ingest.runs.adapter, ingest.raw_objects.source, source keys
# The journal roll calls (K-350): their own run and raw source, so a bill snapshot (which carries
# no votes) never removes them (precedence.ROLL_CALL_SOURCE).
JOURNAL_SOURCE = "mo-legislature-journal"
UPPER = "mo-upper"
LOWER = "mo-lower"

SENATE = "https://www.senate.mo.gov/BillTracking"
HOUSE = "https://documents.house.mo.gov/xml"
HOUSE_DOCS = "https://documents.house.mo.gov/BillTracking"
SENATE_SITE = "https://www.senate.mo.gov"


def session_year(today: date) -> int:
    """The regular session the day's actions belong to. Prefiling for next year's session opens
    on December 1, and the Senate files those days under the next year (its 2026 day list starts
    on 2025-12-01)."""
    return today.year + 1 if today.month == 12 else today.year


def regular_session(year: int) -> tuple[str, str, date, date]:
    """(identifier, name, start, end) of a year's regular session, named as Open States names
    it. The General Assembly convenes on the first Wednesday after the first Monday of January
    and its regular session ends on May 30 (Missouri Constitution, article III, section 20):
    2027 runs January 6 to May 30, 2027. Bills are prefiled from December 1."""
    first = date(year, 1, 1)
    monday = first + timedelta(days=(0 - first.weekday()) % 7)
    return str(year), f"{year} Regular Session", monday + timedelta(days=2), date(year, 5, 30)


def daily_actions_url(day: date, year: int) -> str:
    return f"{SENATE}/Actions/DailyActions?selectedId={day:%Y%m%d}&year={year}&sessiontype=R"


def senate_list_url(year: int) -> str:
    return f"{SENATE}/Bills/BillList?year={year}&session=R"


def senate_bill_url(year: int, bill_id: int) -> str:
    return f"{SENATE}/Bills/BillInformation?year={year}&billid={bill_id}"


def senate_actions_url(year: int, bill_id: int, bill_type: str, number: int) -> str:
    return (
        f"{SENATE}/Bills/BillInformation?year={year}&billId={bill_id}"
        f"&billPrefix={bill_type}&billSuffix={number}&handler=Actions"
    )


def senate_text_url(year: int, bill_id: int) -> str:
    return f"{SENATE}/Bills/BillInformation?year={year}&billId={bill_id}&handler=BillText"


def house_code(year: int) -> str:
    return f"{year % 100:02d}1"


def house_list_url(year: int) -> str:
    return f"{HOUSE}/{house_code(year)}-BillList.XML"


def house_calendar_url(year: int) -> str:
    return f"{HOUSE}/{house_code(year)}-CalendarList.XML"


def house_hearings_url(year: int) -> str:
    return f"{HOUSE}/{house_code(year)}-UpcomingHearingList.XML"


def house_bill_url(year: int, bill_type: str, number: int) -> str:
    return f"{HOUSE}/{house_code(year)}-{bill_type}{number}.xml"


def house_journal_url(year: int, day: int) -> str:
    """The House journal of the session's `day`th legislative day."""
    return f"{HOUSE_DOCS}/bills{house_code(year)}/jrnpdf/jrn{day:03d}.pdf"


def senate_journal_list_url(year: int) -> str:
    return f"{SENATE_SITE}/journallist/?SelectedYear={year}"
