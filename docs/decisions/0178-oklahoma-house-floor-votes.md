# 0178 Oklahoma House floor votes from former.okhouse.gov

- Date: 2026-11-27
- Task: K-152 (decision 0151 added it; decision 0149 section 1 is its checklist; built on the K-105
  framework, decision 0150)

## Context

- `oklegislature.gov` disallows every generic agent (`Disallow: /`), so Oklahoma's bills,
  actions and votes come only from the Open States scrapers, at about 6 hours (decision 0149).
- The second read of the survey (decision 0151) found the House's own floor votes on
  `former.okhouse.gov`, which has no robots.txt. The owner approved the decision 0149 build order
  on 2026-11-26 and chose to build every fast adapter in parallel, one session per task.
- Re-checked on 2026-11-27, with the rule 13 User-Agent at 1 request per second:
  - `former.okhouse.gov/robots.txt` is 404, so nothing is disallowed. The host is the House's
    own site (the okhouse.gov home page links to it). No key, no payment.
  - `/Legislation/ShowVotes.aspx` shows "House Floor Votes for 2026 - 60th Legislature": the
    20 newest of 948 roll calls, newest first, each with date, measure, title, author, action
    and result, Yea/Nay counts, and a "Details" link to `OKH01971.TXT`. The page has no ETag or
    Last-Modified, but two fetches gave the same bytes, so its SHA-256 shows when it changed.
  - The audit's guessed path `/61LEG/` is wrong: that is the 404 the site's own viewer shows. The
    files are under `/<NN>LEG/` for the Legislature that took the vote: `/60LEG/OKH01971.TXT`.
    They are plain fixed-width text with an ETag and Last-Modified, and a conditional GET
    answers 304.
  - `OKH01971.TXT` was last modified at 21:20:12 GMT, 12 seconds after its printed time (4:20 PM
    Central). The House writes each file as the vote closes.
  - Roll call numbers run through the whole Legislature: OKH00001 (January 7, 2025) to OKH01971
    (May 14, 2026).
- The task also asked whether `oksenate.gov` floor vote pages are allowed. Its robots.txt is
  standard Drupal and allows them, but every page answers with a Sucuri CloudProxy JavaScript
  challenge (HTTP 307, "Javascript is required"). Getting past it means running the challenge
  script to obtain the cookie, which defeats a bot check the Senate chose to put up.

## Decision

1. **An `ok_okhouse` adapter for House floor roll calls.** `kestrel_ingest.adapters.ok_okhouse`
   (`parse`, `live`, `record`), registered as the `ok-okhouse` fast adapter, runs as
   `python -m kestrel_ingest.adapters.ok_okhouse.live` every 5 minutes in session and once a day
   out of session (decision 0149 section 1).
2. **The list is the change list; roll call numbers fill gaps.** Each run fetches the list once.
   An unchanged list (same SHA-256) is not stored again (rule 4), as with the House Clerk floor
   summary (decision 0153). A changed list is stored raw, then parsed (rule 3). Every number from
   the cursor's highest to the list's highest is fetched by its own URL, so a runner that was off
   while more than 20 votes went by misses none. A live run reads at most 120 new files.
3. **Oklahoma stays an Open States state for bills; the House feed outranks it for roll calls.**
   `ok-okhouse` is registered with `primary=False`, so `PRIMARY_SOURCE` has no Oklahoma entry.
   It is in `precedence.ROLL_CALL_SOURCE` beside AR, MA, MN, NJ and VT (decision 0095): a roll
   call Open States stored first (same chamber, day, ayes and nays) is taken over with no
   second `vote.recorded`, and Open States then skips it.
4. **Passage and failure reach users through `vote.recorded`.** Its payload carries the House's
   motion and result ("THIRD READING PASSED", "FOURTH READING FAILED") and the counts. No
   `core.early_actions` hint is written: that path (decision 0152) reads federal floor wording
   and settles against BILLSTATUS, and Oklahoma's action list belongs to Open States. The bill's
   stage still moves only when Open States brings the official action.
5. **Positions.** YEAS are aye and NAYS are nay (rule 9). EXCUSED is excused. CONSTITUTIONAL
   PRIVILEGE (a member with a personal interest who does not vote, Okla. Const. art. 5, sec. 24)
   is not voting. VACANCY counts empty seats, not casts.
6. **Each file must add up before anything is written.** Each block's names must number what
   its heading says, and the headings must match the summary. A file that fails is retried, then
   reported. It is never stored as a partial roll call. Every recorded file adds up to 101 seats
   with its vacancies.
7. **Motions and thresholds.** THIRD and FOURTH READING and ADOPT RESOLUTION are passage, with a
   majority of the members elected (art. 5, sec. 34). VETO OVERRIDE WITHOUT EMER. needs
   two-thirds of the members elected, and WITH EMER. needs three-fourths (art. 6, sec. 11),
   which the threshold list has no value for, so it is `other`. An EMERGENCY vote needs
   two-thirds (art. 5, sec. 58). A revenue bill's three-fourths (art. 5, sec. 33) is not shown in
   the file, so its passage stays a majority of the members elected. A roll call on no measure
   (SUSPEND HOUSE RULES, or TABLE AMENDMENT printed with `*`) is counted and skipped.
8. **Which session holds the bill.** Open States files Oklahoma by year (`2025`, `2026`) and by
   special session. A regular-session roll call goes to the vote's own year, else the
   Legislature's other year (a carried-over bill such as HB 1370). A special-session roll call
   goes to the special session whose dates cover the vote. The 60th Legislature is 2025 and 2026,
   counting from the 1st in 1907.
9. **Members.** Casts are matched to House members in core by printed surname. The House prints
   an initial when two members share a surname, for example `Caldwell (C)` and `West (T)`. The
   Speaker votes as "Mr. Speaker". `SPEAKERS` maps each Legislature to its Speaker (60th:
   Hilbert), and the 61st must be added when the House elects one in January 2027. Unlinked
   casts keep the printed name and are relinked when the roster changes (decision 0139).
10. **First run.** With no cursor, the run is a backfill of the roll calls the list shows, with
    no events and no deliveries (rule 5). Older roll calls stay with Open States, which already
    has them. A roll call stored later that was voted before the backfill ran is history and stays
    silent. A new Legislature (the list's heading changes) starts again at roll call 1, live.
11. **Retries.** A missing file, a file that fails its check, or a bill core does not hold yet
    is retried first on each later live run, up to 6 runs, then reported.
12. **The Senate is not added.** `oksenate.gov` serves a JavaScript bot challenge to every
    client. We do not run challenge scripts to get past it. The owner's ask list already holds
    the Legislative Service Bureau ask. Senate floor votes stay with Open States until the Senate
    offers a page without the challenge or gives permission.
13. **Freshness.** `ingest.freshness_targets` gets `('ok-okhouse', OK, 5 minutes, in session
    only)` by migration `k152_ok_okhouse` and in `schema.sql`. Spec section 5 gets the row.
14. **Cron.** The line is in `infra/cron/crontab`, commented out, until the owner says to turn it
    on (decision 0149 section 1 rule 8).

## Consequence

- In session, a House floor roll call should be stored and alerted within about 5 minutes of
  the vote: one cron interval plus a few seconds of fetching. That is unmeasured until the 61st
  Legislature convenes on 2027-02-01 (Open States' 2027 session date). Until then, only the
  fixtures show it.
- A quiet poll costs one request of about 120 KB every 5 minutes in session, about 35 MB a
  day. The site does not answer a conditional GET for the list, so the cost cannot be lower.
- The fixtures come from May 2026, the 60th Legislature's last floor days. The tests build the
  "before" lists from the recorded page.
- The live check, and confirming `/61LEG/` as the folder for the 61st, wait for the 2027
  session. Add the 61st Speaker to `SPEAKERS` on its first day.
- The audit's question for the Legislative Service Bureau ("confirm we may poll
  `former.okhouse.gov`") stays on the owner's ask list. The host has no robots.txt and the source
  is free, official and keyless, which decision 0092 approves in advance.
