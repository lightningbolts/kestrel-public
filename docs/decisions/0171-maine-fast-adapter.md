# 0171 The Maine fast adapter on the Bill Tracker backend

- Date: 2026-11-26
- Task: K-139
- Builds on: decision 0149 (section 1, the checklist every adapter follows; the ME row; rule 9,
  undocumented APIs), 0151 (the second read of every source), 0150 (the fast adapter
  framework), 0092 (free official sources approved in advance), 0014 (source precedence)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter
in parallel, one session per task. This is the Maine one.

The Maine Legislature's Bill Tracker (`legislature.maine.gov/billtracker`) is a single-page app
backed by a Breeze OData service at `legislature.maine.gov/backendLM/breeze/data/`. It is the
Legislature's own, free, and keyless, and it is the data the Legislature's own site shows, so it
falls under decision 0092 and rule 1 and needs no new approval. **It is undocumented, so its
shape may change without notice (decision 0149, rule 9).** The adapter checks every row it reads
and stops with a clear error when a row no longer fits.

The re-check on 2026-11-26 (out of session: the 132nd adjourned sine die on 2026-04-29, and the
133rd convenes on 2026-12-02) found:

1. **robots.txt** allows `/backendLM/`. It disallows only LawMakerWeb and two old search pages,
   which the adapter never reads. No `Crawl-delay`, so 1 request per second (rule 12).
2. **No ETag and no Last-Modified**, so no conditional GET. `$filter`, `$orderby`, `$top`,
   `$select` and `$expand` all work.
3. **`Stamp`** is one row per bill action (`StampID`, `LegislativeItemID`, `StampDate`,
   `Chamber` H or S, `StampText` with `[B]` bold marks and `^` line breaks). Clerks backdate
   entries: a stamp entered late carries the floor date, so `StampDate` cannot be the cursor.
   `StampID` only grows.
4. **`Rollcall`** is one row per roll call, with `Yeas`, `Nays`, `Excused` and `NotVoting`, and
   `RollcallDetail` holds each member's position: `Y`, `N`, `E`, `X` (absent; the chambers
   print `NotVoting` as "Absent"), and `Z`, which the Bill Tracker labels "Restricted" (a member
   barred from voting). `RollcallID` only grows.
5. **`LegislativeItem`** is every paper: bills (with an `LDNum`), and orders, communications and
   confirmations (with none). `PaperType` SP is a Senate paper and HP a House paper. The
   governor's action is not a stamp: it is in the item's own `GovernorAction` (S, ES, LNS,
   ELNS), `GovernorActionDate` and `Chapter` fields, with `FinalLawType` (ACTPUB, ACTPS,
   RESOLV) for the law's kind.
6. **`LegislativeSession`** names each legislature ("132nd Legislature", SessionID 16) and
   marks the current one `IsDefault`. It carries no session dates.

## Decision

1. **Package.** `kestrel_ingest.adapters.me_legislature` (`endpoints`, `parse`, `sessions`,
   `live`, `record`), source `me-legislature`, cursor row (`me-legislature`, Maine), registered
   in `kestrel_ingest.fast.registry` as Maine's primary source with a 5-minute target. Cron runs
   it every 2 minutes under `flock -n`. The line in `infra/cron/crontab` stays commented out
   until the owner turns it on (decision 0149, section 1, rule 8).
2. **The cursor is the IDs**, never `StampDate`: the last `StampID` and `RollcallID`, plus a
   digest of each recent governor's action, the bills to retry, and the bills whose roll calls
   are still waiting for their positions.
3. **A live run reads three change lists**: `Stamp` after the last `StampID`, `Rollcall` after
   the last `RollcallID` (positions can be entered after the stamp), and the bills with a
   governor's action dated in the last 14 days (a signature changes only the item's fields, so
   the digest is compared). Each list is paged 500 rows at a time, up to 10 pages a run. Then it
   reads every changed bill with an LD number, 25 at a time, with its stamps, sponsors and roll
   calls. A quiet poll costs 3 requests. A paper with no LD number is not a bill and is counted
   as `not_bills`.
4. **A bill whose roll call positions do not add up yet** is read again every 10 minutes for up
   to 3 days. **A bill that fails** to parse or commit is retried on the next 5 runs, then
   reported and dropped; the other bills still commit.
5. **A shape change stops the run.** Every field `parse` reads is checked for presence and
   type. A missing field, a wrong type, an object where a list was expected, or an unknown vote
   code raises `ShapeChanged` with the entity and field (for example "Stamp: field StampText is
   missing"). The run fails with that error and keeps its cursor, so nothing is skipped once the
   adapter is fixed. This holds inside a bill too: a shape change is never treated as one bad
   bill.
6. **Bill identity (rule 6).** The session is the legislature's number (`132`), the origin
   chamber comes from the paper type (SP `me-upper`, HP `me-lower`), the type is `LD`, and the
   number is `LDNum`. The source key is `132/LD 127`.
7. **Actions.** A stamp's text loses its markup, its `^` breaks split it into parts, and each
   part is classified; the stamp's classes are the union. Patterns cover receipt and reference
   (including the Senate's "suggested and ordered printed REFERENCE"), committee reports, first
   reading, engrossment (also "CONCURRED to ... PASSAGE TO BE ENGROSSED"), enactment and final
   passage, concurrence, "Placed in Legislative Files (DEAD)", and vetoes. A part that reports a
   reconsideration is classified only as `reconsideration`, and a part with "FAILED" adds no
   class. A stamp's date is `StampDate` as printed, which is Maine wall time (rule 7). Stamps
   are ordered by date, then by ID. The committee named after "Committee on" is title-cased.
8. **The governor's action** becomes one executive action on `GovernorActionDate`: S and ES
   `executive-signature` ("Signed by the Governor", "... as an emergency"), LNS and ELNS
   `became-law` ("Became law without the Governor's signature"). Any other code, or a date with
   no code, adds no action. A chapter becomes the session law cite, `P.L. 2025, c. 773` (P.&S.L.
   for a private and special law, Resolves for a resolve), with the legislature's first year.
9. **Votes say Aye and Nay (rule 9).** Y aye, N nay, E excused, X absent, Z not voting. The
   threshold is two-thirds of those present for a veto override, two-thirds of those elected for
   an emergency enactment, and a majority of those voting otherwise. The source key is
   `rollcall/<RollcallID>`.
10. **Sessions.** The backend has no session dates, so `sessions.ensure_me` writes the
    legislature's parent row and its regular sessions at their statutory dates (Maine
    Constitution, Article IV, Part Third, Section 1, and 3 M.R.S. section 2): the 133rd's first
    regular session from 2026-12-02 to 2027-06-16, and its second from 2028-01-05 to
    2028-04-19. In session, the runner is due every start; out of session, once a day.
11. **First run.** With no cursor, the run notes the newest `StampID` and `RollcallID` and the
    recent governor's actions first, then reads every LD of the default legislature, 100 a page,
    as a backfill run: no events and no deliveries (rule 5). Progress is saved after each page.
12. **Fixtures.** Maine was out of session, so the fixtures replay the end of the 132nd's second
    regular session (decision 0149, section 1, rule 7): a backfill on 2026-04-14 and a live run
    on 2026-04-30, over LD 127, LD 323 and a House communication. The runner's change-list URLs
    return the whole legislature, so each fixture is the real answer to a narrower query on the
    same entity, order and cursor, and `manifest.json` names both URLs. The backend keeps no
    history, so the backfill's page is derived from the real read by taking out what came after
    the backfill (`record.as_of`). `tests/fixtures/me_legislature/README.md` lists every file.

## Consequences

- A new stamp reaches `core.bill_events` on the next start after the clerk enters it: within
  2 minutes of entry, plus one run. The tests prove the path on recorded data; the end-to-end
  5 minutes needs a live run in session.
- Open States stays the fallback. The fast adapter only overrides it for a bill it holds
  (decision 0014), so registering it before cron is deployed changes nothing.
- These need a live run and are not proved by the fixtures:
  - that `132` and the SP/HP origin chamber key the same bills Open States already wrote, so
    the two sources merge instead of doubling;
  - the real posting lag in session and the 5-minute target;
  - veto and override stamp wording (none in the fixtures);
  - a stamp edited in place keeps its ID, so the ID cursor does not see the edit;
  - a session extended past its statutory date needs its end date changed;
  - Maine's committees are joint, so a committee name may not match a chamber committee row.
- If the backend changes shape, the runner stops with the field named, and Maine falls back to
  Open States until the adapter is fixed.
