# 0168 Florida fast adapter

- Date: 2026-11-26
- Task: K-128 (decisions 0149, 0150, 0151; bill identity per decision 0144)

## Context

On 2026-11-26 the owner approved the decision 0149 build order and chose to build every fast adapter in parallel, each in its own session, instead of one at a time down the order. K-128 is one of those builds.

Decision 0149 rated Florida at about 1 hour: flsenate.gov bill pages at its 10-second `Crawl-delay`, with the Online Sunshine citator PDFs as the change list. Decision 0151 lowered the target to 30 minutes for calendared bills and asked the task to check first whether flhouse.gov `billsdetail.aspx` carries both chambers' history.

What the check found on 2026-11-26 and 27, at 1 request per second with the rule 13 User-Agent:

- **flhouse.gov `robots.txt`** sets no `Crawl-delay`. It disallows `/Sections/Bills/bills.aspx` (the bill list), `/api`, `/LD`, and `/Sections/Documents/loaddoc.aspx` (where the House calendars are). `billsdetail.aspx` and `floorvote.aspx` are allowed.
- **A House bill page carries both chambers.** It has every history line of both chambers, with times. Each line is marked "H " or "S ", and the Governor's lines have no mark. The page also has every floor roll call of both chambers (`floorvote.aspx`, with each member's vote and the totals), the versions, and the sponsors. It names the session ("HB 1D (2026D)", "SB 8-D (2026D)"). A page in the current session shows only "SB 22", and its `<title>` gives the year.
- **flsenate.gov** sets `Crawl-delay: 10`. During recording it answered 429 with `Retry-After: 300` after a few pages.
- **The citators** (`leg.state.fl.us/data/session/<session>/citator/Daily/senhist.pdf` and `hsehist.pdf`) send an ETag and Last-Modified and answer a conditional GET. Each one is a complete history of one chamber's bills. The 2027 House citator says "No Data Available" until House bills are filed.
- **BillIds** rise across the whole site. 2026D holds 84422 to 84427. The 2027 Regular Session starts at 84455 (SB 12). 84472 to 84474 are organization-session resolutions. An id that names no bill answers 302 to the site map.

## Decision

1. **The adapter is `fl_flhouse`** (source `fl-flhouse`), not `fl_flsenate`. It follows the `<state>_<host>` rule of decision 0150. All bill data is read from flhouse.gov pages, and the citators from leg.state.fl.us. No flsenate.gov request runs at run time. Both are official, free, and keyless (rule 1).
2. **New bills come from a walk over BillIds.** The House allows no bill list. Each run reads the ids past the highest one seen and stops after 5 ids in a row name no bill. The first run starts at `START_ID = 84455`, the first 2027 bill. Earlier sessions are Open States' (decision 0144). The first run is a backfill: no events and no deliveries (rule 5). It saves its progress every 25 ids and ends by reading the citators, so the first live run alerts only on real changes.
3. **The calendared bills are found in the bills' own history.** The House calendars sit under the disallowed `loaddoc.aspx`. Instead, the adapter reads the calendar and agenda lines in each bill's history ("Bill added to Special Order Calendar (4/29/2026)", "On Committee agenda-- Rules, 04/28/26, ..."). A bill whose history names today or yesterday is read at every run. So is a bill whose last action put it on a calendar or an agenda in the last 14 days. This meets the 30-minute target.
4. **The citators are the change list for every other bill.** Each run makes a conditional GET of both citators of each open session. When a citator has changed, the adapter digests each bill's block of text, leaving out the page frame. A bill whose digest moved has its page read again. This meets the 1-hour target, because the citators are rebuilt a few times a day.
5. **Votes are the House page's floor roll calls**, from `floorvote.aspx`. The vote-sum check runs at three levels: the page's totals, the roll call's totals, and the count of named votes. They must all agree. On a mismatch the casts are dropped and `count_failed` is set (section 15). Voted Yes maps to aye, Voted No to nay, Abstained to present, and Did Not Vote to not voting. An unknown label is a page change and stops that bill. The Senate's rows carry no motion, so the motion comes from the Senate history line with the same tally within 10 minutes.
6. **The wording matches Open States.** The adapter drops the chamber mark and the journal reference ("-SJ 742"). It appends the version label to "1st Reading" ("1st Reading (Committee Substitute 1)"), as flsenate.gov prints it. With this, every action Open States reads for HB 967 (2026) hashes the same (`test_action_wording_matches_open_states`), so the two sources share rows (rule 8). Before the version label was added, 33 of 35 lines matched. "Message sent to senate" appears only on the House page.
7. **Versions link the official text on flsenate.gov** (`/Session/Bill/<year>/<number>/BillText/<code>/PDF`). This builds a link only; no request is made. The House page links only the DOCX through the disallowed `loaddoc.aspx`.
8. **Bill identity** follows decision 0144. The key is session, type, and base number ("2026D/HB 1"). The special-session letter stays out of the number. CS/ prefixes are version labels. Organization sessions ("2026O") are skipped. They hold only the chambers' organizing resolutions, which no tracked list watches.
9. **Sponsors** are split on "and" only when every piece looks like a member's name. Committee names hold "and" too ("Appropriations Committee on Criminal and Civil Justice"), so a list that names a committee stays one name, as the page prints it.
10. **Sessions.** The adapter writes Florida's regular-session dates (2027: March 2 to April 30, per Art. III, s. 3(b)) only when the row is missing, so `fast.in_session` knows the Legislature sits. In session it runs at every cron start (every 10 minutes). Out of session it runs once a day.
11. **Freshness target:** 30 minutes. `ingest.freshness_targets` carries one row per adapter, so it holds the stricter target for calendared bills. Spec section 5 states both targets.

## Consequences

- Florida bills, actions, versions, sponsors, and floor votes come from one allowed host at 1 request per second. The adapter never waits on flsenate.gov's 10-second `Crawl-delay` or its 429s.
- **Still to see in a live session:** the 30-minute and 1-hour targets, and how often the citators are rebuilt. The 2027 session convenes on 2027-03-02.
- **Remaining risks:**
  - A line Open States words differently from the House page is added by Open States as a secondary source with `action.added`, and so can alert twice. The wording test covers one recorded bill.
  - The flsenate.gov text URLs for special-session versions (`/2026/1D/...`) are not verified.
  - Committee votes (`billvote.aspx`) and hearings are not stored yet.
  - An id that names no bill costs two requests (the redirect).
  - A gap of more than 5 unused ids would stop the walk short until a later bill fills the frontier. Filed bills left no such gap in the recorded range.
  - Out of session the adapter runs once a day, so interim committee weeks reach the 1-day target, not the 1-hour one.
- The cron line is in `infra/cron/crontab`, commented out until the owner turns it on.
