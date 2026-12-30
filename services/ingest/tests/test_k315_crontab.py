# ruff: noqa: E501 (the archbox job list below is copied verbatim, one job a line)
"""K-315 (decision 0388): the worker server's crontab runs the archbox's full job set, each job
under its own lock, and every job but the slot-free pollers through infra/worker/slot.sh."""

from __future__ import annotations

import re
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
CRONTAB = ROOT / "infra" / "cron" / "crontab"
SLOT = "/srv/kestrel/infra/worker/slot.sh "
# The same default slot.sh uses (K-762, decision 0726): the sub-minute pollers take no slot.
# K-762's third batch keys Congress on its subcommand, so only the converted ones are free.
FREE = re.compile(
    r"^kestrel_ingest\.(alerts|reports|warm|text\.(requests|fleet)|text\.search_index --jobs"
    r"|congress\.live (billstatus|votes)"
    r"|adapters\.(ak_basis|al_alison|az_legservice|co_leg|ct_cga|dc_lims|de_legis|ga_legis|ia_legis|il_ilga"
    r"|ks_kslegislature|ky_lrc|la_legis|ma_malegislature|md_mgaleg|me_legislature|mi_legislature"
    r"|mn_legislature|mo_legislature|ms_billstatus|mt_legmt|nc_ncleg|nd_legis|ne_legislature|nj_njleg"
    r"|ny_nysenate|ok_okhouse|or_olis|pa_palegis|pr_sutra|ri_rilegislature|tx_tlo|us_house_floor"
    r"|us_schedules|us_senate_floor|us_senate_press|wa_wslws|wi_legis|wv_wvlegis|wy_wyoleg)"
    r"\.(live|actions|votes)|adapters\.(ar_arkleg|ma_malegislature|nj_njleg)\.bills_live)$"
)
# Every runner K-762 converted: the first batch, the second batch, and the third batch.
POLLERS = (
    "kestrel_ingest.adapters.us_house_floor.live",
    "kestrel_ingest.adapters.us_senate_floor.live",
    "kestrel_ingest.adapters.us_schedules.live",
    "kestrel_ingest.adapters.nj_njleg.bills_live",
    "kestrel_ingest.adapters.ak_basis.live",
    "kestrel_ingest.adapters.ar_arkleg.bills_live",
    "kestrel_ingest.adapters.co_leg.live",
    "kestrel_ingest.adapters.dc_lims.live",
    "kestrel_ingest.adapters.de_legis.live",
    "kestrel_ingest.adapters.ia_legis.live",
    "kestrel_ingest.adapters.il_ilga.live",
    "kestrel_ingest.adapters.ks_kslegislature.live",
    "kestrel_ingest.adapters.ky_lrc.live",
    "kestrel_ingest.adapters.la_legis.live",
    "kestrel_ingest.adapters.md_mgaleg.live",
    "kestrel_ingest.adapters.me_legislature.live",
    "kestrel_ingest.adapters.mi_legislature.live",
    "kestrel_ingest.adapters.mn_legislature.live",
    "kestrel_ingest.adapters.mn_legislature.actions",
    "kestrel_ingest.adapters.mo_legislature.live",
    "kestrel_ingest.adapters.ms_billstatus.live",
    "kestrel_ingest.adapters.nc_ncleg.live",
    "kestrel_ingest.adapters.ne_legislature.live",
    "kestrel_ingest.adapters.nj_njleg.live",  # K-762 third batch: New Jersey votes
    "kestrel_ingest.adapters.ny_nysenate.live",
    "kestrel_ingest.adapters.ok_okhouse.live",
    "kestrel_ingest.adapters.or_olis.live",
    "kestrel_ingest.adapters.pa_palegis.live",
    "kestrel_ingest.adapters.pa_palegis.votes",
    "kestrel_ingest.adapters.pr_sutra.live",
    "kestrel_ingest.adapters.ri_rilegislature.live",
    "kestrel_ingest.adapters.wa_wslws.live",
    "kestrel_ingest.adapters.wi_legis.live",
    "kestrel_ingest.adapters.wv_wvlegis.live",
    "kestrel_ingest.adapters.wy_wyoleg.live",
    "kestrel_ingest.adapters.us_senate_press.live",
    # K-762 fourth batch.
    "kestrel_ingest.adapters.al_alison.live",
    "kestrel_ingest.adapters.ma_malegislature.live",
    "kestrel_ingest.adapters.nd_legis.live",
    "kestrel_ingest.adapters.ct_cga.live",
    "kestrel_ingest.adapters.ga_legis.live",
    # K-862 (decision 0772): Texas, Arizona, and Montana pollers.
    "kestrel_ingest.adapters.tx_tlo.live",
    "kestrel_ingest.adapters.az_legservice.live",
    "kestrel_ingest.adapters.mt_legmt.live",
)
# The third batch's two Congress subcommands: one runner, one subcommand each (K-762).
CONGRESS_POLLERS = (
    "kestrel_ingest.congress.live billstatus",
    "kestrel_ingest.congress.live votes",
)
FIELD = r"[0-9*,/-]+"
JOB = re.compile(rf"^((?:{FIELD} ){{5}})(.*)$")

# The archbox's job set on 2026-11-30 (~/.config/kestrel/cron-extra.txt): name, systemd
# OnCalendar, command.
ARCHBOX = """
votes|*-*-* *:02/5:00|python -m kestrel_ingest.congress.live votes
mn-revisor|*-*-* *:04/15:00|python -m kestrel_ingest.adapters.mn_legislature.actions
mi-legislature|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.mi_legislature.live
or-olis|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.or_olis.live
ms-billstatus|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.ms_billstatus.live
ut-legislature|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.ut_legislature.live
la-legis|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.la_legis.live
wy-wyoleg|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.wy_wyoleg.live
hi-capitol|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.hi_capitol.live
id-legislature|*-*-* *:00/15:00|python -m kestrel_ingest.adapters.id_legislature.live
us-senate-press|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.us_senate_press.live
us-house-floor|*-*-* *:*:00,30|python -m kestrel_ingest.adapters.us_house_floor.live
ny-nysenate|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.ny_nysenate.live
pa-palegis|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.pa_palegis.live
pa-palegis-votes|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.pa_palegis.votes
ca-leginfo|*-*-* *:47:00|python -m kestrel_ingest.adapters.ca_leginfo.live
tx-tlo|*-*-* *:03/10:00|python -m kestrel_ingest.adapters.tx_tlo.live
nc-ncleg|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.nc_ncleg.live
us-schedules|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.us_schedules.live
oh-solar|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.oh_solar.live
nj-bills|*-*-* *:09:00|python -m kestrel_ingest.adapters.nj_njleg.bills_live
md-mgaleg|*-*-* *:*:00|python -m kestrel_ingest.adapters.md_mgaleg.live
al-alison|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.al_alison.live
ma-bills|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.ma_malegislature.bills_live
co-leg|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.co_leg.live
ks-kslegislature|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.ks_kslegislature.live
ky-lrc|*-*-* *:04/15:00|python -m kestrel_ingest.adapters.ky_lrc.live
mo-legislature|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.mo_legislature.live
in-iga|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.in_iga.live
fl-flhouse|*-*-* *:00/10:00|python -m kestrel_ingest.adapters.fl_flhouse.live
wi-legis|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.wi_legis.live
ia-legis|*-*-* *:01/5:00|python -m kestrel_ingest.adapters.ia_legis.live
sc-statehouse|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.sc_statehouse.live
nv-nelis|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.nv_nelis.live
ak-basis|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.ak_basis.live
nh-gencourt|*-*-* *:01/3:00|python -m kestrel_ingest.adapters.nh_gencourt.live
me-legislature|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.me_legislature.live
ar-bills|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.ar_arkleg.bills_live
mt-legmt|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.mt_legmt.live
de-legis|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.de_legis.live
nd-legis|*-*-* *:02/5:00|python -m kestrel_ingest.adapters.nd_legis.live
ne-legislature|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.ne_legislature.live
pr-sutra|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.pr_sutra.live
us-senate-floor|*-*-* *:04/15:00|python -m kestrel_ingest.adapters.us_senate_floor.live
ok-okhouse|*-*-* *:01/5:00|python -m kestrel_ingest.adapters.ok_okhouse.live
ri-rilegislature|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.ri_rilegislature.live
il-ilga|*-*-* *:00/15:00|python -m kestrel_ingest.adapters.il_ilga.live
vt-legislature-milestones|*-*-* *:00/10:00|python -m kestrel_ingest.adapters.vt_legislature.milestones
va-lis|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.va_lis.live
sd-legislature|*-*-* *:00/5:00|python -m kestrel_ingest.adapters.sd_legislature.live
ct-cga|*-*-* *:05,15:00|python -m kestrel_ingest.adapters.ct_cga.live
text-requests|*-*-* *:*:00|python -m kestrel_ingest.text.requests --hours 1
committees|*-*-* 09:23:00|python -m kestrel_ingest.backfill committees
congress-committees|*-*-* 08:51:00|python -m kestrel_ingest.backfill congress-committees
warm|*-*-* *:04/15:00|python -m kestrel_ingest.warm
fiscal-tx|*-*-* 12:43:00|python -m kestrel_ingest.fiscal.states_live --source tx-lbb
fiscal-ut|*-*-* 12:53:00|python -m kestrel_ingest.fiscal.states_live --source ut-lfa
fiscal-wy|*-*-* 13:03:00|python -m kestrel_ingest.fiscal.states_live --source wy-lso
fiscal-me|*-*-* 13:13:00|python -m kestrel_ingest.fiscal.states_live --source me-ofpr
ga-legis|*-*-* *:00/2:00|python -m kestrel_ingest.adapters.ga_legis.live
text-fleet|*-*-* *:*:00|python -m kestrel_ingest.text.fleet --hours 1 --writers 4
nm-nmlegis|*-*-* *:00/15:00|python -m kestrel_ingest.adapters.nm_nmlegis.live
"""

# Where a later decision set the schedule and the archbox's timer had not caught up, the
# decision wins (AGENTS.md section 2; decision 0388).
DECIDED = {
    "id-legislature": "*/5 * * * * ",  # decision 0366: every 5 minutes in session
    "warm": "4,34 * * * * ",  # decision 0288: every 30 minutes
    # K-762 (decision 0726): the first sub-minute pollers stay up for an hour, started every minute
    # so a deploy reaches them within a minute; one line each, and the House floor's pair is gone.
    "us-house-floor": "* * * * * ",
    "us-senate-floor": "* * * * * ",
    "us-schedules": "* * * * * ",
    "nj-bills": "* * * * * ",
    # K-762 (decision 0726), second batch: the same one-minute poller schedule for each runner.
    "ak-basis": "* * * * * ",
    "ar-bills": "* * * * * ",
    "co-leg": "* * * * * ",
    "de-legis": "* * * * * ",
    "ia-legis": "* * * * * ",
    "il-ilga": "* * * * * ",
    "ks-kslegislature": "* * * * * ",
    "ky-lrc": "* * * * * ",
    "la-legis": "* * * * * ",
    "md-mgaleg": "* * * * * ",
    "me-legislature": "* * * * * ",
    "mi-legislature": "* * * * * ",
    "mn-revisor": "* * * * * ",
    "mo-legislature": "* * * * * ",
    "ms-billstatus": "* * * * * ",
    "nc-ncleg": "* * * * * ",
    "ne-legislature": "* * * * * ",
    "ny-nysenate": "* * * * * ",
    "ok-okhouse": "* * * * * ",
    "or-olis": "* * * * * ",
    "pa-palegis": "* * * * * ",
    "pa-palegis-votes": "* * * * * ",
    "pr-sutra": "* * * * * ",
    "ri-rilegislature": "* * * * * ",
    "us-senate-press": "* * * * * ",
    "wi-legis": "* * * * * ",
    "wy-wyoleg": "* * * * * ",
    # K-762 (decision 0726), third batch: Congress's votes runner is one-minute poller too.
    "votes": "* * * * * ",
    # K-762 (decision 0726), fourth batch.
    "al-alison": "* * * * * ",
    "nd-legis": "* * * * * ",
    "ct-cga": "* * * * * ",
    "ga-legis": "* * * * * ",
    # K-862 (decision 0772): Texas and Montana pollers (Arizona is not in ARCHBOX).
    "tx-tlo": "* * * * * ",
    "mt-legmt": "* * * * * ",
    # K-900 (decision 0803): Massachusetts bills polls its House calendar.
    "ma-bills": "* * * * * ",
}
# Where a later decision changed a job's command, the decision's command.
DECIDED_ARGV = {
    # decision 0687: two writers, so the fleet's publishes cannot run the database out of disk reads
    "text-fleet": "python -m kestrel_ingest.text.fleet --hours 1 --writers 2",
    # K-762 (decision 0726): the first sub-minute pollers stand up for an hour.
    "us-house-floor": "python -m kestrel_ingest.adapters.us_house_floor.live --hours 1",
    "us-senate-floor": "python -m kestrel_ingest.adapters.us_senate_floor.live --hours 1",
    "us-schedules": "python -m kestrel_ingest.adapters.us_schedules.live --hours 1",
    "nj-bills": "python -m kestrel_ingest.adapters.nj_njleg.bills_live --hours 1",
    # K-762 (decision 0726), second batch: every converted runner stands up for an hour.
    "ak-basis": "python -m kestrel_ingest.adapters.ak_basis.live --hours 1",
    "ar-bills": "python -m kestrel_ingest.adapters.ar_arkleg.bills_live --hours 1",
    "co-leg": "python -m kestrel_ingest.adapters.co_leg.live --hours 1",
    "de-legis": "python -m kestrel_ingest.adapters.de_legis.live --hours 1",
    "ia-legis": "python -m kestrel_ingest.adapters.ia_legis.live --hours 1",
    "il-ilga": "python -m kestrel_ingest.adapters.il_ilga.live --hours 1",
    "ks-kslegislature": "python -m kestrel_ingest.adapters.ks_kslegislature.live --hours 1",
    "ky-lrc": "python -m kestrel_ingest.adapters.ky_lrc.live --hours 1",
    "la-legis": "python -m kestrel_ingest.adapters.la_legis.live --hours 1",
    "md-mgaleg": "python -m kestrel_ingest.adapters.md_mgaleg.live --hours 1",
    "me-legislature": "python -m kestrel_ingest.adapters.me_legislature.live --hours 1",
    "mi-legislature": "python -m kestrel_ingest.adapters.mi_legislature.live --hours 1",
    "mn-revisor": "python -m kestrel_ingest.adapters.mn_legislature.actions --hours 1",
    "mo-legislature": "python -m kestrel_ingest.adapters.mo_legislature.live --hours 1",
    "ms-billstatus": "python -m kestrel_ingest.adapters.ms_billstatus.live --hours 1",
    "nc-ncleg": "python -m kestrel_ingest.adapters.nc_ncleg.live --hours 1",
    "ne-legislature": "python -m kestrel_ingest.adapters.ne_legislature.live --hours 1",
    "ny-nysenate": "python -m kestrel_ingest.adapters.ny_nysenate.live --hours 1",
    "ok-okhouse": "python -m kestrel_ingest.adapters.ok_okhouse.live --hours 1",
    "or-olis": "python -m kestrel_ingest.adapters.or_olis.live --hours 1",
    "pa-palegis": "python -m kestrel_ingest.adapters.pa_palegis.live --hours 1",
    "pa-palegis-votes": "python -m kestrel_ingest.adapters.pa_palegis.votes --hours 1",
    "pr-sutra": "python -m kestrel_ingest.adapters.pr_sutra.live --hours 1",
    "ri-rilegislature": "python -m kestrel_ingest.adapters.ri_rilegislature.live --hours 1",
    "us-senate-press": "python -m kestrel_ingest.adapters.us_senate_press.live --hours 1",
    "wi-legis": "python -m kestrel_ingest.adapters.wi_legis.live --hours 1",
    "wy-wyoleg": "python -m kestrel_ingest.adapters.wy_wyoleg.live --hours 1",
    # K-762 (decision 0726), third batch: Congress's votes runner stands up for an hour.
    "votes": "python -m kestrel_ingest.congress.live votes --hours 1",
    # K-762 (decision 0726), fourth batch.
    "al-alison": "python -m kestrel_ingest.adapters.al_alison.live --hours 1",
    "nd-legis": "python -m kestrel_ingest.adapters.nd_legis.live --hours 1",
    "ct-cga": "python -m kestrel_ingest.adapters.ct_cga.live --hours 1",
    "ga-legis": "python -m kestrel_ingest.adapters.ga_legis.live --hours 1",
    # K-862 (decision 0772): Texas and Montana pollers.
    "tx-tlo": "python -m kestrel_ingest.adapters.tx_tlo.live --hours 1",
    "mt-legmt": "python -m kestrel_ingest.adapters.mt_legmt.live --hours 1",
    "ma-bills": "python -m kestrel_ingest.adapters.ma_malegislature.bills_live --hours 1 --every 30",
}
# Jobs the worker server must not run at all, each with its decision.
OFF = {
    "nh-gencourt",  # decision 0502: gc.nh.gov refuses the worker server's address
}


def _jobs() -> list[tuple[str, str]]:
    """(schedule, command) of every active job line."""
    out = []
    for line in CRONTAB.read_text().splitlines():
        m = JOB.match(line)
        if m:
            out.append((m.group(1), m.group(2)))
    return out


def _module(command: str) -> str | None:
    m = re.search(r"python -m (\S+)", command)
    return m.group(1) if m else None


def _argv(command: str) -> str | None:
    m = re.search(r"(python -m .*?) >>", command)
    return m.group(1) if m else None


def _cron(calendar: str) -> list[str]:
    """The cron lines' schedule fields (and a leading sleep) for a systemd OnCalendar."""
    day, clock = calendar.split(" ")
    assert day == "*-*-*"
    hour, minute, second = clock.split(":")

    def one(spec: str) -> str:
        if spec == "*":
            return "*"
        if "/" in spec:
            start, step = spec.split("/")
            return f"*/{step}" if int(start) == 0 else f"{int(start)}-59/{step}"
        return ",".join(str(int(x)) for x in spec.split(","))

    fields = f"{one(minute)} {one(hour)} * * * "
    if second == "00":
        return [fields]
    assert second == "00,30"
    return [fields, fields + "sleep 30 && "]


def _archbox() -> list[tuple[str, str, str]]:
    return [tuple(x.split("|")) for x in ARCHBOX.strip().splitlines()]  # type: ignore[misc]


def test_every_archbox_job_has_its_active_lines_at_its_schedule() -> None:
    jobs = _jobs()
    for name, calendar, argv in _archbox():
        argv = DECIDED_ARGV.get(name, argv)
        lines = [(s, c) for s, c in jobs if _argv(c) == argv]
        if name in OFF:
            assert lines == [], (name, lines)
            continue
        expected = [DECIDED[name]] if name in DECIDED else _cron(calendar)
        got = sorted(s + ("sleep 30 && " if c.startswith("sleep 30 && ") else "") for s, c in lines)
        assert got == sorted(expected), (name, got, expected)


def test_one_line_per_job() -> None:
    """K-762 (decision 0726) turned the House floor's 30-second pair into one poller line, so no
    job has two lines any more."""
    seen: dict[str, int] = defaultdict(int)
    for _, command in _jobs():
        seen[command.removeprefix("sleep 30 && ")] += 1
    twice = {c for c, n in seen.items() if n > 1}
    assert twice == set(), twice


def test_every_poller_has_one_slot_free_hour_long_line() -> None:
    """K-762 (decision 0726): every converted runner is one one-minute flock start of --hours 1,
    outside slot.sh, so it stays up for an hour and takes no kc-slot slot."""
    jobs = _jobs()
    for module in POLLERS:
        lines = [(s, c) for s, c in jobs if _module(c) == module]
        assert len(lines) == 1, (module, lines)
        schedule, command = lines[0]
        assert schedule == "* * * * * ", (module, schedule)
        assert command.startswith("flock -n /tmp/kestrel-"), (module, command)
        assert "slot.sh" not in command, (module, command)
        assert f"python -m {module} --hours 1 >>" in command, (module, command)
    for key in CONGRESS_POLLERS:
        module, subcommand = key.split()
        lines = [(s, c) for s, c in jobs if f"python -m {module} {subcommand} " in c]
        assert len(lines) == 1, (key, lines)
        schedule, command = lines[0]
        assert schedule == "* * * * * ", (key, schedule)
        assert command.startswith("flock -n /tmp/kestrel-"), (key, command)
        assert "slot.sh" not in command, (key, command)
        assert f"python -m {module} {subcommand} --hours 1 >>" in command, (key, command)


def test_kc_free_re_matches_every_poller() -> None:
    slot = (ROOT / "infra" / "worker" / "slot.sh").read_text()
    m = re.search(r'free_re="\$\{KC_FREE_RE:-(\^.*?\$)\}"', slot)
    assert m is not None, "slot.sh has no default KC_FREE_RE"
    free = re.compile(m.group(1))
    for module in (
        *POLLERS,
        "kestrel_ingest.text.search_index --jobs",
        "kestrel_ingest.adapters.ma_malegislature.bills_live",
        "kestrel_ingest.alerts",
    ):
        assert free.match(module), module
    for key in CONGRESS_POLLERS:
        assert free.match(key), key
    assert not free.match("kestrel_ingest.adapters.sc_statehouse.live")
    assert not free.match("kestrel_ingest.adapters.mo_legislature.journal")
    # K-762 third batch: only the converted subcommands are free.
    assert not free.match("kestrel_ingest.congress.live votes-backfill")
    assert not free.match("kestrel_ingest.congress.live")
    # K-900: the search index's job poller is free, its backfill keeps a slot.
    assert not free.match("kestrel_ingest.text.search_index --backfill")
    assert not free.match("kestrel_ingest.text.search_index")
    # K-862 (decision 0772): policy embeddings run in the catch-up lane, not the live lane.
    cm = re.search(r'catchup_re="\$\{KC_CATCHUP_RE:-(\^.*?\))\}"', slot)
    assert cm is not None, "slot.sh has no default KC_CATCHUP_RE"
    assert re.compile(cm.group(1)).match("kestrel_ingest.text.embeddings")


def test_every_module_exists() -> None:
    roots = [ROOT / "services" / "ingest" / "src", ROOT / "services" / "ml" / "src"]
    for _, command in _jobs():
        module = _module(command)
        if module is None:
            continue
        parts = module.split(".")
        found = any(
            (r.joinpath(*parts).with_suffix(".py")).is_file()
            or (r.joinpath(*parts) / "__main__.py").is_file()
            for r in roots
        )
        assert found, module


def test_no_two_jobs_share_a_lock() -> None:
    """A lock is one job's own. Two lines share one only to queue a daily job behind another with
    `flock -w` (people, legislators), or when they are one module's jobs that all wait their turn,
    so that none skips its day (the state lobbying loads, decision 0861); the House floor's
    30-second pair is one poller line now."""
    by_lock: dict[str, list[str]] = defaultdict(list)
    for _, command in _jobs():
        m = re.search(r"flock (-[nw](?: \d+)?)(?: -o)? (\S+) (.*)$", command)
        if m:
            by_lock[m.group(2)].append(f"{m.group(1)} {m.group(3)}")
    for lock, uses in by_lock.items():
        if len(uses) == 1:
            continue
        same = len({u.split(" ", 1)[1] for u in uses}) == 1
        queued = sum(u.startswith("-n ") for u in uses) == 1
        turns = all(u.startswith("-w ") for u in uses) and len({_module(u) for u in uses}) == 1
        assert same or queued or turns, (lock, uses)


def test_every_job_but_the_free_pollers_goes_through_slot_sh() -> None:
    jobs = _jobs()
    assert len(jobs) >= 90
    for _, command in jobs:
        module = _module(command)
        # The self-update (K-439) is not a job: it deploys code and holds no database slot.
        if command.startswith("/srv/kestrel/infra/worker/update.sh "):
            continue
        key = module
        if module in ("kestrel_ingest.congress.live", "kestrel_ingest.text.search_index"):
            # K-762, K-900: slot.sh keys these modules on their first argument, so votes-backfill
            # and the index backfill keep a slot.
            found = re.search(rf"python -m {re.escape(module)} (\S+)", command)
            key = f"{module} {found.group(1)}" if found else module
        if key and FREE.match(key):
            assert SLOT not in command, command
        else:
            assert SLOT in command, command
            # The limiter wraps run.sh (or the Open States dispatcher), inside the job's lock.
            after = command.split(SLOT, 1)[1]
            wrapped = ("/srv/kestrel/infra/worker/run.sh ", "/srv/kestrel/infra/openstates/")
            assert after.startswith(wrapped), command
            if "flock" in command:
                assert command.index("flock") < command.index(SLOT)


def test_deploy_installs_the_limiter() -> None:
    deploy = (ROOT / "infra" / "worker" / "deploy.sh").read_text()
    assert "infra/worker/slot.sh" in deploy and "/var/lib/kestrel/slot" in deploy
    assert deploy.index("slot.sh") < deploy.index("crontab infra/cron/crontab")
    run = (ROOT / "infra" / "worker" / "run.sh").read_text()
    assert run.index("worker.disabled") < run.index('. "$env_file"')
