# 0230 The Texas fast adapter on the TLO FTP change lists

- Date: 2026-11-26
- Task: K-110
- Builds on: decisions 0149 (the survey, TX row, and section 1), 0150 (the framework), 0151 (the
  amendment), 0014 (source precedence), 0057 (versions)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter
in parallel, one session each; this is the Texas one. Texas bills come today from the Open States
scraper, about every 6 hours, and that scraper itself reads every bill file on the Texas
Legislative Council's FTP site.

The TLC publishes the same data on anonymous FTP (`ftp.legis.state.tx.us`), and its
`Acceptable_Use_FTP_Public_Site.txt` asks data firms to use the FTP site instead of mining the
website. Read on 2026-11-26 and 27:

- `/bills/<session>/billhistory/<type>/<group>/<id>.xml` holds each bill's history: actions with
  dates and action codes (H, S, E for the executive), authors and sponsors, subjects, committee
  status with tallies, and the text, analysis and fiscal note links.
- `history_periodic.xml` lists the bills changed today as `<bill id path timestamp>`, one line per
  hourly batch (a bill changed in two batches appears twice). `history.xml` lists the previous
  day, rewritten at 2:00 AM Central. Both are `<bills />` on a day with no change. Old sessions
  (891, 883, 88R) still hold their last day, which is where the recorded lists come from.
- The session folder names are Open States's session identifiers (`89R`, `891`, `90R`), so the
  two sources name one session the same way.
- The server answers NLST with full paths, refuses `CLNT` and `MLSD`, and has MDTM.
- `capitol.texas.gov` robots.txt allows `/MyTLO/RSS/` and disallows `/BillLookup/`, `/Reports/`
  and `/TLODOCS/`. The RSS feed `todaysbillspassed` (and its siblings `todaysfiledhouse`,
  `todaysbilltext` and others) is built on each request (`Cache-Control: no-cache`), so its
  freshness is the TLC database's own. On 2026-11-27 every feed had only its placeholder item
  ("No bills have been passed today."), so the shape of a real item could not be recorded.
- The FTP `journals/` folder stops at 2013 (83R). The current House and Senate journals are on
  `journals.house.texas.gov` and `journals.senate.texas.gov`, single-page apps that answer every
  path, `/robots.txt` included, with the app's HTML, and load the journals from an undocumented
  API.

## Decision

1. **`kestrel_ingest.adapters.tx_tlo`** is the Texas fast adapter (`tx-tlo`) and the primary
   source for Texas in `fast/registry.py`. Open States keeps running as the backstop.
2. **What a run reads.** It watches the newest Texas session in `core.sessions` and any other
   that ended within 45 days. For each, it checks both change lists by MDTM (one command when
   unchanged), stores a changed list raw, and fetches each bill the lists name with a batch time
   newer than the one it last committed for that bill. A path in a list must be the one the
   runner would compute for that bill in that session, or it is refused and logged.
3. **One FTP login per run.** `FtpClient.open(host)` gives an `FtpSession` that reuses the login
   for many files and lists a folder by NLST. A bill then costs 3 paced commands (TYPE, PASV,
   RETR) instead of 9, about 3 seconds at 1 request per second. `FtpClient.get` is unchanged in
   what it does: it opens one session per call, as before.
4. **The first read of a session is a backfill** (rule 5): it reads both lists for their batch
   times, lists the session's folders, and commits every bill silently, saving its place every 50
   bills. A called session added later to `core.sessions` is backfilled the same way inside a
   live run. The 90th Legislature had about 1,700 prefiled bills on 2026-11-27, so its backfill
   takes about 90 minutes; flock skips the cron starts while it runs.
5. **Same action text as Open States.** The action is the source's description, without its
   comment (`Record vote`, not `Record vote RV#226`), and its chamber comes from the action code.
   Open States stores the same file the same way, so both give each action one hash (rule 8) and
   the takeover is one row per action. The version key is the version's description and an empty
   date (`Introduced|`) and the URL is the PDF link, as Open States has them. The action classes
   are this adapter's own patterns, written from the recorded descriptions; Open States's GPL
   rules are not used (rule 22). Hearings scheduled in the history ("Scheduled for public hearing
   on . . .") are kept as actions, which Open States drops.
6. **The primary takes over a secondary's version at the same URL** (`pipeline/commit.py`). Until
   now the primary added its own version rows next to the secondary's, which for Texas would have
   collided on the key (`bill_id, source_version_key`) or, with other keys, listed every version
   twice. Now, like an action, a version at the same URL becomes the primary's row, its text kept,
   with no second `version.added`. A secondary's version at another URL is left alone.
7. **`session_ended` stays false**, as for Open States: setting it on the day a session ends would
   change every bill's hash and alert on each one. The stage machine's death rule waits for a
   source that says so.
8. **Freshness: 1 hour in session**, the change list's own cadence, by migration `k110_tx_tlo`,
   `schema.sql` and spec section 5. Cron starts the runner every 10 minutes (`3-59/10`); the line
   is in `infra/cron/crontab`, commented out until the owner turns it on.
9. **Not built in this task:**
   - **The RSS passage hint.** No real item can be recorded until the 90th Legislature passes a
     bill (from January 12, 2027), and rule 14 needs a recorded fixture. The change lists already
     carry passages within the hour.
   - **Record votes from the journals.** The hosts publish no robots.txt and serve the journals
     through an undocumented API, and the FTP journals end in 2013. Committee tallies (counts
     only, the latest per chamber) are left out too: they carry no date and no names. Votes stay
     with Open States, which runs no Texas vote scraper today.

## Consequences

- A Texas bill change reaches `core.bill_events` within about an hour of the TLC's batch: the
  batch is hourly, and the poll every 10 minutes costs two MDTMs when nothing changed.
- Open States's Texas actions and versions become the fast adapter's rows on first contact,
  without alerts; its sponsor list is replaced by the adapter's (names in the TLC's short form,
  "Bell, Cecil"), and the committer links them by name where only one member matches.
- The text job still reads the PDF links, which sit under `capitol.texas.gov/tlodocs/`, as it
  already did for Open States's Texas versions. robots.txt disallows `/TLODOCS/` in capitals and
  the job's robots check is case-sensitive, so it fetches them; the same files are on the FTP
  site under `billtext/PDF/`. Whether to move the text job to the FTP copies is a question for
  the owner.
- Shape changes stop a run instead of writing bad rows: a list that is not `<bills>`, a line
  without an id, path or timestamp, or a path outside the session fails that list or that line.
