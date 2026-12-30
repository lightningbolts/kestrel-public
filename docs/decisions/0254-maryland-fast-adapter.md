# 0254: The Maryland fast adapter (floor proceedings and the master list)

- Task: K-118
- Date: 2026-11-26
- Builds on: decision 0149 (section 1, the MD row), 0151 (the K-118 row: the floor check), 0150
  (the fast adapter framework), 0014 (source precedence), 0092 (official free sources)
- Owner's approval: the owner approved the decision 0149 build order on 2026-11-26 and chose to
  build every adapter in that order in parallel, one session per task.

## Context

The General Assembly publishes everything on `mgaleg.maryland.gov`. It needs no key and costs
nothing, and it is the legislature's own site (rule 1, decision 0092). Re-checked live on
2026-11-26 and 2026-11-27 (UTC) while recording the fixtures:

- `robots.txt` answers 404, so every path is allowed. Kestrel still paces at 1 request per
  second with the rule 13 User-Agent (`PoliteClient`).
- **The master list.** `/{year}RS/misc/billsmasterlist/legislation.json` is one JSON list of
  every bill of the session (2,671 for 2026, 8 MB). It honors `ETag` and `If-Modified-Since`
  with a 304. Every record carries `StatusCurrentAsOf`, but in the recording every record holds
  the same stamp (2026-11-13T11:57:19.330): it is the time the list was published, not the time
  the bill changed. The next session's list (2027RS) is an empty body until prefiling opens.
- **The bill page.** `/mgawebsite/Legislation/Details/{bill}?ys={code}` holds the full history
  in `table#detailsHistory`: chamber (House, Senate, Post Passage, or empty for an attachment
  row such as a bill text or a vote), calendar date, legislative date, action, and the
  proceedings link. Attachment rows link the bill texts and every roll call PDF.
- **Roll calls.** Floor tally sheets at `/{code}/votes/{house|senate}/NNNN.pdf` print the counts
  and one section of names per position. Committee voting records at
  `/{code}/votes_comm/{bill}_{cmte}.pdf` print a check mark per member under Yea, Nay, Abstain,
  Excused, or Absent, with a Totals row. All 43 recorded PDFs parse with their names adding up to
  their printed counts.
- **The floor.** The floor page polls `POST /mgawebsite/FloorActions/CheckProceedingsChanged`
  (`{"id":"house"|"senate","viewPage":"FollowBothChambers"}`) every 15 seconds; out of session
  it answers `{"ProceedingsChanged":false}`. `GET GetProceedings/{chamber}` answers HTTP 500 out
  of session, so its format cannot be recorded until the session opens on January 13, 2027.
  Both are undocumented: the shape may change without notice (decision 0149, section 1, item 9).

## Decision

1. **Package.** `kestrel_ingest.adapters.md_mgaleg`, run every minute from cron as
   `python -m kestrel_ingest.adapters.md_mgaleg.live` under `flock -n`. Its cursor is the
   `('md-mgaleg', Maryland)` row of `ingest.cursors`. It is Maryland's primary source
   (`fast/registry.py`); Open States stays the backstop.
2. **Floor actions within 5 minutes.** At each start in session, the runner makes the change
   check for both chambers. When a chamber reports a change, or its proceedings were last read
   4 minutes ago or more, it reads `GetProceedings/{chamber}`, stores it raw, and, when the body
   changed, queues every bill number it names, ahead of all other bills. Those bills' pages are
   read in the same run. The timed read keeps the 5-minute bound even if the change check means
   something else in session. A 500 is counted (`proceedings_unavailable`), not an error. The
   runner reads only bill numbers out of the proceedings (a regular expression on the text), so
   it needs no knowledge of their layout; the floor action itself comes from the bill page.
3. **Other actions within 1 hour.** A conditional GET of the master list every 15 minutes. A
   changed list is stored raw, and each record is compared with the digest of the record last
   committed for that bill. **The digest leaves out `StatusCurrentAsOf`**, because that stamp
   changes for every bill on every publish; TASKS.md said to diff on it, and that would read all
   2,671 pages on each publish. A bill whose record changed is queued.
4. **Bills are read in a time budget.** Each run spends at most 240 seconds reading bills, 25 to
   a commit. Bills not reached wait in the cursor (`pending`) for the next start, floor bills
   first. A bill that fails is retried by the next 5 runs, then reported as a run error.
5. **Roll calls.** Floor sheets are numbered in sequence and posted once, so a sheet already
   stored is read back from the raw store by its SHA-256 (`sheets` in the cursor). Committee
   records are fetched again each time the bill is read, because a committee can repost one
   under the same name. A sheet whose names do not add up to its counts keeps the counts and
   drops the casts (`count_failed`, spec section 15). Floor passage is `majority_elected`; a veto
   override is `three_fifths_elected` (Constitution, Article II, section 17).
6. **Dates.** An action's date is the history's calendar date, the day it happened. The
   legislative date (a session day can run past midnight on the calendar) is not stored.
7. **Committees.** No `core.committees` rows are created. Actions carry the committee name in
   `committee_ref`, and committee votes have no `committee_source_key`. A Maryland committee
   list is follow-up work.
8. **Sessions.** The runner follows the regular session: the code is the year's (`2026RS`), and
   from December 1 the next year's, when prefiling opens. Its `core.sessions` row is created
   when missing (`on conflict do nothing`, so an Open States row of the same identifier wins),
   with the constitutional dates: the second Wednesday of January, for 90 days. The identifiers
   follow Open States: `2026` for the regular session and `2026s1` for a special session.
   Special sessions are not followed yet. A bill short of passage after sine die is dead.
9. **Shape checks.** The master list (a list of records with every field the adapter reads), the
   history table (five cells a row), and each PDF (its headings, counts and dates) are checked;
   a changed shape stops that bill with `ShapeChanged` instead of writing bad rows.
10. **Fixtures.** Recorded once on 2026-11-27 (UTC) from the 2026 session, which had ended:
    the whole master list, thirteen bill pages chosen for their outcomes, and every roll call PDF
    they link (`tests/fixtures/md_mgaleg/README.md`).
11. **Freshness.** One `ingest.freshness_targets` row, `md-mgaleg` at 5 minutes, in session only,
    and a line in spec section 5 (5 minutes for floor actions, 1 hour for other actions).
12. **Cron.** The line is in `infra/cron/crontab`, commented out, and is not deployed until the
    owner says so.

## Consequences

- In session a run costs 2 POSTs a minute, at most 2 proceedings reads, a 304 every 15 minutes,
  and one page plus its new roll calls per changed bill. A publish that changes many bills is
  worked off over several starts.
- **Waits for January 13, 2027 (the first live check):**
  - record the proceedings format and the in-session answer of the change check;
  - confirm that a floor action reaches `core.bill_events` within 5 minutes and a master list
    change within 1 hour;
  - check whether `StatusCurrentAsOf` changes per bill in session;
  - check the Open States Maryland session identifiers and action dates in the production `os`
    schema. If Open States dates an action by its legislative date, the two sources can write
    the same action twice around midnight.
- The backfill of the 2026 session (2,671 bill pages and the roll call PDFs they link, at 1 request a second) runs on the worker server.
- Follow-up: Maryland committee rows, special sessions, and fiscal notes from the page.
