# 0389 One bill per carried-over bill in Oklahoma, Hawaii, New Hampshire and Virginia

- Date: 2026-11-30
- Task: K-316

## Context

Rule 6 keys a bill by its numbering session. Decision 0004 maps each Open States session to a
numbering session with a per-state rule table (`openstates/numbering.py`, `RULES`), where only a
rule checked against the state's own numbering may go. Until now only Washington had a rule.
Every other state was keyed by its Open States session, which is right for a legislature that
numbers its bills per year. It is wrong for four legislatures that number bills across a
two-year term and carry an unfinished bill into the second year under the same number.
Production (2026-11-30, read-only) held each such bill twice:

| State | Sessions | Pairs |
| --- | --- | --- |
| Oklahoma | 2025, 2026 | 3,115 |
| Hawaii | 2025, 2026 (and 9 in 2024, 2025, 2026) | 2,843 |
| Virginia | 2026, 2027 | 429 |
| Virginia | 2024, 2025 | 401 |
| New Hampshire | 2025, 2026 | 174 |

The public bill list, the bill page and the dashboards counted both copies. The fast adapters
for these states (K-116, K-138, K-145, K-152) also keyed by the year, so they kept writing the
second copy.

## Decision

### 1. The numbering checks

Each state is checked against its own numbering, from the recorded fixtures of its fast
adapter. All four pass, but not for every bill type. A type goes into a state's term only when
the check holds for that type.

- **Oklahoma** (60th Legislature, 2025-2026). The 2025 roll calls reach HB 2260 and SB 1171. The
  new bills of 2026 are HB 3021 to 4340 and SB 1427 to 2143. The 2026 roll calls on SB 2,
  SB 122, SB 382, SB 514, SB 650, SB 740, SB 833, SB 893 and HB 1370 are votes on bills
  introduced in 2025. Term types: HB, SB. Resolutions are not proven, so they stay per year.
- **Hawaii** (Legislature, 2025-2026). The 2026 Senate bill report jumps from SB 1669 (the end
  of 2025) to SB 2001. HB 328, HB 472, SB 99 and SB 278 were introduced in 2025 and appear in
  the 2026 reports under their numbers. Resolutions restart each year: HCR 4 of 2026 was
  introduced on 2026-01-23, and the 2026 HCR, HR, SCR and SR ranges all start at 1. So HCR 4 of
  2025 and HCR 4 of 2026 are two resolutions. Term types: HB, SB.
- **New Hampshire** (General Court, 2025-2026). The 2026 LSR table holds the retained 2025
  requests (LSR 25-xxxx) under their 2025 numbers (HB 54 to 773, SB 15 to 301, CACR 4 to 6,
  HCR 11). The new 2026 requests start at HB 1000, SB 400, CACR 9, HCR 12 and HR 19. The 2026
  docket carries the whole history of a retained bill, its 2025 rows included. Term types: HB,
  SB, CACR, HCR, HR.
- **Virginia** (General Assembly, even year to odd year: 2024-2025, 2026-2027). 443 of the 475
  bills in the 2027 file share a 2026 number. All 443 have the same title and `Carried_over=Y`.
  The new 2027 bills start above 2026's last: HB 1532, SB 837 and SR 173 (2026 ends at HB 1531,
  SB 836 and SR 172). HJ and SJ numbers are shared by continued joint resolutions only. Three
  bills continued in 2026 are not in the 2027 file (HB 30, HB 496, SB 328); they stay single
  bills of the term. Term types: HB, SB, HJ, SJ, SR.

### 2. The rule

`numbering.TERMS` names each state's term: whether the first year is odd, the body's name, and
the types the term numbers. `RULES` gains a `carryover` rule for each of the four states. It
maps a regular annual session to the term (`2025-2026`, named "2025-2026 Legislature",
"2025-2026 General Court" or "2026-2027 General Assembly", kind `biennium`). A special session
keeps its own numbering. Oklahoma's 2025S1, for example, stays its own session.

A bill of a type outside the term (a Hawaii resolution) keeps its year session as its key
(`key_session`, `year_key_session`). Each year stays a session row, a child of the term
(`parent_id`).

The brief asked for the years to be stored with `bill_numbering = false`. They stay `true`,
because the year still numbers the types outside the term (Hawaii's resolutions). Decision 0004
reads the flag as "this session numbers bills", and a year that numbers some bills does.
`figures.current_session` and the dashboards take top-level sessions only, so the flag on a
child changes nothing there.

The Open States loader (`openstates/source.py`) now reads a term state's two years as one
numbering session. It also merges the two Open States bills of one carried-over bill into one
snapshot. The same roll call can appear on both Open States bills, so the votes of a merged
bill are deduplicated by identity (chamber, date, motion, counts). Each identity is kept as
many times as it appears on any one copy.

### 3. Fast adapters

`ok_okhouse`, `hi_capitol`, `nh_gencourt` and `va_lis` key each bill of a term type by the
term, so the fast adapter and Open States resolve to the same bill. Each adapter makes the term
and puts its year under it when it makes the year (`numbering.ensure_term`). Their source keys
do not change.

`pipeline/commit.py` is not changed. It finds a bill by its source key first and moves it to
the snapshot's session when the content changes.

### 4. The merge

The merge command is `python -m kestrel_ingest.merge_carryover --state ok [--state ...]
[--dry-run]`. It runs in the normalizer (rule 2) on `KESTREL_NORMALIZER_DATABASE_URL`. The
module sits at `kestrel_ingest/merge_carryover.py`, not under `maintenance/` as the brief
suggested, because `kestrel_ingest/maintenance.py` is already a module and a package of that
name cannot sit beside it.

For each state, the merge first makes the terms and puts each stored year under its term. It
then groups the bills of the term's types, in the term or one of its years, by type and number.

For each group, one transaction does the following:

1. **Keep one bill.** By default this is the first-year row; it moves to the term.
2. **Move each copy's rows onto the kept bill**, where they are not already there:
   - actions, by `action_hash` and occurrence;
   - versions, by `source_version_key`, keeping the one with text, with the rows that point at
     a version repointed;
   - documents, by URL;
   - sponsors, by person and kind, or by name and kind when unlinked;
   - votes: all of them, with a duplicate of the same roll call retired through `removed_at`
     and `replaced_by`;
   - source ids, topics, relations in both directions, lobby links, and the other `core` and
     `ml` tables that reference `core.bills`.

   The kept bill takes the copy's content columns and `content_hash` only when the copy changed
   later and its hash differs. So `changed_at` moves only with the hash (rule 4).
3. **Event keys.** A copy's event key whose twin is already on the kept bill is deleted with
   its event. A twin that a delivery names is kept, renamed with `" (merged from <id>)"`, and
   moved, so the delivery keeps its event. The other keys move.
4. **Delete the copy.**

The merge writes no event and no delivery (rule 5). It does not call `core.record_event()`,
because it records nothing new.

**A second writer of the bill tables.** Decision 0008 makes `pipeline/commit.py` the only
writer of the bill tables (`test_single_writer.py`). The merge is the one other writer. It
writes no snapshot: it moves rows the stored copies already hold and deletes the rest, and it
never inserts into a bill table (a test checks this). `commit.py` stays out of this task (the
brief). The merge updates a fiscal rollup's bill list through `fiscal.rollup.replace_bill`, so
the rollup package stays the only writer of `core.fiscal_rollups`.

**App rows.** The normalizer cannot write or read `app` (rule 2, FORCE RLS), so two checks stop
the merge from deleting a copy that app rows point at:

- A copy that a non-cascading foreign key names (for example `app.watchlist_items`) raises a
  foreign key error.
- A cascade into `app` or `ml` (`app.bill_views`) shows in `pg_stat_xact_user_tables`. The merge
  compares those counts before and after the group and rolls the group back when any count grew.

When either check fires, the merge tries the group again with the next copy as the kept bill.
So when app rows point at one copy only, that copy is kept. When every copy has app rows, the
group is left in place and reported (`left ok HB 2000: a row in watchlist_items points at it`).

**Re-running.** The merge is resumable. A merged group no longer matches, so a second run
changes nothing.

`--dry-run` runs each group in its transaction and rolls it back. It prints the same counts
and the same left groups.

**The merge cursor.** A real run saves the `merge_carryover` cursor for the state.

### 5. The Open States runner waits for the merge

A live Open States run on a state with two stored copies would write the merged snapshot onto
one copy. It would then announce, as new, the actions only the other copy held. So the runner
skips a state in `TERMS` until that state's merge cursor exists: `is_due` is false, and `due`
and `run` print `waiting for python -m kestrel_ingest.merge_carryover --state xx`. An explicit
`--session` run is not held.

A fast adapter that polls before the merge moves its own copy into the term the first time
that copy's content changes. If the other copy is already in the term, that write fails on the
unique key and is logged. After the merge there is one bill and the conflict cannot occur.

### 6. Pages (no web change in this task)

- Bill URLs are `/bills/[state]/[session]/[id]`. `billIdByKey` (`apps/web/lib/data/public.ts`)
  matches the session identifier exactly, so a link to `/bills/ok/2026/...` stops resolving
  once the bill is in `2025-2026`. **Follow-up for the web app:** when a year identifier
  matches no bill, try its parent term and redirect permanently.
- The bill page shows the numbering session's name. That is now the term's name ("2025-2026
  Legislature", "2025-2026 General Court", "2026-2027 General Assembly"), not "2026 Regular
  Session".
- `currentSession` picks top-level sessions, so the current session of these states becomes
  the term. A Hawaii resolution stays in its year (a child of the term), and its page would show
  the past-session banner ("This bill is from the 2026 session"). **Follow-up:** treat a child
  of the current session as current.
- The bill list and the dashboards count one bill per carried-over bill once merged. The
  dashboard and map jobs (`figure_session`) take top-level sessions, so a figure scoped to the
  term leaves out Hawaii's resolutions in the child years; the bill list query
  (`lib/data/public.ts`) already includes children.

### 7. Order of operations (the Mac session, with the owner's approval of 2026-11-30)

1. Deploy. The Open States runner pauses Oklahoma, Hawaii, New Hampshire and Virginia by itself.
2. Run `python -m kestrel_ingest.merge_carryover --state ok --state hi --state nh --state va
   --dry-run` on the worker. Read the counts and the left groups.
3. For each left group, the web app moves its app rows to the copy that will be kept
   (`watchlist_items`, `notes`, `positions`, `lobby_activity`, `bill_views`,
   `text_annotations`, `amendment_drafts`, and the version a position names, matched by
   `source_version_key`). This is a one-off web script, written as its own task.
4. Run the merge without `--dry-run`, one state at a time. Each state's cursor lets its Open
   States runs resume.
5. Run the merge again after step 3 for any group still left. It picks up only those.

The 9 Hawaii bills that also have a 2024 copy keep that copy. 2024 belongs to the 2023-2024
term, and a bill does not carry over across terms.

## Consequence

- One bill per carried-over bill, keyed by its term, from both Open States and the fast
  adapter. Texas special sessions and the Illinois 103rd and 104th General Assemblies stay
  separate bills, and so does each Hawaii resolution of each year.
- The four states' Open States runs stop until the merge runs in production.
- Bill URLs that name the year break until the web follow-up adds the redirect.
