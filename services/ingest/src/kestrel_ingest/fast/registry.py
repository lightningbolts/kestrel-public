"""Every fast adapter, in one list (decision 0149, section 1).

A fast adapter is a legislature's own source that Kestrel reads faster than Open States. Adding
one here does two things:

* `pipeline.precedence.PRIMARY_SOURCE` names it the primary source for its jurisdiction
  (decision 0014), so Open States only fills the fields it lacks.
* Its freshness target must be in `ingest.freshness_targets` (spec section 5): the K-105 test
  fails until a migration (and `packages/schema/schema.sql`) adds the same row, so the health page
  always knows the adapter's target.
* Its idle pace, `idle_every`, is how often it runs between sessions (decision 0461): 5 minutes
  (`fast.live.IDLE`) unless `idle_reason` says why it is slower. In session every cron start
  runs, as before. The runner passes `idle_every(source)` to `fast.live.is_due`.

The list holds adapters that own their state's bills, and sources that own none (`primary=False`)
and never become a primary source: hint sources (decision 0152) that write only
`core.early_actions`, and roll call and version feeds on bills another source owns (decision
0187). A roll call feed that outranks the bill source for votes only goes in
`precedence.ROLL_CALL_SOURCE`.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import timedelta

from kestrel_ingest.adapters.pr_sutra.parse import PR
from kestrel_ingest.backfill.seed import BY_ABBR, US, jurisdiction_id
from kestrel_ingest.identity import CA, MS, ND, WA
from kestrel_ingest.openstates.jurisdictions import JURISDICTIONS

# The idle paces (decision 0461). `fast.live` holds the same two; it cannot be imported here,
# because it imports the pipeline, which imports this list (precedence).
IDLE = timedelta(minutes=5)  # the default: between sessions, a run every 5 minutes
DAILY = timedelta(hours=24)  # once a day: a full sweep with no cheap change check

PA = "ocd-jurisdiction/country:us/state:pa/government"

TX = "ocd-jurisdiction/country:us/state:tx/government"

MI = "ocd-jurisdiction/country:us/state:mi/government"

WI = "ocd-jurisdiction/country:us/state:wi/government"

MN = jurisdiction_id(BY_ABBR["mn"])

IA = jurisdiction_id(BY_ABBR["ia"])

NH = "ocd-jurisdiction/country:us/state:nh/government"

MT = "ocd-jurisdiction/country:us/state:mt/government"

CT = "ocd-jurisdiction/country:us/state:ct/government"

OK = "ocd-jurisdiction/country:us/state:ok/government"

RI = jurisdiction_id(BY_ABBR["ri"])

VT = jurisdiction_id(BY_ABBR["vt"])


@dataclass(frozen=True)
class FastAdapter:
    source: str  # ingest.runs.adapter and ingest.cursors.adapter: 'wa-wslws'
    jurisdiction_id: str
    target: timedelta  # spec section 5: how stale its data may get
    in_session_only: bool = True  # the target applies only while a session is current
    module: str = ""  # the live runner, for `python -m`
    primary: bool = True  # False for a hint source (decision 0152): it owns no bills
    # True when the adapter publishes each bill's whole history in words Open States does not
    # share, so action hashes cannot match: a secondary source then adds no actions, and the
    # primary retires a secondary's action rows when it first writes the bill (decision 0234).
    owns_actions: bool = False
    # Between sessions, how often a run is due (decision 0461); a slower pace says why.
    idle_every: timedelta = IDLE
    idle_reason: str = ""


FAST_ADAPTERS: tuple[FastAdapter, ...] = (
    FastAdapter(
        "wa-wslws",
        WA,
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.wa_wslws.live",
    ),
    # Oregon's OData API (K-119): Open States stays as the backstop (decision 0014).
    FastAdapter(
        "or-olis",
        "ocd-jurisdiction/country:us/state:or/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.or_olis.live",
    ),
    # Utah's per-bill JSON and the glen billlist (K-132): Open States stays as the backstop.
    FastAdapter(
        "ut-legislature",
        "ocd-jurisdiction/country:us/state:ut/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.ut_legislature.live",
    ),
    # The Louisiana Legislature's bill pages and daily action PDFs (K-134, decision 0191): a
    # rotation of every bill page, so 1 hour. Open States stays as the backstop (decision 0014).
    FastAdapter(
        "la-legis",
        "ocd-jurisdiction/country:us/state:la/government",
        timedelta(hours=1),
        True,
        "kestrel_ingest.adapters.la_legis.live",
    ),
    # Wyoming's OData API (K-137): Open States stays as the backstop (decision 0014).
    FastAdapter(
        "wy-wyoleg",
        "ocd-jurisdiction/country:us/state:wy/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.wy_wyoleg.live",
    ),
    # Hawaii's status reports and measure pages (K-145): Open States stays as the backstop.
    FastAdapter(
        "hi-capitol",
        "ocd-jurisdiction/country:us/state:hi/government",
        timedelta(minutes=10),
        True,
        "kestrel_ingest.adapters.hi_capitol.live",
    ),
    # The Idaho Legislature's status list and bill pages (K-155, decision 0245): Open States
    # stays as the backstop (decision 0014). The statuses move when the day's journals post.
    # Cron polls it every 5 minutes (decision 0366); the 15-minute target, which must match its
    # ingest.freshness_targets row, gives the health check two missed polls of slack.
    FastAdapter(
        "id-legislature",
        "ocd-jurisdiction/country:us/state:id/government",
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.id_legislature.live",
    ),
    FastAdapter(
        "us-senate-press",
        US,
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.us_senate_press.live",
        primary=False,
    ),
    # The House Clerk floor summary (K-106, decision 0153): a hint source too, because
    # BILLSTATUS owns the bills and their action lists. A poller since K-762 (decision 0726):
    # its 15-second probe gives the speed, and its target is 15 minutes for the health check.
    FastAdapter(
        "us-house-floor",
        US,
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.us_house_floor.live",
        primary=False,
    ),
    # New York (K-107, decision 0207): the Open Legislation update feed and the Assembly's votes.
    FastAdapter(
        "ny-nysenate",
        "ocd-jurisdiction/country:us/state:ny/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.ny_nysenate.live",
    ),
    # Pennsylvania (K-108, decision 0225): the Bill History XML owns the bills; the votes feeds
    # and the House Daily Session Update are its own roll call source and hints.
    FastAdapter(
        "pa-palegis", PA, timedelta(hours=1), True, "kestrel_ingest.adapters.pa_palegis.live"
    ),
    FastAdapter(
        "pa-palegis-votes",
        PA,
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.pa_palegis.votes",
        primary=False,
    ),
    # California's pubinfo zips (K-109, decision 0160): the nightly incremental, read the next
    # morning. California had no live source before it (decision 0043).
    FastAdapter(
        "ca-leginfo",
        CA,
        timedelta(days=1),
        True,
        "kestrel_ingest.adapters.ca_leginfo.live",
        idle_every=timedelta(hours=1),
        idle_reason="pubinfo posts one incremental a night; cron starts it hourly",
    ),
    # Texas Legislature Online's FTP change lists (K-110, decision 0230): the primary source for
    # Texas bills; Open States fills only what it lacks.
    FastAdapter(
        "tx-tlo",
        TX,
        timedelta(hours=1),
        True,
        "kestrel_ingest.adapters.tx_tlo.live",
        idle_every=timedelta(minutes=10),
        idle_reason="cron starts it every 10 minutes, its in-session pace",
    ),
    # Michigan (K-111, decision 0161): billupdate.xml and LITWebServices.
    FastAdapter(
        "mi-legislature",
        MI,
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.mi_legislature.live",
    ),
    # North Carolina's chamber action feeds and bill pages (K-112, decision 0159).
    FastAdapter(
        "nc-ncleg",
        jurisdiction_id(BY_ABBR["nc"]),
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.nc_ncleg.live",
    ),
    # The House floor schedule and committee meetings (K-113, decision 0253): it writes hearings
    # to bills BILLSTATUS already holds, so it owns no bills either. Its target became 15 minutes
    # when its cron line became a poller (K-762, decision 0726): the probe is the speed, and the
    # target is only the health check's staleness bound.
    FastAdapter(
        "us-schedules",
        US,
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.us_schedules.live",
        primary=False,
    ),
    # Ohio (K-114, decision 0231): the SOLAR API. 5 minutes for versions and for actions on the
    # day's calendared and agenda bills; other actions come from a 45-minute rotation.
    FastAdapter(
        "oh-solar",
        jurisdiction_id(BY_ABBR["oh"]),
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.oh_solar.live",
    ),
    # New Jersey's hourly text database (K-117, decision 0234). The floor roll calls stay with
    # the vote reader, `precedence.ROLL_CALL_SOURCE` (decision 0096). A poller since K-762
    # (decision 0726): in session it checks the file every 15 seconds, but the legislature
    # rebuilds it hourly, so between sessions it keeps its hourly idle pace. Its target is 15
    # minutes: the probe is the speed, and the target is only the health check's bound.
    FastAdapter(
        "nj-njleg-bills",
        jurisdiction_id(BY_ABBR["nj"]),
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.nj_njleg.bills_live",
        owns_actions=True,
        idle_every=timedelta(hours=1),
        idle_reason="the text database is rebuilt hourly; cron starts it hourly",
    ),
    # Maryland (K-118, decision 0254): the floor proceedings and the master list. The 5-minute
    # target is the floor's; other actions follow the master list within an hour.
    FastAdapter(
        "md-mgaleg",
        "ocd-jurisdiction/country:us/state:md/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.md_mgaleg.live",
    ),
    # Alabama on the ALISON GraphQL API (K-120, decision 0236).
    FastAdapter(
        "al-alison",
        jurisdiction_id(BY_ABBR["al"]),
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.al_alison.live",
    ),
    # Massachusetts bill actions (K-121, decision 0237), beside the roll call runner, which
    # keeps Massachusetts roll calls (`precedence.ROLL_CALL_SOURCE`).
    FastAdapter(
        "ma-malegislature-bills",
        jurisdiction_id(BY_ABBR["ma"]),
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.ma_malegislature.bills_live",
    ),
    # Colorado (K-122, decision 0257): the bill search sorted by last action, then each changed
    # measure's bill and vote pages.
    FastAdapter(
        "co-leg",
        "ocd-jurisdiction/country:us/state:co/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.co_leg.live",
    ),
    # Kansas (K-123, decision 0166): the legislature's REST API, with its roll calls.
    FastAdapter(
        "ks-kslegislature",
        jurisdiction_id(BY_ABBR["ks"]),
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.ks_kslegislature.live",
    ),
    # Mississippi's bill status files (K-124, decision 0165): one conditional GET of the
    # session's change list every 2 minutes, then only the measures whose listing changed.
    FastAdapter(
        "ms-billstatus",
        MS,
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.ms_billstatus.live",
    ),
    # The Kentucky Legislative Record (K-125, decision 0238): the primary source for Kentucky.
    FastAdapter(
        "ky-lrc",
        "ocd-jurisdiction/country:us/state:ky/government",
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.ky_lrc.live",
        idle_every=timedelta(minutes=15),
        idle_reason="cron starts it every 15 minutes, its in-session pace",
    ),
    # Missouri (K-126): the Senate's daily action list every 2 minutes, the House XML on the
    # House's own half-hour rule. The 5-minute target is the Senate's; the House is 1 hour.
    FastAdapter(
        "mo-legislature",
        jurisdiction_id(BY_ABBR["mo"]),
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.mo_legislature.live",
    ),
    # Indiana (K-127, decision 0163): the IGA API with the legislature's key, every bill
    # re-read within the hour.
    FastAdapter(
        "in-iga",
        "ocd-jurisdiction/country:us/state:in/government",
        timedelta(hours=1),
        True,
        "kestrel_ingest.adapters.in_iga.live",
    ),
    # Arizona (K-488, decision 0540): the Legislature's legservice SOAP service with the
    # credentials its webmaster issued; BillsUpdated every 5 minutes, every bill once a day.
    FastAdapter(
        "az-legservice",
        jurisdiction_id(BY_ABBR["az"]),
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.az_legservice.live",
    ),
    # Florida (K-128, decision 0168): House bill pages and the Online Sunshine citators. 30
    # minutes is the target for the bills on the day's calendars and agendas, read at every run;
    # the citators bring every other bill within an hour.
    FastAdapter(
        "fl-flhouse",
        "ocd-jurisdiction/country:us/state:fl/government",
        timedelta(minutes=30),
        True,
        "kestrel_ingest.adapters.fl_flhouse.live",
        idle_every=timedelta(minutes=10),
        idle_reason="cron starts it every 10 minutes, its in-session pace",
    ),
    # Wisconsin (K-129, decision 0164): vote lists, the day's calendars and committee meetings,
    # and a rotation through the proposal pages.
    FastAdapter(
        "wi-legis",
        WI,
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.wi_legis.live",
    ),
    # Minnesota bill actions (K-130, decision 0239): the journals name the bills that moved,
    # and the Revisor's Bill Status API gives each one's actions. The roll calls stay with
    # `mn_legislature.live` (precedence.ROLL_CALL_SOURCE).
    FastAdapter(
        "mn-revisor",
        MN,
        timedelta(hours=1),
        True,
        "kestrel_ingest.adapters.mn_legislature.actions",
        idle_every=timedelta(minutes=15),
        idle_reason="cron starts it every 15 minutes, its in-session pace",
    ),
    # Iowa (K-131, decision 0162): Session Daily every 5 minutes, then each named bill.
    FastAdapter(
        "ia-legis", IA, timedelta(minutes=5), True, "kestrel_ingest.adapters.ia_legis.live"
    ),
    # South Carolina's status activity reports and bill pages (K-133, decision 0170).
    FastAdapter(
        "sc-statehouse",
        jurisdiction_id(BY_ABBR["sc"]),
        timedelta(minutes=10),
        True,
        "kestrel_ingest.adapters.sc_statehouse.live",
    ),
    # Nevada (K-135, decision 0184): a walk through every NELIS bill overview.
    FastAdapter(
        "nv-nelis",
        jurisdiction_id(BY_ABBR["nv"]),
        timedelta(hours=1),
        True,
        "kestrel_ingest.adapters.nv_nelis.live",
    ),
    # Alaska's BASIS API (K-136, decision 0240): the primary source for Alaska's bills.
    FastAdapter(
        "ak-basis",
        jurisdiction_id(BY_ABBR["ak"]),
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.ak_basis.live",
    ),
    # New Hampshire's General Court dump (K-138, decision 0189).
    FastAdapter(
        "nh-gencourt", NH, timedelta(minutes=5), True, "kestrel_ingest.adapters.nh_gencourt.live"
    ),
    # Maine's Bill Tracker backend (K-139, decision 0171): the primary source for Maine.
    FastAdapter(
        "me-legislature",
        "ocd-jurisdiction/country:us/state:me/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.me_legislature.live",
    ),
    # Arkansas bill actions (K-140, decision 0258), beside the roll call runner, which keeps
    # Arkansas roll calls (`precedence.ROLL_CALL_SOURCE`).
    FastAdapter(
        "ar-arkleg-bills",
        jurisdiction_id(BY_ABBR["ar"]),
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.ar_arkleg.bills_live",
    ),
    # Montana (K-141, decision 0241): api.legmt.gov, every status of every bill.
    FastAdapter(
        "mt-legmt",
        MT,
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.mt_legmt.live",
    ),
    # South Dakota (K-142): the Legislature's BillStatus payload, every bill in one request.
    FastAdapter(
        "sd-legislature",
        jurisdiction_id(BY_ABBR["sd"]),
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.sd_legislature.live",
    ),
    # Delaware's stage feeds and Daily Records (K-143, decision 0186).
    FastAdapter(
        "de-legis",
        "ocd-jurisdiction/country:us/state:de/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.de_legis.live",
    ),
    # North Dakota's keyless JSON API (K-144, decision 0242): it owns North Dakota's bills.
    FastAdapter(
        "nd-legis", ND, timedelta(minutes=5), True, "kestrel_ingest.adapters.nd_legis.live"
    ),
    # Connecticut (K-146, decision 0259): the General Assembly's hourly FTP files.
    FastAdapter(
        "ct-cga",
        CT,
        timedelta(hours=1),
        True,
        "kestrel_ingest.adapters.ct_cga.live",
        idle_every=timedelta(hours=1),
        idle_reason="the General Assembly's files change hourly; cron starts it twice an hour",
    ),
    # The New Mexico Legislature's own pages (K-147, decision 0382): the Legislation Listing's
    # action strings, then each changed measure's page and roll call PDFs. It owns the actions:
    # Open States words New Mexico's actions from its own table of the Legislature's codes, so
    # the two copies would not match by hash (as with Georgia and New Jersey).
    FastAdapter(
        "nm-nmlegis",
        jurisdiction_id(BY_ABBR["nm"]),
        timedelta(minutes=30),
        True,
        "kestrel_ingest.adapters.nm_nmlegis.live",
        owns_actions=True,
        idle_every=timedelta(minutes=15),
        idle_reason="cron starts it every 15 minutes, its in-session pace",
    ),
    # The Nebraska Legislature's agenda-driven bill pages (K-148, decision 0261).
    FastAdapter(
        "ne-legislature",
        JURISDICTIONS["ne"].id,
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.ne_legislature.live",
    ),
    # Puerto Rico's SUTRA (K-150): the event-date list every 5 minutes, then each listed
    # measure's page.
    FastAdapter(
        "pr-sutra", PR, timedelta(minutes=15), True, "kestrel_ingest.adapters.pr_sutra.live"
    ),
    # The Senate LIS floor activity file (K-151, decision 0244): official, but a hint source
    # too, for the same reason. LIS posts a day's file the next morning. Its target became 15
    # minutes when its cron line became a poller (K-762, decision 0726): the probe is the speed,
    # and out of session it still runs at its 15-minute idle pace.
    FastAdapter(
        "us-senate-floor",
        US,
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.us_senate_floor.live",
        primary=False,
        idle_every=timedelta(minutes=15),
        idle_reason="cron starts it every 15 minutes; LIS posts a day's file the next morning",
    ),
    # Oklahoma House floor roll calls (K-152, decision 0178): Open States owns the bills, so the
    # adapter is not primary; it outranks Open States for roll calls (precedence.ROLL_CALL_SOURCE).
    FastAdapter(
        "ok-okhouse",
        OK,
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.ok_okhouse.live",
        primary=False,
    ),
    # Rhode Island roll calls and text versions (K-153, decision 0187): not primary either,
    # because Open States owns the bills. It is the state's roll call feed
    # (`precedence.ROLL_CALL_SOURCE`) and its version feed (`precedence.VERSION_SOURCE`).
    FastAdapter(
        "ri-rilegislature",
        RI,
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.ri_rilegislature.live",
        primary=False,
    ),
    # Illinois's Status of Bills report, bill status pages and BillStatus XML (K-154, decision
    # 0188): the state's primary source.
    FastAdapter(
        "il-ilga",
        jurisdiction_id(BY_ABBR["il"]),
        timedelta(hours=2),
        True,
        "kestrel_ingest.adapters.il_ilga.live",
        idle_every=timedelta(minutes=15),
        idle_reason="cron starts it every 15 minutes, its in-session pace",
    ),
    # Vermont's Bills Passed lists (K-156, decision 0246): a hint source, because Open States
    # owns Vermont's bills and their action lists. The roll call runner is `ROLL_CALL_SOURCE`.
    FastAdapter(
        "vt-legislature-milestones",
        VT,
        timedelta(minutes=30),
        True,
        "kestrel_ingest.adapters.vt_legislature.milestones",
        primary=False,
        idle_every=timedelta(minutes=10),
        idle_reason="cron starts it every 10 minutes (30 s Crawl-delay)",
    ),
    # Virginia (K-116, decision 0233): the LIS hub pushes history events; the first push source.
    FastAdapter(
        "va-lis",
        "ocd-jurisdiction/country:us/state:va/government",
        timedelta(minutes=5),
        True,
        "kestrel_ingest.adapters.va_lis.live",
    ),
    # Georgia on the legislature's own site API (K-115, decision 0309). It owns the actions:
    # it files the Act, Veto, and Effective Date lines under the right actor, where Open States
    # files them under the Senate, so the two copies would not match by hash.
    FastAdapter(
        "ga-legis",
        jurisdiction_id(BY_ABBR["ga"]),
        timedelta(minutes=10),
        True,
        "kestrel_ingest.adapters.ga_legis.live",
        owns_actions=True,
    ),
    # West Virginia's committee schedules and agendas (K-516, decision 0566). A hearings-only
    # adapter: Open States owns the bills, so it never becomes the bill source. Cron starts it
    # every 15 minutes; between sessions its interim schedule changes a few times a day.
    FastAdapter(
        "wv-wvlegis",
        jurisdiction_id(BY_ABBR["wv"]),
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.wv_wvlegis.live",
        primary=False,
        idle_every=timedelta(minutes=30),
        idle_reason=(
            "cron starts it every 15 minutes; the interim schedule changes a few times a day"
        ),
    ),
    # The DC Council's own hearing notices (K-516, decision 0566). A hearings-only adapter too;
    # LIMS is off limits (decision 0045), so this reads dccouncil.gov, which allows it.
    FastAdapter(
        "dc-council",
        jurisdiction_id(BY_ABBR["dc"]),
        timedelta(minutes=15),
        True,
        "kestrel_ingest.adapters.dc_lims.live",
        primary=False,
        idle_every=timedelta(minutes=30),
        idle_reason="cron starts it every 15 minutes; hearing notices change a few times a day",
    ),
)


def idle_every(source: str) -> timedelta:
    """The source's idle pace between sessions (decision 0461). A source not in the list keeps
    the old once a day."""
    for a in FAST_ADAPTERS:
        if a.source == source:
            return a.idle_every
    return DAILY


def primary_sources() -> dict[str, str]:
    """Jurisdiction -> its fast adapter's source. Two fast adapters for one jurisdiction is a
    mistake: precedence names one primary."""
    out: dict[str, str] = {}
    for a in FAST_ADAPTERS:
        if not a.primary:
            continue
        if a.jurisdiction_id in out:
            raise ValueError(f"two fast adapters for {a.jurisdiction_id}")
        out[a.jurisdiction_id] = a.source
    return out


def action_owners() -> set[str]:
    """Jurisdictions whose primary source owns the actions outright (`owns_actions`)."""
    return {a.jurisdiction_id for a in FAST_ADAPTERS if a.primary and a.owns_actions}


def freshness_rows() -> list[tuple[str, str, timedelta, bool]]:
    """The ingest.freshness_targets rows the migrations must hold."""
    return [(a.source, a.jurisdiction_id, a.target, a.in_session_only) for a in FAST_ADAPTERS]
