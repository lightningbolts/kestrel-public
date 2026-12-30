# 0004 Open States backfill: restore, numbering sessions, and the os to core mapping

- Date: 2026-11-19
- Task: K-03

## Context

K-03 restores the Open States PostgreSQL dump into a staging database, loads every state from
`os` into `core` as a backfill run, and reports rows and disk size per state. The spec leaves
these points open:

1. Where the restored tables live, and how the normalizer reaches them. The dump puts its
   tables in `public`, and K-06 will have the scraper runner write `os` in the main database.
2. How a dump of about 11 GB meets rule 3 (raw payload in R2 before any parsing).
3. Which session numbers a bill outside Washington. Rule 6 says "two-year session", but many
   legislatures number per year or per special session, and Open States splits some
   legislatures into sessions that share one numbering.
4. How Open States identifiers, organizations, dates, and votes map onto the closed value sets
   in `schema.sql`, where Open States has no matching field (threshold, record kind).
5. The exact stage rules. Section 5 names the classifications but not the transitions.
6. Where fixtures come from. Rule 14 wants recorded fixtures from the real source.

The owner decided before the work began:

- The full dump (https://data.openstates.org/postgres/monthly/2026-11-public.pgdump,
  10,815,768,767 bytes) is not downloaded yet. This Mac has 20 GiB free, which is not enough.
  K-03 ships with fixture tests, the size report waits for the real run, and K-03 stays open.
- The 344 KB schema-only dump (https://data.openstates.org/postgres/schema/2026-11-schema.pgdump)
  may be downloaded, to match the real columns.
- Outside Washington, numbering sessions come from a per-state rule table.
- Section 5 says `BillSnapshot` is a Pydantic model, so pydantic 2.14.4 (MIT, over 1 MB with
  pydantic-core) is added.

## Decision

1. **Staging and `os`.** `scripts/openstates/restore-dump.sh` restores only the
   `opencivicdata_*` tables, their data, primary keys, and indexes into the staging database
   (`STAGING_DATABASE_URL`, `make staging-up` locally), then moves them from `public` to `os`.
   Foreign keys are skipped: staging is a read-only copy, and some point at tables that are not
   restored. Account tables in the dump (`auth_user` and the like) are never restored. The
   normalizer reads `os.opencivicdata_*` from `OS_DATABASE_URL` (default
   `STAGING_DATABASE_URL`) with plain SQL (rule 22) and writes core through `DATABASE_URL` as
   `kestrel_normalizer`. K-06 points `OS_DATABASE_URL` at the main database; the SQL is the same.
2. **Raw payload.** The dump file is the raw payload. The restore script uploads it to R2 at
   `openstates/postgres/<file name>` with the aws CLI (a host tool, not a Python dependency)
   before `pg_restore` runs, and writes a manifest with the URL, SHA-256, size, R2 key, and
   fetch time. Each state's backfill run writes one `ingest.raw_objects` row from the manifest,
   and every core row the run writes points at it. `--skip-r2` exists for local tests only.
3. **Numbering sessions** (`kestrel_ingest/openstates/numbering.py`). A state's rule maps each
   Open States session to its numbering session. Washington maps every session, special
   sessions included, to its biennium (decision 0002), so an Open States special session copy
   of HB 1000 and the regular copy are one bill. A state with no rule uses each Open States
   session as its own numbering session. Only rules checked against a state's own numbering go
   in the table. The size report lists, per state, the identifiers that repeat across Open
   States sessions with the same title: those are the candidates for the next rule. Open
   States sessions folded into another numbering session are kept as child sessions
   (`parent_id`, `bill_numbering = false`).
4. **Identifiers** (`kestrel_ingest/openstates/identifiers.py`). Washington goes through the
   Washington parser, so it returns the same `BillKey` as the fast adapter. Elsewhere the
   letters before the number are the bill type (`HB 1`, `A 1234`, `LB 12`; leading zeros
   dropped). The District of Columbia drops the council period (`B 26-0001` is type B, number
   1, because the period is the session). The origin chamber comes from the bill's
   organization. Anything else (for example `HB 12A`) is rejected and counted in the run's
   `errors`, and the run ends `partial`.
5. **Jurisdictions** (`kestrel_ingest/openstates/jurisdictions.py`). The 50 states, DC, and
   Puerto Rico, with FIPS code, legislature name, member titles, and the time zone of the
   capital. Chambers are `<abbr>-lower`, `<abbr>-upper`, and `<abbr>-legislature` for a
   one-house body (Nebraska, DC). Actions and votes that Open States files under the whole
   legislature of a two-house state (joint sessions) go to an `<abbr>-joint` chamber.
   Jurisdictions not in the table are skipped and listed in the report.
6. **Snapshot and hashes** (the shared `kestrel_ingest/snapshot.py` and `pipeline/normalize.py` since decision 0008). `content_hash` is SHA-256 of the
   snapshot's JSON with sorted keys and no spaces. `action_hash` is SHA-256 of the ISO date,
   the chamber id (empty when none), and the description in lower case with whitespace
   collapsed, joined by newlines. That is the same byte string as the K-05 pipeline, so a
   Washington action hashes the same from both sources (section 5, two sources for one
   state). A second identical action on one day gets `occurrence = 2`.
7. **Merged copies.** When two Open States bills share a key, the copy with the highest Open
   States id names the bill, and actions from every copy are kept. An action that appears in
   two copies (carried history) is kept once; an action repeated within one copy is kept as
   many times as that copy repeats it. Both Open States ids go in `core.bill_source_ids`.
8. **Dates.** A plain date is stored as is. A time with an offset is converted to the
   jurisdiction's zone with `kestrel_ingest.dates`. A time with no offset is a local time at
   the legislature, so the zone is attached first (decision 0002, point 8). A partial date is
   rejected and counted.
9. **Stage** (now the shared `kestrel_ingest/pipeline/stage.py`, decision 0008). Order: introduced, in_committee, passed_committee,
   passed_origin, in_second_chamber, passed_both, to_executive, vetoed, enacted, dead. A stage
   only moves forward. `referral-committee` and `committee-passage*` count in the origin
   chamber only. `passage` in the origin chamber is passed_origin (passed_both for a one-house
   body); an arrival in the other chamber after that is in_second_chamber, and `passage` there
   is passed_both. `executive-receipt` is to_executive, `executive-veto` is vetoed,
   `executive-signature` and `became-law` are enacted. A `veto-override-passage` in the one
   house, or in both houses, is enacted (`veto_overridden`). `failure` is dead, except after a
   veto or enactment. Reconsideration has no OCD classification and is not handled.
   `executive_action` and `enacted_on` follow from the same actions.
10. **Votes.** Open States options map to positions as follows: yes to aye, no to nay (rule 9),
    absent, excused, and not voting as named, abstain to present, and other to not_voting.
    `motion_kind` is committee (a committee organization or `committee-*`), amendment
    (`amendment-*`), override (`veto-override`), passage (`passage`), else other. Open States
    publishes no threshold, so `threshold` is other. `record_kind` is roll_call when the vote
    has person votes or a non-zero count, else unrecorded. `counts_match` compares person votes
    by option with the reported counts, and stays null when there are no person votes.
    Committee organizations become `core.committees` rows keyed by the Open States id. Votes
    on no bill (confirmations) are written once and left alone after that.
11. **Backfill only.** The normalizer refuses `live` and `replay` runs, because event writing
    through `core.record_event()` arrives with K-05 and K-06. A backfill run writes no events,
    no event keys, and no deliveries (rule 5). A second run over the same dump writes nothing
    but the run log (rule 4). A changed bill is rewritten, `changed_at` moves, and an action or
    vote the source stopped publishing gets `removed_at`.
12. **Not loaded in K-03:** sponsors, versions, documents, abstracts, and related bills. People
    come from openstates/people in K-04; vote casts link to a person by OCD person id once
    `core.people` has them, and keep `name_raw` until then.
13. **Fixtures.** Open States session downloads need an account, and the full dump is not
    downloaded, so the first fixtures (`services/ingest/tests/fixtures/openstates/`) are built
    by hand in the exact column formats of the 2026-11 schema dump. `os_tables.sql` is copied
    from that dump. After the real restore, `python -m kestrel_ingest.openstates.record_fixture`
    records real rows in the same format, and those replace the hand-built ones (rule 14).

## Consequence

- K-03 is not done until the full restore runs on the worker server. The steps are:

  ```bash
  scripts/openstates/restore-dump.sh --month 2026-11
  OS_DATABASE_URL=$STAGING_DATABASE_URL python -m kestrel_ingest.openstates.backfill \
    --manifest /var/lib/kestrel/openstates/2026-11-public.pgdump.manifest.json
  python -m kestrel_ingest.openstates.report \
    --manifest /var/lib/kestrel/openstates/2026-11-public.pgdump.manifest.json \
    --out docs/decisions/0004-k03-openstates-backfill-size-report.md
  ```

  The size report goes in `docs/decisions/0004-k03-openstates-backfill-size-report.md`. Its "match"
  column checks the "Done when" counts for each state.
- Each state outside Washington numbers per Open States session until someone checks its
  numbering and adds a rule. A new rule can merge bills that are already in core, so it needs
  a migration plan for those rows.
- K-05 builds a shared pipeline (`kestrel_ingest/pipeline/`, its own `snapshot.py`, stage
  machine, and commit path with events) at the same time. Whichever of the two pull requests
  merges second folds the other into one `BillSnapshot` and one commit path, so core has one
  writer. The Open States path needs from the shared model: several source keys per bill
  (merged copies), every OCD classification Open States uses (for example
  `committee-passage-favorable`), a committee key and a time on votes, and `counts_match`.
- The restore needs about 11 GB for the file and several times that for the restored tables
  on the worker server. Per spec section 14, the `os` tables can be dropped once core is
  built, and restored again from the file in R2.
