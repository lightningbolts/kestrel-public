# 0309: The Georgia fast adapter on the site API

- Task: K-115 (step 2), built under K-232
- Date: 2026-11-28
- Builds on: decisions 0232 (step 1: the client and the recorder), 0045 (Georgia's site token),
  0149 (GA row), 0150 (the fast adapter framework), 0092 (free vote sources), 0095 (a separate
  roll call source), 0234 (a primary that owns the actions), 0236 (Alabama, the same layout)

## Context

Decision 0232 shipped `GeorgiaClient` and the recorder and left the parser and runner for when
real payloads were recorded. On 2026-11-28 the recorder ran once on the archbox through
`infra/worker/run.sh`. The token call worked (one token a run). The fixtures are in
`services/ingest/tests/fixtures/ga_legis` (about 260 KB).

What the recording showed, beyond decision 0232:

- `Vote/list/<chamber>/<sessionId>` takes the site's `ChamberType` number (House 1, Senate 2),
  not the name. The name answers 404. `api.vote_list_url` and the recorder now send the number.
- A vote list row has the id, caption, local time (no zone), and the yea, nay, not voting, and
  excused counts. `Vote/detail` gives each member's `memberVoted` code (0 yea, 1 nay, 2 excused,
  3 not voting; the recorded casts match the counts exactly) and the measures voted on. A House
  local calendar is one roll call on several bills.
- A bill's `statusHistory` is the site's status lines, newest first, with local times. They are
  the lines Open States stores as actions. Three lines have no chamber prefix: `Act N`,
  `Veto Vn`, and `Effective Date`. Open States files the first two under the Senate and the
  third as a joint action.
- Search pages hold 250 rows. 2025-2026 has 5,480 measures on 22 pages, and page 22 answers 204.
  Rows are not strictly in id order.
- Open States' Georgia version URLs are `http://www.legis.ga.gov/Legislation/<library>/<id>.pdf`.

## Decision

1. **Sources.** `ga-legis` holds the bills. `ga-legis-votes` holds the roll calls. That is
   Georgia's entry in `precedence.ROLL_CALL_SOURCE`, as Alabama's is in decision 0236, so a bill
   snapshot (which carries no votes) never removes a roll call. The roll call takes over Open
   States' copy by its tally (decision 0095).
2. **Sessions.** The runner watches the site's current session, plus any session whose
   `core.sessions` row covers today. A library maps to Open States' identifier: `20252026` to
   `2025_26`, and `2026EX` to `2026_ss`. A library of any other form (a second special session)
   is not guessed. Its bills raise `ShapeChanged` until someone adds the form.
3. **Actions.** The primary owns Georgia's actions (`owns_actions`, decision 0234):
   - `Act N` is an executive action classed `became-law`, and it sets `session_law_cite`.
   - `Veto Vn` is an executive action with no class. The `Date Vetoed by Governor` line is the
     veto.
   - `Effective Date` sets `effective_on`. It is not an action, because the date is often
     still ahead.
   - With their actor corrected, these lines would not match Open States' copies by hash, so
     the Open States rows are retired on the first write.
4. **Classes.** The prefixed lines take the classes Open States gives them, with three
   corrections:
   - an `Engrossed` line is not a passage;
   - agreeing to the other chamber's amendment or substitute is a `concurrence`;
   - a vote to reconsider is a `reconsideration`.
   The House refers a bill at its first reading, so the committee goes on the House `First
   Readers` line.
5. **Simple resolutions.** A resolution that the other chamber never acted on is a
   one-chamber measure, so its adoption is final.
6. **Versions.** A version's URL is Open States' form, so the primary takes over Open States'
   version at the same URL and announces nothing new.
7. **Roll call keys.** The key is `ga-legis-votes:<library>:<vote id>:<measure>`, so a local
   calendar is stored once on each bill it names. A roll call on a bill that core does not hold
   yet is retried for about a week of in-session runs. A roll call with no measure (an
   attendance call) is skipped. Casts link to a member who held the printed district in that
   chamber on the vote day, and only when the printed family name matches.
8. **Polling.**
   - The vote lists are read at every cron start (every 2 minutes in session).
   - The search sweep runs every 6 minutes, so a status change lands inside the task's
     10-minute target. K-115 asked for a 10-minute sweep, and that alone could miss the target.
   - A page whose bytes match the last sweep's is not stored again (rule 4).
   - Only a bill whose row digest changed is fetched.
   - Once a day the sweep re-reads every page, and every bill whose status moved in the last two
     days, to catch a new version filed under the same status.
9. **Backfill budget.** A backfill run fetches at most 600 details. It saves its cursor every
   25 bills or roll calls, and the next start continues it (K-232: no run holds a database
   connection for the two hours the whole session takes). A bill or roll call that fails during
   a backfill keeps its backfill flag through its retries, so it never writes an event.

## Consequences

- The freshness target is 10 minutes in session, from the task.
- The cron line is in `infra/cron/crontab`, commented out until the owner turns it on.
- Still to do:
  - The 2026 Special Session (id 1034) was not recorded. Its library form `2026EX` is mapped
    from the session list only.
  - No fixture pair from two real days exists. The change test makes the earlier day by
    editing the recorded answers, as the Michigan tests do.
  - A roll call stored within 5 minutes of the source has not been measured live yet.
