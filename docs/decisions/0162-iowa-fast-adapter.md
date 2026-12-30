# 0162: The Iowa fast adapter

- Task: K-131
- Date: 2026-11-26
- Builds on: decisions 0149 (section 1, the IA row), 0151 (the K-131 row), 0150 (the fast
  adapter framework), 0144 (Iowa identifiers in the Open States path), 0095 (a legislature's
  roll call feed outranks the bill source for votes), 0014 (source precedence), 0057 (versions)

## Context

The owner approved the decision 0149 build order on 2026-11-26 and chose to build every adapter
at once, one session per task. This is the Iowa one.

Decision 0151 found that the Session Daily page loads its table from one fragment of about 30 KB.
The re-check for this task, on 2026-11-26 (Thanksgiving, out of session), confirmed:

- `robots.txt` on `www.legis.iowa.gov` disallows only `/chambers/`, with no `Crawl-delay`. Every
  path the adapter reads is allowed. Nothing needs a key, and the source is the legislature's
  own, so decision 0092 covers it.
- The fragment (`sessiondaily?action=getSessionDailyBills&v.template=legislation/sessionDailyTable
  &layout=false&date=MM/DD/YYYY&ga=91&dailyAction=1,...,9`) lists the bills with an action "filed
  on this date" in nine sections. Its page offers only dates with a publication; any other date
  returns the nine sections empty (5 KB). It sends `Cache-Control: no-store` and no validators.
- The bill history page holds the dated actions with their journal page references; the BillBook
  page (about 445 KB, mostly the bill picker) lists the versions.
- Journals (`docs/publications/{HJNL,SJNL}/<YYYYMMDD>_{HJNL,SJNL}.pdf`) carry every roll call with
  the members by name. A missing journal is a 404. They send `Last-Modified` but answer a
  conditional GET with a full 200, and they are rewritten after the day: the October 2, 2026
  journals were last modified on October 5 and October 16.

The fixtures are the 2026 special session day, October 2, 2026: HF 2801 passed both chambers and
was signed the same day.

How fast Session Daily fills during a session day could not be measured: no session runs until
January 11, 2027 (the 92nd General Assembly).

## Decision

1. **Package `kestrel_ingest.adapters.ia_legis`, source `ia-legis`, cursor `ingest.cursors`
   ('ia-legis', Iowa).** It is Iowa's primary source in `fast.registry`, with a 5-minute
   in-session target in `ingest.freshness_targets` and spec section 5. Cron would start it every
   5 minutes; the line is committed commented out until the owner says to run it.
2. **The change list is Session Daily for today** (Central, rule 7), plus one more read of the
   last day read on the first start of a new day, so a line filed late is not lost. Each line
   (day, section, bill, and the action as printed) has a digest in the cursor; a bill with a new
   line is fetched: its history and its BillBook page, 2 requests. A quiet poll costs 1 request.
3. **No crawl on the first run.** With no cursor the run is a backfill of today's lines only:
   silent (rule 5), a few requests. Bills Session Daily never names stay with Open States, which
   keeps writing them as before: `commit` treats Open States as secondary only for a bill the
   primary holds. A bill becomes the adapter's when Session Daily first names it.
4. **Taking over a bill Open States wrote first alerts only on what is new.**
   - Identity follows decision 0144: the session is the General Assembly as Open States names it
     (`2025-2026` for the 91st), the letters are the bill type (HF, SF, HJR, SJR, HCR, SCR, HR, SR,
     and the study bills HSB and SSB), and the number is the base number.
   - Action text and chamber follow the form the Open States Iowa scraper stores (the cell's text
     with its whitespace collapsed and a trailing "S.J. 410." dropped; the Senate when the text
     names the Senate Journal, the House for the House Journal, else the joint chamber), and the
     action classes follow its rules. Rule 8's hash is then the same, and the committer reuses
     Open States' rows without an event.
   - Version URLs are the paths Open States stores (`LG<letter>/<GA>/attachments/<bill>.html`
     and `LG<letter>/<GA>/<bill>.pdf`). "Enrolled" and "Enrolled with Governor's Action" are one
     document there, so one version is kept per URL.
   - **One change to the shared committer** (`pipeline/commit.py`): a primary source takes over
     another source's live version row at the same URL, as it already takes over actions,
     instead of inserting a second row and announcing it again. Before this, any fast adapter
     that writes versions would re-announce every version of a bill Open States wrote first.
5. **Roll calls come from the journals**, at most every 30 minutes, for the last three days, both
   chambers (6 requests, mostly 404s until a journal posts). A journal whose SHA-256 is unchanged
   is neither stored nor parsed again (rule 4). Its raw objects carry the source
   `ia-legis-journal`, and `precedence.ROLL_CALL_SOURCE` names it for Iowa, so
   `commit_bill_votes` takes over Open States' copy of the same tally without a second alert
   (decision 0095). The roll calls are kept out of the bill snapshot, so a bill fetch never
   removes them.
   - Names are read in PDF layout mode and split on runs of two or more spaces, which keeps
     two-word names ("Trone Garriott", "Kniff McCulla") whole; an indented single name ends the
     name above it ("Speaker" / "Grassley"). Page headers are dropped.
   - The vote-sum check: a roll call whose names do not add up to a printed count keeps its
     counts, gets no casts, is reported in the run's errors, and its alerts wait.
   - A roll call on a bill core does not hold yet leaves its journal unmarked, so the next pass
     reads it again.
   - "Absent or not voting" (House) is stored as not voting; "Absent" (Senate) as absent.
   - Passage and concurrence take a constitutional majority (a majority of members elected),
     an override two-thirds of them, an amendment a majority of those voting.
6. **Freshness:** actions 5 minutes in session; roll calls 1 day (bound by when the journal posts).

## Consequences

- Session Daily covers only its nine kinds of action. Introductions, referrals, subcommittee
  assignments, amendments filed and hearings still arrive through Open States, about every
  6 hours. Open States still adds them to a bill the adapter holds (a secondary adds actions the
  primary lacks); the adapter's next fetch of that bill reuses those rows by hash.
- Once the adapter holds a bill, Open States adds no versions or sponsors to it, so the adapter's
  next fetch is what brings a new version. Amendment documents, which Open States files as
  versions, are not read by the adapter; Open States' copies on a taken-over bill are retired by
  its next write, as for any secondary source today.
- `fast.in_session` needs a dated Iowa session. The adapter adds no session dates of its own;
  until Open States gives the 92nd General Assembly dates, the runner treats Iowa as out of
  session and runs once a day.
- If Open States files Iowa's special sessions as their own sessions, its special-session bills
  would key apart from the adapter's (which numbers by General Assembly, as Iowa does). This task
  could not check how Open States files the October 2026 special session;
  `python -m kestrel_ingest.openstates.report` would show it, and a numbering rule like
  Washington's (`openstates.numbering`) would fix it.
- **What still needs a live run** (none can be proved before the 92nd General Assembly convenes on
  January 11, 2027, and the worker server is offline):
  - how soon after an action Session Daily lists it, which decides whether 5 minutes is the
    real lag;
  - how soon a journal posts after its day;
  - the first live run against production data, to confirm that taking over Open States'
    stored Iowa bills writes no duplicate actions or versions;
  - turning on the cron line, which waits for the owner.
