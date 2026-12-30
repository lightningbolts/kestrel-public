# 0231: The Ohio fast adapter on the SOLAR API

- Task: K-114
- Date: 2026-11-26
- Builds on: decision 0149 (section 1, the checklist every adapter follows, and the OH row), 0151
  (the K-114 row and the shared calendar helper), 0150 (the fast adapter framework), 0014
  (source precedence), 0092 (free vote sources approved in advance), 0020 (the Washington live
  runner)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter
in parallel, one session per task. This is the Ohio one.

The Ohio General Assembly publishes the SOLAR API at `search-prod.lis.state.oh.us/api/v2/`. It
is the legislature's own JSON API behind `legislature.ohio.gov`. It is free and needs no key.
Its `robots.txt` (`User-agent: *`, an empty `Disallow`) allows every path and sets no
`Crawl-delay`. It is official, free and keyless, and its data is the chambers' own record (the calendars are
the clerks' PDFs, and each action cites its journal page), so it falls under decision 0092 and
rule 1 and needs no new approval.

The live re-check on 2026-11-26 (Thanksgiving, so no posting lag could be measured) found:

1. **The legislation list** (`/<ga>/legislation/`) has one row per bill and resolution, 2,688
   in the 136th General Assembly, each with a `revno`. The body is 6.2 MB, or 460 KB with
   `Accept-Encoding: gzip`. There is no ETag, no Last-Modified, no conditional GET, and no
   filter (`?revno__gt=` is ignored). `Cache-Control: max-age=60`.
2. **A list row does not always show the newest version.** The S.B. 120 row showed "As Reported
   by the Senate Finance Committee" (`revno` 1218823), but the bill's versions already held "As
   Reported by the House Agriculture Committee" from November 24. A new version can therefore
   come without a list change. It does come with an action, the committee report or the passage
   that made it.
3. **Calendars are PDFs.** `/<ga>/calendars/house/` and `/senate/` list each floor calendar with
   its date and `revno`. The calendar itself is a PDF that `pypdf` (already a dependency) reads
   cleanly. The Senate list also holds the Rules calendar for the same day.
4. **Pending committee meetings** (`/<ga>/committees/meetings/<chamber>/<date>`) list the
   meetings on or after the date. Each row's `agenda_summary` names the agenda's bills ("H. B.
   No. 992, Am. S. B. No. 120"), so no agenda needs a request of its own. The per-meeting
   `agenda_items` and `testimony` payloads carry witness names, and the adapter never reads them
   (rule 11).
5. **Actions** (`/<ga>/legislation/<bill>/actions/`) have a timestamp (`occurred`), the
   chamber, an action code (`intro`, `refer`, `crpt`, `pass`, `concur`, `msg`, `confer`,
   `govern` families) and, for a vote, `yeas` and `nays` lists of member ids
   (`rep_king_angela_1`). `/<ga>/legislators/` maps those ids to names.
6. **`occurred` looks like the time the action was entered, not the time of the vote.** The House
   passed H.B. 405 from its calendar for the 2:00 PM session on November 18, 2026, and the action
   is stamped 8:53 PM. The lag from the floor to the API could only be measured in session.
7. **The governor's action** is not an action row. The enrolled version carries
   `governor_signed_date` and `effective_date`. A line-item veto (`govern_863`) and each override
   (`govern_858`, "Item passed notwithstanding objections of the Governor") are action rows.

## Decision

1. **Package.** `kestrel_ingest.adapters.oh_solar` (`endpoints`, `parse`, `live`, `record`),
   source `oh-solar`, cursor row (`oh-solar`, Ohio). Cron runs it every 2 minutes under `flock -n`.
   The line in `infra/cron/crontab` is commented out until the owner turns it on (decision 0149,
   section 1, rule 8).
2. **Each run**, in order:
   - Once a day: the general assembly list (to pick the regular assembly that covers today and
     date its session) and `/legislators/`.
   - The legislation list, at most every 4.5 minutes (5 minutes less cron jitter), fetched
     gzipped. A bill that is new, or whose row's `revno` moved, is fetched in full.
   - Today's floor calendars and committee agendas, built with the shared helper
     `kestrel_ingest.fast.agenda.DayBills` (decision 0151). This costs 4 requests a run, plus
     each calendar PDF dated today when its `revno` is new. Each bill they name has its
     `/actions/` read on every run.
   - A rotation through the remaining bills' `/actions/`, in number order, resuming where the
     last run stopped. Rotation reads start only while the run is under 100 seconds, or 30
     seconds on a day with no calendar and no committee meeting. Adopted simple resolutions (935
     of the 1,058 resolutions in the recorded list) are left out. A change to one still moves its
     list `revno`.
   - A bill whose actions differ from the last committed payload is fetched in full: its
     versions and meetings, reusing the actions just read. A full bill costs 3 requests.
3. **Raw first.** Every payload goes to the raw store with an `ingest.raw_objects` row before it
   is parsed, including unchanged actions payloads and the gzipped list exactly as received
   (rule 3). `PoliteClient.get` gains `accept_gzip`, which sends `Accept-Encoding: gzip` and
   returns the body still compressed. The parser decompresses a gzip body. The object store keeps
   one copy per digest, so an unchanged payload costs only its row.
4. **Identity (rule 6).** The bill key is the general assembly as the Open States session
   identifier ('136', from `openstates-scrapers` `oh/__init__.py`), the chamber, the type and the
   base number. SOLAR's `sb120` is `SB 120`, as in Open States. "Sub." and "Am." in a calendar or
   agenda name a version, not a bill. `ensure_oh` writes Ohio and its chambers through the shared
   seed, and the session row `136` (kind 'regular', 2025-01-06 to 2026-12-31 from the SOLAR list)
   with `on conflict do nothing`, so whichever of Open States and this adapter comes first creates
   it.
5. **Precedence.** The registry entry makes `oh-solar` Ohio's primary source (decision 0014).
   Open States keeps running as the backstop and fills only the fields this adapter lacks.
6. **Actions.** The date is `occurred` in Eastern time (rule 7). The description is the source's
   `action`; a referral adds its committee ("Refer to Committee: Agriculture"). Classes come from
   the code family and result (`parse.classify`). The governor's signature becomes one executive
   action, "Signed by the Governor", on `governor_signed_date`.
7. **Votes.** Every action with a `yeas` or `nays` list is a roll call: floor passage, concurrence,
   conference reports, overrides, and committee reports. The counts are the list lengths, so the
   casts always add up. The thresholds follow the Ohio Constitution, Article II: a majority of
   the members elected (section 15), and three-fifths for an override (section 16). A committee
   report's `yeas` and `nays` are the committee's own recorded vote on reporting the bill, so
   they are stored as a committee roll call (`motion_kind` 'committee'), not as report
   signatures (rule 9).
8. **Committees and hearings.** A committee named by an action or a meeting becomes a
   `CommitteeSnap` with source key `oh-solar/<lpid>`. Each of the bill's meetings becomes a hearing
   (cancelled when `canceled`).
9. **Shape checks.** A payload that lacks a field the parser reads raises `ShapeChanged`, so the
   bill fails with a clear error instead of writing bad rows (decision 0149, section 1, rule 9).
10. **Freshness.** `ingest.freshness_targets` gets ('oh-solar', Ohio, 5 minutes, in session only)
    by migration `k114_oh_solar` and in `schema.sql`. Spec section 5 lists 5 minutes for new
    versions and for actions on the day's calendared and agenda bills, and 45 minutes for other
    actions.

## Consequences

- **Request budget.** At 1 request per second, a run takes about 5 fixed requests, plus 1 for
  each bill on the day's calendars and agendas, plus 2 more for each changed bill. The rest of
  its 100 seconds goes to the rotation. With about 1,750 bills to rotate, the rotation's 45
  minutes holds while the day names about 15 bills or fewer. A heavy session day (50 calendared
  and agenda bills) stretches it to about 80 minutes. The calendared and agenda bills keep their
  5 minutes either way. The January live check should measure this.
- **New versions** reach the 5-minute target when they come with an action on a calendared or
  agenda bill, or with a list `revno` change. Otherwise they wait for the bill's next rotation
  read (finding 2).
- **Always in session.** Ohio's session row covers the whole two-year assembly, so the runner
  polls at every cron start all year. On a day with no calendar and no meeting the rotation
  budget drops to 30 seconds, about 1,000 requests an hour to the host.
- **The backfill** reads the list and every bill in full: about 8,000 requests, roughly 2.2 hours.
  Progress is saved every 25 bills. A bill that failed in the backfill is written quietly when
  it comes back, so its history never alerts (rule 5).
- **The tests** run on fixtures recorded once on 2026-11-26 for the legislative day of
  2026-11-18 (`services/ingest/tests/fixtures/oh_solar/README.md`). The earlier states the change
  tests need are made from those payloads, because the API keeps no history.
- **Still needs a live run** (Kestrel-1 is offline, and the cron line waits for the owner): the
  first backfill, the time from a floor or committee action to its appearance in the API
  (finding 6), and the rotation's real cycle on a session day. The 137th General Assembly starts
  in January 2027. Until SOLAR lists it, the runner stays on the 136th.
- **Left for later.** Casts and sponsors carry the SOLAR member id. No Ohio roster loader writes
  `core.person_source_ids`, so casts link to people only once one exists. Sponsors already match
  by name in the chamber (decision 0102). Special sessions (`general_assembly_135_special_1`) are
  not read. A full governor's veto has no field seen in the 136th; it would come as a `govern`
  action and is classed `executive-veto` when its text says so.
