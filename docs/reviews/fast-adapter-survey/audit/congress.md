# Congress fast-adapter survey: audit of the "can't go faster" claims

Audited 2026-11-26 (Thanksgiving evening, about 9 PM ET). Survey under audit:
`pr200:docs/reviews/fast-adapter-survey/congress.md` and the Congress section of
`pr200:docs/decisions/0149-fast-adapter-survey.md`.

All fetches used curl with User-Agent `Kestrel/0.1 (survey)`, at least 1.5 s apart per host. I fetched
each robots.txt once and a few pages per host. Raw responses were kept outside the repo.
Times are Eastern unless marked Z (UTC). "Seen" means I fetched it. "(unverified)" means I did not see it
myself (search snippet, inference, or memory).

Competitor bar, for reference: LegiScan about 3 h (15 min on its enterprise tier); State Affairs daily at
2 AM ET for status; Quorum and FiscalNote publish no figures.

---

## Claim 1: "There is no official, structured, live source for Senate floor actions" (BILLSTATUS 6 to 24 h)

**Verdict: confirmed in substance, but one supporting fact is wrong.** The LIS daily floor activity XML did
not stop at 2025-12-30. It moved. It is official and structured, but it posts the next morning, so it is not
live and is no faster than BILLSTATUS. Nothing official and structured is live. The best near-live signal is
still a press-gallery log, and the Periodical Press Gallery log is more regular than the Daily Press log the
survey chose.

### 1a. LIS floor activity XML: moved, not stopped (refutes the survey's fact)

- From 2026 on, the files sit at the folder root with no year folder:
  `https://www.senate.gov/legislative/LIS/floor_activity/<MM_DD_YYYY>_Senate_Floor.xml` (and `.htm`).
  The survey tried `.../floor_activity/2026/11_20_2026_Senate_Floor.xml`. Files through 2025 use
  `.../floor_activity/2025/...`.
- The index `https://www.senate.gov/legislative/LIS/floor_activity/all-floor-activity-files.htm` (seen,
  3.8 MB) lists **326 links to 2026 files**. The newest are 11/10, 11, 12, 16, 17, 18, 19 and 20.
  The survey's statement that "the index lists 2014 to Dec 30, 2025 only" is wrong.
- **Official:** yes. It is published by the Secretary of the Senate's LIS on senate.gov.
- **Structured:** yes. Root `daily_senate_floor_activity`, with `date_iso_8601`, sections (`legislative_business`,
  `executive_business`, `adjournment`), and per measure `docnum`, `document_prefix`, `document_num`,
  `sponsor_name`, `document_title`, repeated `document_status_text` entries, a `<vote_number>` for record
  votes, and `<last_updated>`. It covers bills, resolutions and PN nominations.
  Example (seen) from the 11/20 file: "H.R. 8469 — Motion to proceed to consideration of measure made in
  Senate"; "S.Res. 967 — Submitted in the Senate, considered, and agreed to ... by Unanimous Consent".
- **Speed (seen, from Last-Modified headers; this is the last edit, so the first post may be earlier
  (unverified)):**

  | Session day | Adjourned | File Last-Modified | Lag |
  | --- | --- | --- | --- |
  | Tue 11/17 | evening | Wed 11/18 9:40 AM | about 15 h |
  | Thu 11/19 | after the 9:30 PM vote | Fri 11/20 9:35 AM | about 12 h |
  | Fri 11/20 | 5:13 to 5:17 PM | Mon 11/23 9:35 AM (`<last_updated>2026-11-23T09:32-05:00`) | about 64 h (over a weekend) |
  | 11/18 | — | Fri 11/20 3:41 AM (a later re-edit, I think) | — |
  | 4/28 and 4/17 (search snippet) | — | `last_updated` 8:47 AM and 8:53 AM the next day | (unverified) |

  The pattern is that the file is finalized the next business morning, about 8:45 to 9:40 AM.
- **Compared with BILLSTATUS (seen):** BILLSTATUS was as fast or faster in both cases I could test.
  - H.Con.Res. 93 failed in the Senate on vote 269, which began at 2:01 PM on 11/19. It was first in a BILLSTATUS
    batch at 13:18Z on 11/20 (8:18 AM), which beat the LIS file (9:35 AM).
  - S.Res. 967 (11/20) was first in BILLSTATUS at 12:41Z on Sat 11/21 (7:41 AM). The LIS file shows 9:35 AM Monday.
- **robots.txt:** `https://www.senate.gov/robots.txt` returns a 302 to the file-not-found page, so there are
  no rules (seen).
- **Use:** an official, structured cross-check that gives Senate floor actions by bill number with
  record-vote links. It is not faster.

### 1b. senate.gov floor pages and the JSON they load

- `https://www.senate.gov/legislative/floor_activity_pail.htm` (seen) loads one script,
  `/resources/scripts/floor_status_new.js` (seen). That script makes one AJAX call, to
  `/legislative/schedule/floor_schedule.json`.
- `floor_schedule.json` (seen; Last-Modified 11/24 3:05 PM; `lastUpdated` 2026-11-24T15:02-05:00) holds
  only the next convening (11/27 at 12:00) and links: the floor page, the `stv112726` webcast stream, and
  the floor activity index. It holds **no action data**.
- The page's server-side includes are named `floor_schedule.xml`, `floor_activity_congressional_record.xml`
  and `floor_activity_floor_activity_file.xml`. Some were last generated in September 2026. They are static
  CMS blocks.
- `https://www.senate.gov/general/XML.htm` (seen) lists the official Senate XML feeds: hearings, floor
  schedule, floor activity (2015 sample), nominations (`/legislative/LIS/nominations/Nom*.xml`), and roll
  call lists. None of them is a live floor feed.
- **Verdict:** no hidden live JSON.

### 1c. Senate Executive Clerk and Journal Clerk

- **Executive Clerk:** the daily Executive Calendar is a PDF (the index links
  `/legislative/LIS/executive_calendar/2026/11_20_2026.pdf`, seen). The nomination XML files are listed on
  XML.htm (seen). They cover nominations, not bill actions, and I did not measure how fast they update.
  Not a bill floor source.
- **Journal Clerk:** I found no online feed. The Senate Journal is printed long after the session
  (unverified). Not a source.

### 1d. Senate Daily Digest and Congressional Record (govinfo CREC)

- `https://www.govinfo.gov/rss/crec.xml` (seen):

  | Issue | Posted |
  | --- | --- |
  | 11/19 | 13:05Z on 11/20 (8:05 AM) |
  | 11/20 | 11:19Z on 11/21 (6:19 AM) |
  | 11/24 | 10:10Z on 11/25 (5:10 AM) |
  | 11/18 | 15:03Z on 11/20 (two days late) |

- It is official, and the Daily Digest names measures. But it is next-morning free text in the same window
  as BILLSTATUS, so it is no faster. Congress.gov's own Daily Digest page comes from the same data, and
  congress.gov returned 403 to the survey's agent (unverified for this pass).

### 1e. Senate press galleries (Senate Sergeant at Arms offices; "for reference purposes only")

- **Periodical Press Gallery floor log** (new detail; the survey did not check its content). Page:
  `https://www.periodicalpress.senate.gov/on-the-floor/` (seen).
  - Each day is one post, with lines in a regular "Outcome, tally: description" form, for example
    "Adopted by unanimous consent: S.Res.967, ...", "Confirmed, 49-43: Confirmation of Executive Calendar #968, ...",
    and "The Senate adjourned at 5:13pm."
  - The API is WordPress: `https://www.periodicalpress.senate.gov/wp-json/wp/v2/posts?per_page=4&_fields=id,date_gmt,modified_gmt,link,title` (seen, keyless).
  - Timing on 11/20 (seen): the post was created at 12:33 PM and last modified at 5:21 PM, **8 min after the
    5:13 PM adjournment**. The 11/19 post was last modified at 11:16 PM, after the 9:30 PM vote.
    It is updated through the day (inferred from the created and modified times).
  - robots: `User-agent: *` / `Disallow:` (seen).
  - Contact (seen on the page): Periodicals@saa.senate.gov, 202-224-0265.
  - Its "Outcome, tally: measure" lines are easier to parse than Daily Press prose.
- **Daily Press Gallery** (the survey's candidate): `https://www.dailypress.senate.gov/wp-json/wp/v2/posts`
  (seen). The 11/20 post was last modified at 22:30Z (5:30 PM), and the 11/19 post at 04:44Z on 11/20 (11:44 PM).
  The posts are timestamped prose. The survey's numbers hold.
- **Status:** both galleries are official Senate offices, but they are not the official record, and their
  text is semi-structured at best. They are usable as a "something happened on S. NNN" hint about 5 min
  after the fact. That a post is edited minutes after each event is (unverified): WordPress revisions need
  a login, so I saw only the final modified time.

### 1f. Party cloakroom and caucus sites

- **Democrats:** `https://www.democrats.senate.gov/floor/feed` is an HTML page, not RSS (seen, 165 KB,
  ETag but no Last-Modified).
  - It has a "Wrap Up for <date>" post each evening with roll call votes and bills passed by number,
    and a "Schedule for <next day>" post. Both carry a date only, with no time.
  - The page `/floor/floor-updates` stops in 2019 (seen).
  - robots: `User-agent: *` / `Disallow: /*.js$` (seen).
  - Run by the caucus, so it is partisan and not the record. Same evening at best.
- **Republicans:** `https://www.republican.senate.gov/` is the Senate Republican Conference (seen; WordPress
  with `/feed/` and `wp-json`, but no floor or cloakroom link on the homepage). I found no official
  Republican cloakroom floor page. The Bluesky account @senatecloakroom exists, but it is social media and
  I could not confirm it is official (unverified).

### New best Senate floor-action freshness

| Kind of source | Best source | Freshness |
| --- | --- | --- |
| Official and structured | BILLSTATUS or the LIS floor XML | Next morning, about 6 to 18 h. Unchanged from the survey. |
| Unofficial-record hint | Periodical Press Gallery log, via wp-json with `modified_gmt`, polled every 5 min | About 5 to 10 min |

---

## Claim 2: Senate roll calls arrive 20 to 50 min after the vote closes

**Verdict: confirmed. I found no faster official listing.**

- Vote 269 (H.Con.Res. 93), seen: `vote_date` 11/19 2:01 PM, `modify_date` 2:56 PM, file Last-Modified
  3:15 PM. That is about 55 to 75 min after the vote began, or about 40 to 60 min after it closed if it was
  open about 15 min (inferred).
- Vote 270 (H.R. 2347 passage), seen: began 11/19 at 9:30 PM; `modify_date` 11/20 11:33 AM; file
  Last-Modified 12:00 PM. It posted the next day, as the survey said.
- Vote menu `vote_menu_119_2.xml`: Last-Modified 11/20 5:35 PM (seen), which matches the survey.
- The Congress.gov API has **no Senate vote endpoint**: `GET /v3/senate-vote/119/2` returned
  **404 "Unknown resource"** (seen).
- The LIS floor activity XML carries `<vote_number>`, but only the next morning, so it is slower.
- The only faster listings are the press-gallery logs. They carry the tally with no member positions,
  and they post within minutes (Daily Press, per the survey; the Periodical log includes tallies, seen).
  This could give a "vote result: 62-33" alert before the XML, followed by member positions about
  40 to 60 min later from LIS.

---

## Claim 3: Congress.gov API lag

I made 5 `DEMO_KEY` calls this pass. The key's hourly allowance was 10, and the survey had already used
some of it: `x-ratelimit-remaining` read 4 after my first call and 0 after my fifth.

**Verdict: the owner's impression is right. The API is ahead of BILLSTATUS by about 3 to 5 h. It is hours
behind the floor for both chambers, and for the House it is always behind the Clerk.**

### Item updateDate compared with the next BILLSTATUS batch (seen)

| Item | API `updateDate` | First later BILLSTATUS batch with that file | API ahead of BILLSTATUS |
| --- | --- | --- | --- |
| H.Con.Res. 93 | 2026-11-20T21:43:04Z | 2026-11-21T01:00Z | **3.3 h** |
| S.Res. 967 | 2026-11-24T15:36:30Z | 2026-11-24T20:39:06Z | **5.05 h** |

This matches the survey's "up to one batch gap". The batches I saw run every 4 h, with a 12 h gap
overnight from 11/24 to 11/25.

### API and BILLSTATUS compared with the floor

I bracketed each case between the last batch without the file and the first batch with it (seen). This
assumes each batch lists every file that changed since the batch before (inference).

| Action | Floor time | Reached Congress.gov between | Behind the floor |
| --- | --- | --- | --- |
| Senate: H.Con.Res. 93 failed (vote 269) | 11/19 2:01 PM | 11/20 08:20Z and 13:18Z (3:20 to 8:18 AM) | **13 to 18 h** |
| Senate: H.R. 2347 passed (vote 270) | 11/19 9:30 PM | 11/20 08:20Z and 13:18Z | **6 to 11 h** |
| Senate: S.Res. 967 agreed (11/20; time not known) | 11/20, 10 AM to 5:13 PM | 11/21 08:34Z and 12:41Z (3:34 to 7:41 AM) | **about 10 to 21 h** |
| House: H.R. 4464 passed (roll 327; times from the survey's batch data) | 11/19 9:43 AM | between the 16:54Z batch (without it) and the 20:32Z batch (with it), 11:54 AM to 3:32 PM | **2.2 to 5.8 h** |

For comparison, the House Clerk floor XML had H.R. 4464 within about a minute.

So Senate actions reach Congress.gov overnight. That matches LoC's "8:00 a.m." and "morning after"
statement, and Senate actions in the API have no `actionTime` at all: `/bill/119/hconres/93/actions` and
`/bill/119/hr/2347/actions` show `actionTime: None` for every Senate row (seen). House floor rows carry
`actionTime` and `sourceSystem` "House floor actions" (survey, seen), which shows they are copied from
the Clerk.

### `/house-vote` and `/senate-vote`

- `/senate-vote`: does not exist (404, seen).
- `/house-vote`: the survey saw that each record carries `sourceDataURL` pointing back to
  `clerk.house.gov/evs/...`. The data is derived from the Clerk, so it cannot be ahead of the Clerk XML
  (inference). I did not measure its `updateDate` because the DEMO_KEY ran out (unverified).

### Net for the API

With a key, the API would cut BILLSTATUS's share by about 3 to 5 h. Senate actions would land at about
3 to 8 AM the morning after instead of about 8 AM to noon. It would not beat the Clerk for the House or
the press galleries for the Senate.

---

## Claim 4: is the House Clerk floor XML at 2 to 5 min the floor?

**Verdict: the Clerk is the source. Nothing official is closer. The 2 to 5 min figure is too
conservative: about 1 min is achievable.**

- `https://clerk.house.gov/floor/20261120.xml` (seen) answers with `etag`, `last-modified`, and
  `cache-control: no-cache, no-store`. A repeat request with `If-None-Match` and `If-Modified-Since`
  returned **304 with 0 bytes** (seen). A 30 to 60 s conditional poll therefore costs almost nothing,
  even at 1 request per second. With the survey's median edit lag of 0.2 min, freshness is
  **about 1 min**.
- Closer alternatives:
  - The House Press Gallery "On the Floor" page and the Radio-TV Gallery "Today in the House" page both
    point back to the Clerk's floor proceedings (search results).
  - The House Daily Press Gallery's "House floor and vote updates" email list (5 to 15 emails per session
    day) is limited to hard-pass journalists, and it is email (unverified, search snippet).
  - `clerk.house.gov/Home/Feed` RSS carries the same actions (survey). No better source exists.
- House roll call member positions: drive the `evs/<year>/rollNNN.xml` fetch from the "(Roll no. N)" text
  in the floor XML, as the survey proposes. The roll file has no timestamp, so its lag is still
  (unverified).

---

## Revised best freshness, Congress

| Item | Survey | This audit |
| --- | --- | --- |
| House floor actions | 2 to 5 min | **about 1 min** (30 to 60 s conditional GET, 304 seen) |
| House roll calls | 5 to 10 min | unchanged (unverified) |
| Senate floor actions, official and structured | 6 to 24 h (BILLSTATUS) | unchanged; LIS XML moved but is next morning (8:45 to 9:40 AM) |
| Senate floor actions, hint | Daily Press, 5 min | **Periodical Press log, about 5 to 10 min**, more parseable; Daily Press as a backup |
| Senate roll calls, member positions | 20 to 50 min | confirmed; 40 to 60 min after close seen on vote 269 |
| Senate roll call result, tally only | — | minutes, from the press-gallery logs (hint) |
| Congress.gov API | hours | ahead of BILLSTATUS by 3.3 h and 5.05 h (two cases); Senate actions overnight; House 2 to 6 h behind the Clerk |

Against competitors: the House at about 1 min beats LegiScan's 15 min enterprise tier. For Senate floor
actions, no free official structured source beats a next-morning lag. Matching a "<5 min" claim for the
Senate requires press-gallery hints confirmed later by BILLSTATUS. The competitors' own 15 min or daily
figures suggest they are bound the same way (unverified).

## Contacts in case we ask the Senate about a feed

- Senate webmaster, Office of the Secretary of the Senate: **webmaster@sec.senate.gov** (seen on
  `https://www.senate.gov/general/content_responsibility.htm`). The LIS is under the Secretary.
  I found no separate public LIS address.
- Senate Periodical Press Gallery: **Periodicals@saa.senate.gov**, 202-224-0265 (seen on the gallery page).
- Senate Daily Press Gallery: **Senate_Press_Gallery@SAA.Senate.gov** (from the survey; I did not re-check
  it this pass).

## Requests made this pass

- senate.gov: about 12 (robots, floor page, script, schedule JSON, floor index, XML page, content page,
  4 floor files, vote menu, 2 votes).
- govinfo: 2 (CREC and BILLSTATUS RSS).
- api.congress.gov: 5 (DEMO_KEY).
- clerk.house.gov: 2.
- periodicalpress: 3.
- dailypress: 1.
- democrats.senate.gov: 3.
- republican.senate.gov: 1.
- web.archive.org: 1 (CDX lookup, empty).
