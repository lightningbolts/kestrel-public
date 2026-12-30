"""One change check per source, for the lag probe (K-760, decision 0725).

Each fast adapter, the Congress runners and the four Congress hint sources get one `Check`: the
cheapest URL that changes whenever the source would give the adapter work, how to read the
source's own time of the change, and a one-line reason. The probe (`fast.lag_probe`) reads only
these URLs; it never fetches a per-bill page and never writes a row.

Kinds:

* `conditional`: a small change list, feed or day file whose bytes (or ETag/Last-Modified) say
  whether anything changed. Some sources answer no validators, so the probe compares SHA-256;
  the note says so.
* `feed_head`: an RSS, Atom or JSON list whose newest item id tells whether anything changed.
* `modified_since`: an API query that returns items changed after a time.
* `none`: no cheap check that the code shows; the note says why.

URLs may carry `{today}`, `{year}`, `{biennium}`, `{ohio_ga}`, `{iowa_ga}`, `{sc_session}`,
`{va_session}`, `{nj_year}`, `{nd_assembly}` or `{co_session}` placeholders. The probe fills them
from the day it runs in the jurisdiction's own time zone; `today` takes a `strftime` spec
(`{today:%Y%m%d}`). A source whose URL needs a key or an adapter helper uses `build`, a function
of that local day that returns `(public URL, URL sent)` pairs; New York is the only one today,
because its key goes in the URL.
"""

from __future__ import annotations

import os
import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from urllib.parse import quote_plus
from zoneinfo import ZoneInfo

from kestrel_ingest.backfill.seed import BY_ABBR, US
from kestrel_ingest.congress.votes import congress_session
from kestrel_ingest.fast.registry import FAST_ADAPTERS

CONDITIONAL = "conditional"
FEED_HEAD = "feed_head"
MODIFIED_SINCE = "modified_since"
NONE = "none"

KINDS = (CONDITIONAL, FEED_HEAD, MODIFIED_SINCE, NONE)


UrlPair = tuple[str, str]  # (the key-free URL to log, the URL actually requested)


@dataclass(frozen=True)
class Check:
    source: str
    jurisdiction_id: str
    kind: str
    urls: tuple[str, ...] = ()
    timestamp: str | None = None  # last_modified | feed_pubdate | house_floor_actions | zip_stamp
    note: str = ""
    method: str = "get"  # 'head' for a source that only publishes a stamp in its headers
    requires: tuple[str, ...] = ()  # environment variables a keyed source needs
    # A check whose unchanged response is large and has no stable validator costs too many
    # bytes at the probe's pace; it is checked no faster than this many seconds.
    min_every: int | None = None
    build: Callable[[datetime], tuple[UrlPair, ...]] | None = None
    # A body whose own timestamp changes every poll (New York's update feed) says nothing by
    # its bytes; the check reads its items instead: (item digest, item time).
    items: Callable[[bytes], list[tuple[str, str | None]]] | None = None


# Short aliases for the placeholders the probe fills.
_WA = "https://wslwebservices.leg.wa.gov/LegislationService.asmx"
_LIS = "https://lis.blob.core.windows.net/lisfiles"
_STATE = re.compile(r"/(?:state|district):([a-z]{2})/")


def jurisdiction_timezone(jurisdiction_id: str) -> str:
    """The jurisdiction's capital zone (rule 7); Congress is Eastern."""
    if jurisdiction_id == US:
        return "America/New_York"
    found = _STATE.search(jurisdiction_id)
    if found and found.group(1) in BY_ABBR:
        return BY_ABBR[found.group(1)].timezone
    return "UTC"


def local_day(now: datetime, jurisdiction_id: str) -> datetime:
    """`now` in the jurisdiction's zone. A naive time is taken as UTC, never the host's zone."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=UTC)
    return now.astimezone(ZoneInfo(jurisdiction_timezone(jurisdiction_id)))


def _ny_updates(now: datetime) -> tuple[UrlPair, ...]:
    """New York's update feed for the last five minutes, with the legislature's key added.
    `now` is already New York local, which is what Open Legislation's stamps use."""
    from kestrel_ingest.adapters.ny_nysenate import endpoints

    key = endpoints.api_key()
    if not key:
        return ()
    public = endpoints.updates(now - timedelta(minutes=5), now)
    return ((public, endpoints.keyed(public, key)),)


def _ny_items(body: bytes) -> list[tuple[str, str | None]]:
    """New York's update items, read by the adapter's own parser and digest. Its
    `processedDateTime` is New York wall time, so the item time is converted to UTC."""
    from kestrel_ingest.adapters.ny_nysenate.live import digest
    from kestrel_ingest.adapters.ny_nysenate.parse import TZ, update_page

    zone = ZoneInfo(TZ)
    items, _total, _end = update_page(body)
    found: list[tuple[str, str | None]] = []
    for item in items:
        at = datetime.fromisoformat(str(item["processedDateTime"]).replace("Z", "+00:00"))
        if at.tzinfo is None:
            at = at.replace(tzinfo=zone)
        found.append((digest(item), at.astimezone(UTC).isoformat()))
    return found


def check_for(source: str) -> Check | None:
    for check in CHECKS:
        if check.source == source:
            return check
    return None


CHECKS: tuple[Check, ...] = (
    Check(
        "wa-wslws",
        "ocd-jurisdiction/country:us/state:wa/government",
        CONDITIONAL,
        (
            f"{_WA}/GetLegislativeStatusChangesByDateRange"
            "?biennium={biennium}&beginDate={today:%Y-%m-%d}&endDate={today:%Y-%m-%d}",
        ),
        None,
        "Washington: the day-granular status change feed; no validators, so SHA-256 (0020)",
    ),
    Check(
        "or-olis",
        "ocd-jurisdiction/country:us/state:or/government",
        MODIFIED_SINCE,
        (
            "https://api.oregonlegislature.gov/odata/odataservice.svc/MeasureHistoryActions"
            "?$format=json&$orderby=ModifiedDate%20desc&$top=1",
        ),
        None,
        "Oregon: the newest history row's ModifiedDate; one filtered OData request",
    ),
    Check(
        "ut-legislature",
        "ocd-jurisdiction/country:us/state:ut/government",
        CONDITIONAL,
        ("https://le.utah.gov/billlist.jsp?session={year}",),
        None,
        "Utah: billlist.jsp names new bills and versions; no validators, so SHA-256 (0356)",
    ),
    Check(
        "la-legis",
        "ocd-jurisdiction/country:us/state:la/government",
        CONDITIONAL,
        ("https://www.legis.la.gov/legis/BillSearch.aspx?sid={yy}RS",),
        None,
        "Louisiana: the bill search's highest numbers; no validators, so SHA-256 (0478)",
    ),
    Check(
        "wy-wyoleg",
        "ocd-jurisdiction/country:us/state:wy/government",
        MODIFIED_SINCE,
        (
            "https://api.wyoleg.gov/v1/odata/BillInformations"
            "?select=billNum,lastActionDate&filter=Year%20eq%20{year}%20and%20lastActionDate%20ge"
            "%20{today:%Y-%m-%d}T00:00:00Z&orderby=billNum",
        ),
        None,
        "Wyoming: bills whose lastActionDate moved since yesterday; lastActionDate has no time",
    ),
    Check(
        "hi-capitol",
        "ocd-jurisdiction/country:us/state:hi/government",
        CONDITIONAL,
        tuple(
            "https://data.capitol.hawaii.gov/advreports/advreport.aspx"
            f"?year={{year}}&report=deadline&active=true&rpt_type=&measuretype={t}"
            for t in ("hb", "sb", "hr", "hcr", "sr", "scr")
        ),
        None,
        "Hawaii: the six status reports (about 9 MB); no validators, so SHA-256; checked"
        " every 5 minutes at most",
        min_every=300,
    ),
    Check(
        "id-legislature",
        "ocd-jurisdiction/country:us/state:id/government",
        CONDITIONAL,
        ("https://legislature.idaho.gov/sessioninfo/{year}/legislation/",),
        None,
        "Idaho: the 3.5 MB status list; its WordPress frame changes, so only the table counts;"
        " checked every 5 minutes at most",
        min_every=300,
    ),
    Check(
        "us-senate-press",
        US,
        FEED_HEAD,
        (
            "https://www.periodicalpress.senate.gov/wp-json/wp/v2/posts"
            "?categories=37&orderby=modified&order=desc&per_page=2"
            "&_fields=id,date_gmt,modified_gmt,link,title",
        ),
        "feed_pubdate",
        "Senate press gallery: the two latest floor logs; modified_gmt is the source time",
    ),
    Check(
        "us-house-floor",
        US,
        CONDITIONAL,
        ("https://clerk.house.gov/floor/{today:%Y%m%d}.xml",),
        "house_floor_actions",
        "House Clerk: today's floor file; its action times are the letter's own times (0153)",
    ),
    Check(
        "ny-nysenate",
        "ocd-jurisdiction/country:us/state:ny/government",
        MODIFIED_SINCE,
        ("https://legislation.nysenate.gov/api/3/bills/updates",),
        None,
        "New York: the update feed; key NEW_YORK_API_KEY (0045), else the source is skipped",
        requires=("NEW_YORK_API_KEY",),
        build=_ny_updates,
        items=_ny_items,
    ),
    Check(
        "pa-palegis",
        "ocd-jurisdiction/country:us/state:pa/government",
        CONDITIONAL,
        ("https://www.palegis.us/data/file?documentType=BillHistoryData&session={start_year}_0",),
        "zip_stamp",
        "Pennsylvania: the Bill History zip's export stamp in Content-Disposition (0225)",
        method="head",
    ),
    Check(
        "pa-palegis-votes",
        "ocd-jurisdiction/country:us/state:pa/government",
        FEED_HEAD,
        (
            "https://www.palegis.us/house/rss/session/votes",
            "https://www.palegis.us/senate/rss/session/votes",
        ),
        "feed_pubdate",
        "Pennsylvania votes: one RSS item per new roll call",
    ),
    Check(
        "ca-leginfo",
        "ocd-jurisdiction/country:us/state:ca/government",
        CONDITIONAL,
        ("https://downloads.leginfo.legislature.ca.gov/pubinfo_{today:%a}.zip",),
        "last_modified",
        "California: the nightly incremental zip; most days answer 304 (0160); checked every"
        " 5 minutes at most",
        min_every=300,
    ),
    Check(
        "tx-tlo",
        "ocd-jurisdiction/country:us/state:tx/government",
        NONE,
        (),
        None,
        "Texas: the change list is on anonymous FTP; the probe's HTTP client cannot read it",
    ),
    Check(
        "mi-legislature",
        "ocd-jurisdiction/country:us/state:mi/government",
        FEED_HEAD,
        ("https://www.legislature.mi.gov/documents/publications/RssFeeds/billupdate.xml",),
        "feed_pubdate",
        "Michigan: billupdate.xml, rebuilt every 5 minutes in session (0161)",
    ),
    Check(
        "nc-ncleg",
        "ocd-jurisdiction/country:us/state:nc/government",
        FEED_HEAD,
        (
            "https://www.ncleg.gov/Legislation/Bills/ChamberActionsByDay/"
            "{year}/H/{today:%m-%d-%Y}/{today:%m-%d-%Y}/RSS",
            "https://www.ncleg.gov/Legislation/Bills/ChamberActionsByDay/"
            "{year}/S/{today:%m-%d-%Y}/{today:%m-%d-%Y}/RSS",
        ),
        "feed_pubdate",
        "North Carolina: the two chambers' action feeds (0159)",
    ),
    Check(
        "us-schedules",
        US,
        FEED_HEAD,
        (
            "https://www.senate.gov/general/committee_schedules/hearings.xml",
            "https://docs.house.gov/floor/Download.aspx?file=/billsthisweek/{monday:%Y%m%d}/"
            "{monday:%Y%m%d}.xml",
        ),
        "feed_pubdate",
        "Congress schedules: the Senate hearings list and this week's Bills This Week XML (0253)",
    ),
    Check(
        "oh-solar",
        "ocd-jurisdiction/country:us/state:oh/government",
        CONDITIONAL,
        ("https://search-prod.lis.state.oh.us/api/v2/general_assembly_{ohio_ga}/legislation/",),
        None,
        "Ohio: the 6 MB legislation list with each bill's revno; no validators, so SHA-256"
        " (0361); checked every 5 minutes at most",
        min_every=300,
    ),
    Check(
        "nj-njleg-bills",
        "ocd-jurisdiction/country:us/state:nj/government",
        CONDITIONAL,
        ("https://pub.njleg.gov/leg-databases/{nj_year}data/DB{nj_year}_TEXT.zip",),
        "last_modified",
        "New Jersey: the text database rebuilt hourly; an unchanged one answers 304 (0234);"
        " the Legislature's start year, not the calendar year; checked every 5 minutes at most",
        min_every=300,
    ),
    Check(
        "md-mgaleg",
        "ocd-jurisdiction/country:us/state:md/government",
        CONDITIONAL,
        ("https://mgaleg.maryland.gov/{year}RS/misc/billsmasterlist/legislation.json",),
        "last_modified",
        "Maryland: the master list's conditional GET; the floor has its own 15-second check (0254)",
    ),
    Check(
        "al-alison",
        "ocd-jurisdiction/country:us/state:al/government",
        NONE,
        (),
        None,
        "Alabama: the change list is an alChanges GraphQL POST; the probe sends only GET",
    ),
    Check(
        "ma-malegislature-bills",
        "ocd-jurisdiction/country:us/state:ma/government",
        NONE,
        (),
        None,
        "Massachusetts: no change list in the API; tiered re-reads instead (0362)",
    ),
    Check(
        "co-leg",
        "ocd-jurisdiction/country:us/state:co/government",
        CONDITIONAL,
        (
            "https://leg.colorado.gov/bills/bill-search"
            "?sessions%5B%5D={co_session}&sort=field_last_action_date_desc",
        ),
        None,
        "Colorado: ETag changes on every response, so the search page is compared by SHA-256;"
        " the session name is the year's regular session, as the adapter watches it",
    ),
    Check(
        "ks-kslegislature",
        "ocd-jurisdiction/country:us/state:ks/government",
        MODIFIED_SINCE,
        ("https://kslegislature.gov/api/v1/events/?biennium={biennium_ks}&limit=100&offset=0",),
        None,
        "Kansas: events/ newest first names the bills with new actions (0166)",
    ),
    Check(
        "ms-billstatus",
        "ocd-jurisdiction/country:us/state:ms/government",
        CONDITIONAL,
        ("https://billstatus.ls.state.ms.us/{year}/pdf/all_measures/allmsrs.xml",),
        "last_modified",
        "Mississippi: allmsrs.xml with If-Modified-Since; unchanged answers 304 (0157)",
    ),
    Check(
        "ky-lrc",
        "ocd-jurisdiction/country:us/state:ky/government",
        CONDITIONAL,
        (
            "https://apps.legislature.ky.gov/record/{yy}rs/house_proceedings.html",
            "https://apps.legislature.ky.gov/record/{yy}rs/senate_proceedings.html",
        ),
        None,
        "Kentucky: the two proceedings pages; no validators, so SHA-256 (0238)",
    ),
    Check(
        "mo-legislature",
        "ocd-jurisdiction/country:us/state:mo/government",
        CONDITIONAL,
        (
            "https://www.senate.mo.gov/BillTracking/Actions/DailyActions"
            "?selectedId={today:%Y%m%d}&year={year}&sessiontype=R",
        ),
        None,
        "Missouri: the Senate's daily action page; unchanged bytes are not stored",
    ),
    Check(
        "in-iga",
        "ocd-jurisdiction/country:us/state:in/government",
        NONE,
        (),
        None,
        "Indiana: the session listing needs the session name; no change stamp (0163)",
    ),
    Check(
        "az-legservice",
        "ocd-jurisdiction/country:us/state:az/government",
        NONE,
        (),
        None,
        "Arizona: BillsUpdated is a SOAP POST; the probe sends only GET (0540)",
    ),
    Check(
        "fl-flhouse",
        "ocd-jurisdiction/country:us/state:fl/government",
        NONE,
        (),
        None,
        "Florida: no allowed bill list; the adapter probes rising BillIds (0168)",
    ),
    Check(
        "wi-legis",
        "ocd-jurisdiction/country:us/state:wi/government",
        CONDITIONAL,
        (
            "https://docs.legis.wisconsin.gov/{year}/related/votes/assembly",
            "https://docs.legis.wisconsin.gov/{year}/related/votes/senate",
        ),
        None,
        "Wisconsin: the two vote lists; /feed/ is disallowed, so the lists are hashed (0164)",
    ),
    Check(
        "mn-revisor",
        "ocd-jurisdiction/country:us/state:mn/government",
        CONDITIONAL,
        (
            "https://www.house.mn.gov/cco/journals/journl.asp",
            "https://www.mnsenate.gov/journals/journal_list.php",
        ),
        None,
        "Minnesota: the journal indexes name the bills that moved (0354)",
    ),
    Check(
        "ia-legis",
        "ocd-jurisdiction/country:us/state:ia/government",
        CONDITIONAL,
        (
            "https://www.legis.iowa.gov/legislation/billTracking/sessiondaily"
            "?action=getSessionDailyBills&v.template=legislation/sessionDailyTable&layout=false"
            "&date={today:%m/%d/%Y}&ga={iowa_ga}&dailyAction=1",
        ),
        None,
        "Iowa: Session Daily for today; a line names each bill that moved (0162)",
    ),
    Check(
        "sc-statehouse",
        "ocd-jurisdiction/country:us/state:sc/government",
        CONDITIONAL,
        (
            "https://www.scstatehouse.gov/statusact.php?op=statusactivitysearch&action=search"
            "&session={sc_session}&datetype=0&begindate={today:%m/%d/%Y}"
            "&end_date={today:%m/%d/%Y}&statustype=H&summary=T",
        ),
        None,
        "South Carolina: the House status activity report for today (0170)",
    ),
    Check(
        "nv-nelis",
        "ocd-jurisdiction/country:us/state:nv/government",
        NONE,
        (),
        None,
        "Nevada: no change list robots.txt allows; the adapter walks every bill (0184)",
    ),
    Check(
        "ak-basis",
        "ocd-jurisdiction/country:us/state:ak/government",
        MODIFIED_SINCE,
        (
            "https://www.akleg.gov/publicservice/basis/bills?session={year}&json=true"
            "&q=Actions;startdate={today:%Y-%m-%d}",
        ),
        None,
        "Alaska: actions whose journal date is on or after today; the query is the change list",
    ),
    Check(
        "nh-gencourt",
        "ocd-jurisdiction/country:us/state:nh/government",
        CONDITIONAL,
        (
            "https://gc.nh.gov/dynamicdatadump/Docket.txt",
            "https://gc.nh.gov/dynamicdatadump/RollCallSummary.txt",
        ),
        "last_modified",
        "New Hampshire: the dump files; a regeneration gives a new ETag even for same bytes (0189)",
    ),
    Check(
        "me-legislature",
        "ocd-jurisdiction/country:us/state:me/government",
        MODIFIED_SINCE,
        (
            "https://legislature.maine.gov/backendLM/breeze/data/Stamp"
            "?$orderby=StampID%20desc&$top=1",
        ),
        None,
        "Maine: the newest Stamp row; its ID is the change cursor (0171)",
    ),
    Check(
        "ar-arkleg-bills",
        "ocd-jurisdiction/country:us/state:ar/government",
        CONDITIONAL,
        ("https://arkleg.state.ar.us/Bills/RecentActivities?date={today:%Y-%m-%d}",),
        None,
        "Arkansas: the dated Recent Activities page; no validators, so SHA-256 (0258)",
    ),
    Check(
        "mt-legmt",
        "ocd-jurisdiction/country:us/state:mt/government",
        MODIFIED_SINCE,
        ("https://api.legmt.gov/bills/v1/bills/search?sort=id,asc&limit=100&offset=0",),
        None,
        "Montana: the bill search with status stamps; one page a quiet poll (0241)",
    ),
    Check(
        "sd-legislature",
        "ocd-jurisdiction/country:us/state:sd/government",
        NONE,
        (),
        None,
        "South Dakota: the session id comes from a first request, so one Check cannot name it",
    ),
    Check(
        "de-legis",
        "ocd-jurisdiction/country:us/state:de/government",
        CONDITIONAL,
        ("https://legis.delaware.gov/DailyRecords/Detail?date={today:%Y%m%d}",),
        None,
        "Delaware: the Daily Record of today; no validators, so SHA-256 (0186)",
    ),
    Check(
        "nd-legis",
        "ocd-jurisdiction/country:us/state:nd/government",
        CONDITIONAL,
        (
            "https://ndlegis.gov/api/data/assemblies.json",
            "https://ndlegis.gov/api/assembly/{nd_assembly}/data/bills.json",
            "https://ndlegis.gov/api/assembly/{nd_assembly}/data/roll_call.json",
        ),
        "last_modified",
        "North Dakota: the assembly and its bills and roll calls; If-Modified-Since (0242);"
        " the assembly comes from today, not a fixed year, and the two large files are checked"
        " every 5 minutes at most",
        min_every=300,
    ),
    Check(
        "ct-cga",
        "ocd-jurisdiction/country:us/state:ct/government",
        NONE,
        (),
        None,
        "Connecticut: the change lists are FTP files with an MDTM stamp; the probe uses HTTP",
    ),
    Check(
        "nm-nmlegis",
        "ocd-jurisdiction/country:us/state:nm/government",
        NONE,
        (),
        None,
        "New Mexico: the Legislation Listing is an ASP.NET POST with form tokens (0382)",
    ),
    Check(
        "ne-legislature",
        "ocd-jurisdiction/country:us/state:ne/government",
        CONDITIONAL,
        (
            "https://nebraskalegislature.gov/calendar/agenda.php?day={today:%Y-%m-%d}&print=csv",
            "https://nebraskalegislature.gov/calendar/summary.php?day={today:%Y-%m-%d}&print=csv",
            "https://nebraskalegislature.gov/calendar/legislation.php?day={today:%Y-%m-%d}&print=csv",
        ),
        None,
        "Nebraska: the day's agenda, journal summary and introduced list (0261)",
    ),
    Check(
        "pr-sutra",
        "ocd-jurisdiction/country:us/state:pr/government",
        CONDITIONAL,
        (
            "https://sutra.oslpr.org/medidas?fecha_evento_desde={today:%Y-%m-%d}"
            "&fecha_evento_hasta={today:%Y-%m-%d}&per_page=50",
        ),
        None,
        "Puerto Rico: measures with an event today; no-store, so SHA-256 (0151)",
    ),
    Check(
        "us-senate-floor",
        US,
        CONDITIONAL,
        (
            "https://www.senate.gov/legislative/LIS/floor_activity/"
            "{yesterday:%m_%d_%Y}_Senate_Floor.xml",
        ),
        None,
        "Senate LIS: yesterday's floor file, posted the next morning (0244)",
    ),
    Check(
        "ok-okhouse",
        "ocd-jurisdiction/country:us/state:ok/government",
        CONDITIONAL,
        ("https://former.okhouse.gov/Legislation/ShowVotes.aspx",),
        None,
        "Oklahoma: the House vote list; unchanged bytes are not stored (0178)",
    ),
    Check(
        "ri-rilegislature",
        "ocd-jurisdiction/country:us/state:ri/government",
        CONDITIONAL,
        (
            "https://votes.rilegislature.gov/Votes/House",
            "https://votes.rilegislature.gov/Votes/Senate",
        ),
        None,
        "Rhode Island: the two chambers' session-day lists; no ETag, so SHA-256 (0187)",
    ),
    Check(
        "il-ilga",
        "ocd-jurisdiction/country:us/state:il/government",
        CONDITIONAL,
        ("https://www.ilga.gov/documents/reports/static/Status%20of%20Bills-{weekday}.pdf",),
        None,
        "Illinois: the Status of Bills report; a conditional GET when unchanged (0188)",
    ),
    Check(
        "vt-legislature-milestones",
        "ocd-jurisdiction/country:us/state:vt/government",
        CONDITIONAL,
        (
            "https://legislature.vermont.gov/bill/loadBillsPassed/{year}/house",
            "https://legislature.vermont.gov/bill/loadBillsPassed/{year}/senate",
        ),
        None,
        "Vermont: the two Bills Passed lists; unchanged bytes are not stored (0246)",
    ),
    Check(
        "va-lis",
        "ocd-jurisdiction/country:us/state:va/government",
        CONDITIONAL,
        (f"{_LIS}/{{va_session}}/BILLS.CSV", f"{_LIS}/{{va_session}}/HISTORY.CSV"),
        "last_modified",
        "Virginia: the hub is push; the CSVs are the hourly gap fill (0233), under the session"
        " code `current_session` gives, not the calendar year",
    ),
    Check(
        "ga-legis",
        "ocd-jurisdiction/country:us/state:ga/government",
        NONE,
        (),
        None,
        "Georgia: the vote list needs the bearer token the site's own JavaScript derives"
        " (ga_legis/api.py); the probe sends no token, so it cannot check this source (0349)",
    ),
    Check(
        "wv-wvlegis",
        "ocd-jurisdiction/country:us/state:wv/government",
        CONDITIONAL,
        (
            "https://www.wvlegislature.gov/committees/interims/intcomsched.cfm"
            "?day1={today:%m/%d/%Y}",
        ),
        None,
        "West Virginia: the interim schedule; no validators, so SHA-256 (0566)",
    ),
    Check(
        "dc-council",
        "ocd-jurisdiction/country:us/district:dc/government",
        FEED_HEAD,
        (
            "https://dccouncil.gov/wp-json/tribe/events/v1/events"
            "?start_date={today:%Y-%m-%d}&end_date={today:%Y-%m-%d}&per_page=50&page=1",
        ),
        None,
        "DC: the Council's events API; LIMS is off limits, dccouncil.gov allows it (0566)",
    ),
    # The two Congress runners (decision 0015) are not fast adapters but are measured too.
    Check(
        "govinfo-billstatus",
        US,
        FEED_HEAD,
        ("https://www.govinfo.gov/rss/billstatus-batch.xml",),
        "feed_pubdate",
        "Congress bills: the govinfo BILLSTATUS batch feed; each guid is a GPO batch (0015)",
    ),
    Check(
        "us-votes",
        US,
        FEED_HEAD,
        (
            "https://www.senate.gov/legislative/LIS/roll_call_lists/"
            "vote_menu_{congress}_{session_no}.xml",
        ),
        None,
        "Congress votes: the Senate vote menu; the House has no index, so the menu leads (0015)",
    ),
)


def values(now: datetime, jurisdiction_id: str = US) -> dict[str, object]:
    """The placeholder values a Check URL may use, for one probe day in its jurisdiction."""
    day = local_day(now, jurisdiction_id).date()
    start = day.year if day.year % 2 else day.year - 1
    if day.year % 2 == 0 and day.month == 12:
        start = day.year + 1
    from kestrel_ingest.adapters.ia_legis.parse import general_assembly as iowa_general_assembly
    from kestrel_ingest.adapters.nd_legis.parse import current_assembly
    from kestrel_ingest.adapters.nj_njleg.bills import session_of
    from kestrel_ingest.adapters.nj_njleg.parse import session_years
    from kestrel_ingest.adapters.oh_solar.parse import general_assembly as ohio_general_assembly
    from kestrel_ingest.adapters.sc_statehouse import parse as sc_parse
    from kestrel_ingest.adapters.va_lis.live import current_session

    congress, session_no = congress_session(day)
    nj_year = session_years(session_of(day.year))[0]
    return {
        "today": day,
        "yesterday": day - timedelta(days=1),
        "monday": day - timedelta(days=day.weekday()),
        "year": day.year,
        "yy": f"{day.year % 100:02d}",
        "biennium": f"{start}-{(start + 1) % 100:02d}",
        "biennium_ks": f"b{start}_{(start + 1) % 100:02d}",
        "ohio_ga": ohio_general_assembly(day),
        "iowa_ga": iowa_general_assembly(day),
        "sc_session": sc_parse.session_number(sc_parse.session_year(day)),
        "start_year": start,
        "congress": congress,
        "session_no": session_no,
        "weekday": day.strftime("%A"),
        # Adapter-derived editions and sessions (decision 0678): no fixed year or assembly.
        "va_session": current_session(day),
        "nj_year": nj_year,
        # North Dakota's next assembly is not published until it convenes, so December stays
        # with the assembly that is still current.
        "nd_assembly": current_assembly(day),
        "co_session": quote_plus(f"{day.year} Regular Session"),
    }


def expand(url: str, now: datetime, jurisdiction_id: str = US) -> str:
    return url.format(**values(now, jurisdiction_id))


def urls_for(check: Check, now: datetime) -> tuple[UrlPair, ...]:
    """The URL pairs to check now. A check with its own builder gets that; the rest take their
    placeholders from the day in the jurisdiction's zone."""
    local = local_day(now, check.jurisdiction_id)
    if check.build is not None:
        return check.build(local)
    return tuple((expand(url, local, check.jurisdiction_id),) * 2 for url in check.urls)


def missing_key(check: Check) -> str | None:
    """The environment variable a keyed check needs and does not have, else None. Each adapter's
    own reader is used, so the key file is honoured as the runner honours it."""
    if not check.requires:
        return None
    if check.source == "ny-nysenate":
        from kestrel_ingest.adapters.ny_nysenate.endpoints import api_key

        return None if api_key() else "NEW_YORK_API_KEY"
    if check.source == "in-iga":
        from kestrel_ingest.adapters.in_iga.endpoints import api_key

        return None if api_key() else "INDIANA_API_KEY"
    if check.source == "az-legservice":
        from kestrel_ingest.adapters.az_legservice.endpoints import credentials

        return None if credentials() else "ARIZONA_API_USER"
    for name in check.requires:
        if not os.environ.get(name, "").strip():
            return name
    return None


def sources() -> tuple[str, ...]:
    """Every measured source: each fast adapter plus the two Congress runners."""
    names = [a.source for a in FAST_ADAPTERS]
    for extra in ("govinfo-billstatus", "us-votes"):
        if extra not in names:
            names.append(extra)
    return tuple(names)


def check_every_source() -> list[str]:
    """The measured sources with no Check (a test fails on any)."""
    return [s for s in sources() if check_for(s) is None]
