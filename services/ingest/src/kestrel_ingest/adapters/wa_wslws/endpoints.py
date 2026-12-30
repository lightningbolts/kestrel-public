"""URLs of the Washington Legislative Web Services calls the adapter uses.

Every call is a plain HTTP GET on an ASMX service that returns XML in the
http://WSLWebServices.leg.wa.gov/ namespace. No key or account is needed.
"""

from __future__ import annotations

from datetime import date
from urllib.parse import urlencode

BASE = "https://wslwebservices.leg.wa.gov"
NS = "http://WSLWebServices.leg.wa.gov/"
# Gubernatorial appointments are numbered from 9000 and have no bill documents.
APPOINTMENT_FLOOR = 9000


def _url(service: str, method: str, **params: str) -> str:
    return f"{BASE}/{service}.asmx/{method}?{urlencode(params)}"


def legislation(biennium: str, number: int) -> str:
    """Every version of one bill (HB 1710, SHB 1710, ...), with titles and current status."""
    return _url("LegislationService", "GetLegislation", biennium=biennium, billNumber=str(number))


def status_changes(biennium: str, number: int, begin: date, end: date) -> str:
    """The bill's history lines with action dates. The source repeats the history once per
    version label, so the parser merges the copies."""
    return _url(
        "LegislationService",
        "GetLegislativeStatusChangesByBillNumber",
        biennium=biennium,
        billNumber=str(number),
        beginDate=begin.isoformat(),
        endDate=end.isoformat(),
    )


def status_changes_by_date(biennium: str, begin: date, end: date) -> str:
    """Every bill's history lines in a date range. Drives changed_since."""
    return _url(
        "LegislationService",
        "GetLegislativeStatusChangesByDateRange",
        biennium=biennium,
        beginDate=begin.isoformat(),
        endDate=end.isoformat(),
    )


def introduced_since(since: date) -> str:
    return _url("LegislationService", "GetLegislationIntroducedSince", sinceDate=since.isoformat())


def legislation_by_year(year: int) -> str:
    """Every bill of one year, with its BillId and Biennium. The live runner's first run lists
    the biennium from the two years' lists."""
    return _url("LegislationService", "GetLegislationByYear", year=str(year))


def committee_meetings(begin: date, end: date) -> str:
    """Committee meetings dated in a range, with AgendaId, Cancelled, and RevisedDate. The live
    runner reads the coming weeks to find new and revised hearings."""
    return _url(
        "CommitteeMeetingService",
        "GetCommitteeMeetings",
        beginDate=begin.isoformat(),
        endDate=end.isoformat(),
    )


def committee_meeting_items(agenda_id: str) -> str:
    """The bills on one meeting's agenda."""
    return _url("CommitteeMeetingService", "GetCommitteeMeetingItems", agendaId=agenda_id)


def sponsors(biennium: str, bill_id: str) -> str:
    return _url("LegislationService", "GetSponsors", biennium=biennium, billId=bill_id)


def roll_calls(biennium: str, number: int) -> str:
    return _url("LegislationService", "GetRollCalls", biennium=biennium, billNumber=str(number))


def hearings(biennium: str, number: int) -> str:
    return _url("LegislationService", "GetHearings", biennium=biennium, billNumber=str(number))


def documents(biennium: str, number: int) -> str:
    """Bill text documents (one per version) with their URLs and creation times."""
    return _url(
        "LegislativeDocumentService",
        "GetDocumentsByClass",
        biennium=biennium,
        documentClass="Bills",
        namedLike=str(number),
    )


def members(biennium: str, agency: str) -> str:
    """Every member of one chamber in a biennium, with party and district. The Id is the
    MemberId that roll calls carry."""
    method = "GetHouseSponsors" if agency == "House" else "GetSenateSponsors"
    return _url("SponsorService", method, biennium=biennium)


def committees(agency: str) -> str:
    """The chamber's active standing committees, with acronyms."""
    method = "GetActiveHouseCommittees" if agency == "House" else "GetActiveSenateCommittees"
    return _url("CommitteeService", method)


def committee_members(agency: str, committee_name: str) -> str:
    return _url(
        "CommitteeService", "GetActiveCommitteeMembers", agency=agency, committeeName=committee_name
    )


def committee_page(agency: str, acronym: str) -> str:
    """The committee's page on leg.wa.gov, which names its chair, vice chairs, and ranking
    members (WSLWS's committee members list carries no titles)."""
    chamber = "house-of-representatives" if agency == "House" else "senate"
    return f"https://leg.wa.gov/about-the-legislature/committees/{chamber}/{acronym.lower()}"


def bill_reports(biennium: str, number: int) -> str:
    """Bill reports: one per committee report, floor passage, and final report, each with an
    HTML copy on lawfilesext."""
    return _url(
        "LegislativeDocumentService",
        "GetDocumentsByClass",
        biennium=biennium,
        documentClass="Bill Reports",
        namedLike=str(number),
    )


def https(url: str) -> str:
    """lawfilesext lists http:// URLs that redirect to https://, so fetch the https one."""
    if url.startswith("http://"):
        url = "https://" + url[len("http://") :]
    return url.replace(" ", "%20")
