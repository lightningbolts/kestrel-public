# 0184 The Nevada fast adapter: a walk through NELIS bill overviews

- Task: K-135
- Date: 2026-11-26
- Builds on: decisions 0149 (section 1, the shared rules; the NV row), 0150 (the fast adapter framework), 0151 (NV confirmed at 1 hour), 0014 (source precedence), 0092 (official free sources)

## Context

NELIS (`www.leg.state.nv.us/App/NELIS/REL/<session>/`) is the Nevada Legislature's own bill system: official, free, and keyless. Its robots.txt disallows only `*/Reports/*`, `/*.axd`, `*/ExhibitDocument/*`, `/App/Opinions/*`, and two old fiscal note paths, and sets no `Crawl-delay`. The owner approved the decision 0149 build order on 2026-11-26 and chose to build every fast adapter in parallel, one session per task.

The task asked first whether the list pages carry last-action dates, which would give a change list. Checked on 2026-11-27 (UTC):

- The bill list fragment (`HomeBill/BillsTab`, also with `Filters.PageSize=1000`) shows only the bill name and summary. No list page has a date or a last action. The `Reports` tab is disallowed.
- The bill tree, `NavTree/GetBillHierarchy?id=1000` (Assembly) and `?id=2000` (Senate), returns every bill and its NELIS key as JSON (129 KB and 110 KB). It has no dates either.
- The Overview tab, `Bill/FillSelectedBillTab?selectedTab=Overview&billKey=<key>` (10 to 50 KB), holds the summary, the sponsors, the hearings, the final passage totals, the text links and the whole history. Two fetches of one bill were byte for byte the same: the page carries no session token or time.
- The Votes tab lists one link per kind of vote; each kind lists its roll calls; each roll call's members are one more request. In 25 sampled bills and the 14 recorded ones, every vote was "Final Passage".

So there is no change list, and the bill page shell's tab counts would cost a request each, the same as the Overview itself.

## Decision

1. **The adapter is `kestrel_ingest.adapters.nv_nelis`, source `nv-nelis`.** It is Nevada's primary source (`fast.registry`), and Open States stays the backstop (decision 0014).
2. **A walk through every bill.** Each run reads both bill trees, then the Overview tab of the next bills in the walk, in key order. A bill the cursor has not seen goes to the front.
   - The SHA-256 of a bill's Overview is the change signal. An unchanged bill costs one request and stores nothing.
   - A changed bill also costs its Text tab, its Votes tab, and each roll call under it. Every part is stored raw before parsing (rule 3), and the bill is committed as one snapshot.
   - The trees are stored raw only when their bytes change.
   - In session a run reads at most 300 bills. With cron every 5 minutes under `flock -n`, a pass through the 2025 session's 1,164 measures takes about four runs, about 25 minutes. Out of session the runner is due once a day (decision 0020) and reads a whole pass.
   - **Freshness target: 1 hour in session**, as decision 0151 confirmed. The pass, not the source, bounds it.
3. **History rows split into sentences.** A NELIS row is one day's actions as sentences ("From committee: Do pass. Placed on General File. Read third time. Passed. ... To Senate. In Senate."), and it grows during the day. Each sentence is one action, so a growing row only adds actions instead of replacing one. A parenthetical joins the sentence before it ("Title approved. (Yeas: 35, Nays: 7.)"), and "No." and "Amend." do not end a sentence.
4. **The house is tracked through the history.** NELIS names no actor. An action is the origin house's until "In Senate." or "In Assembly." moves the bill. The Governor's signature, veto and the chapter number are executive actions.
5. **Classification** maps NELIS's own wording to the OCD classes the stage machine reads: "Prefiled." is filing; "Read first time." is a first reading (and the introduction in the origin house); "Referred to Committee on ..." is a referral and names the committee (`committee_ref`, decision 0118); "From committee: Do pass" is a favorable report; "Passed" and "Resolution read and adopted" are passage; "... concurred in" is concurrence; "Action of passage reconsidered" is reconsideration; "Enrolled and delivered to Governor" is executive receipt. A Joint Standing Rule deadline or sine die ("no further action allowed", "No further action taken") is the bill's failure.
6. **Votes say Aye and Nay** (rule 9): Yea maps to aye. A roll call whose names do not add up to its counts keeps its counts and no casts, so it waits for review. NELIS lists a placeholder "No Vote Recorded" roll call with every member absent for a bill that never reached the floor (SB 2 of 2025): nobody voted, so it is not stored.
7. **What is not read.**
   - Bills under "Previous Session Bills" (tree node 3500): an earlier session's vetoed bills taken up again. Their identity is the earlier session's bill (rule 6), so they are left to Open States.
   - Special sessions: the runner reads the regular session `session_slug` names. Open States covers special sessions.
   - A hearing with no time ("See Agenda", called by the chair) is not stored, because a hearing needs a start time; the history still records what the committee did.
   - Committees are not created from NELIS: actions name them by `committee_ref`, which the committer matches against the committees Open States stores.
8. **Sessions.** NELIS names a session by slug (`83rd2025`); its `core.sessions` identifier is Open States's (`83`; a special session `2025Special36`). From November 15 of an even year the runner moves to the next session, whose prefiled bills are what moves then. A slug the cursor has not read is read as a backfill: no events, no deliveries (rule 5). The pass saves its place every 25 bills, so a stopped backfill resumes and stays a backfill until the pass ends.
9. **The tree and the Overview are checked for shape.** A tree that is not a list of `{Id, text}` rows with a known bill name, or an Overview with no summary or history, raises `ShapeChanged`: the run (or the bill) fails with a clear error instead of writing bad rows.

## Consequences

- An unchanged poll costs 2 tree requests plus 300 overviews, about 5 minutes of NELIS's time at 1 request per second, and stores nothing. A first backfill costs about 1,164 overviews plus about 4 to 8 more requests per bill, about 2 to 3 hours.
- The fixtures were recorded from the 2025 session's final pages, because Nevada was not in session. The live check (an action in `core.bill_events` within 1 hour) waits for the 2027 session, which starts on February 1, 2027.
- The cron line is committed but stays commented out until the owner turns it on (decision 0149, section 1).
- If NELIS starts listing other kinds of vote (amendments, veto overrides), they are read through the same Votes tab and named by their own title; only the motion kind is guessed from that title.
