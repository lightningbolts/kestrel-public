# Verification of blocked and no-gain states in decision 0149 (PR 200)

Checked on 2026-11-26 (evening PT) with curl, User-Agent `Kestrel/0.1 (survey)`, plus web search. I fetched each robots.txt once, fetched only a few pages per host, and waited at least 1 s between requests to a host (10 s for ilga.gov, 30 s for legislature.vermont.gov, and well over 120 s for www.azleg.gov). Nothing on a disallowed path was fetched, and I did not use a browser User-Agent. Raw robots files: `robots/`. Fetched pages: `pages/` (both next to this file).

"(unverified)" means I did not see it myself in a fetch. Web-search snippets count as unverified.

Freshness assumes the session is running, 1 request per second (or the host's Crawl-delay), and the lag at the source being unknown unless stated.

---

## AZ Arizona: blocked confirmed. No allowed source for bill actions.

robots.txt, fetched today:

`apps.azleg.gov/robots.txt` (29 bytes):
```
User-agent: *
Disallow: /
```
`www.azleg.gov/robots.txt` and `azleg.gov/robots.txt` (the same 793 bytes), `User-agent: *` group:
```
User-agent: *
Crawl-delay: 120
Disallow: /FormatDocument.asp
Disallow: /FormatForPrint.asp
Disallow: /ExecutiveNominationsByNominee.asp
Disallow: /DocumentsForBill.asp
Disallow: /aspWebCalendar/
Disallow: /aspwebcalendar/
Disallow: /aspwebcalendar/calendar.asp
Disallow: /xml/
Disallow: /aspnet_client/
Disallow: /search/oop/qfullhit.asp
Disallow: /search/
Disallow: /Wordpress/
Disallow: /WordPress/
Disallow: /wordpress/
sitemap: http://www.azleg.gov/robotsitemap.xml
Disallow: /azlegwp/
```

Other hosts and paths tried:
- `api.azleg.gov` and `alis.azleg.gov` do not resolve in DNS.
- `azleg.granicus.com` resolves only through Granicus's wildcard DNS (a made-up name resolves too), so it is not evidence of an AZ Granicus site.
- **Official email alerts (seen):** the FAQ at `www.azleg.gov/faq/set-program-alert-bill-posted-floor-calendar-committee-agenda/` says to "Create an account for Bill Status Inquiry", then use the "Alerts" tab on the Personal Progress list. The alerts go by email. They cover a bill being posted to a floor calendar or committee agenda. Whether they also cover status changes or votes is unverified. An inbound-email adapter could read them. Receiving mail we subscribed to is not crawling, but the account lives on `apps.azleg.gov`, so the owner would have to create it by hand. It would also only cover a tracked list (the list size limit is unverified).
- `www.azleg.gov` at 120 s per request allows 30 requests an hour. Its `/xml/` feeds are disallowed. Bill status is only on `apps.`.

**Best allowed source:** none for actions or votes. The email alerts give calendar and agenda postings for tracked bills, minutes after they post (unverified).
**Freshness:** none for actions without permission. Stay on Open States.
**Verdict:** confirmed.

## TN Tennessee: blocked confirmed for the website, but an official keyed Web API exists

robots.txt, fetched today. `wapp.capitol.tn.gov`, `www.capitol.tn.gov` and `capitol.tn.gov` all serve the same 376 bytes:
```
SiteMap: https://capitol.tn.gov/sitemap.xml
User-agent: SiteimproveBot
Allow: /
User-agent: Googlebot
Allow: /
User-agent: Googlebot-Image/1.0
Allow: /
User-agent: Bingbot
Allow: /
User-agent: Slurp
Allow: /
User-agent: DuckDuckBot
Allow: /
User-agent: ia_archiver
Allow: /
User-agent: archive.org_bot
Allow: /
User-agent: *
Disallow: /
```

**New finding (seen): `https://api.capitol.tn.gov/` is the Tennessee General Assembly Web API.**
- The host resolves to 170.142.7.22. It is not a wildcard: a made-up `*.capitol.tn.gov` name does not resolve.
- `robots.txt` returns 404, so there are no rules.
- The home page says: "Welcome to the Tennessee General Assembly Web API! ... We are not currently accepting new users for our API."
- `/Help` documents a REST API, JSON or XML, with "Basic Authorization ... their issued token". That makes it a legislature-issued key under decision 0045.
- Endpoints (seen on `/Help`):
  - `GET Bills/{ga}`, and `GET Bills/{ga}/{type}/{date}` ("filed since date specified")
  - `GET Bills/{ga}/{docno}`, `/actions` and `/votes` ("all votes taken on a particular bill")
  - `GET Amendments/{ga}/{type}/{date}` and `Amendments/{ga}/{docno}/actions`
  - `GET Meetings/{ga}/{date}` ("Meetings and Calendars for a given date")
  - Committees, Legislators (with sponsored bills), Subjects, GA, and Address
- No "actions since date" change list is documented. The date filters cover filing only.

Other paths:
- The website's "My Bills" RSS tracker is on the blocked host (unverified).
- `apps.tn.gov/tntrack` is an executive-branch tracker that needs an access request (unverified, from search). It is not a legislature source.

**Best source:** `api.capitol.tn.gov` with a token issued by the legislature. Robots does not block it. Without a token it returns 401 (per the docs; I did not call a data endpoint).
**Freshness with a token (unverified):**
- Per-bill polling, driven by the day's `Meetings/{ga}/{date}` calendars, the way the Nebraska agenda approach works: about 15 minutes for bills on the day's calendars.
- A full rotation of every bill's `/actions` at 1 request per second takes roughly 1 to 1.5 hours, assuming 4,000 to 5,000 measures including companions (unverified count).

**Verdict:** confirmed for the website. Refuted that "permission" is the only path: the ask is now specific. Ask the Office of Legislative Information Systems for an API token, or for an exception to "not accepting new users".

## OK Oklahoma: blocked confirmed for oklegislature.gov, but House floor votes are on an allowed official host

robots.txt, fetched today. `www.oklegislature.gov`, `oklegislature.gov` and `www3.oklegislature.gov` serve the same file. The `*` group:
```
User-agent: *
Disallow: /cgi-bin/
Disallow: /WebApplication2/
Disallow: /WebApplication21/
Disallow: /
Disallow: /cf_pdf/
Disallow: /cf_pdf/*
Disallow: /*.pdf$
Disallow: /CF/
Disallow: /CF/*
Disallow: /search/
Disallow: /user/
Disallow: /admin/
Disallow: /login/
Allow: /sites/default/files/*.css
Allow: /sites/default/files/*.js
Allow: /sites/default/files/*.png
Allow: /sites/default/files/*.jpg
Allow: /sites/default/files/*.gif
```
Then Googlebot, Bingbot, DuckDuckBot, facebookexternalhit/1.1 and Facebot each get `Allow: /`, minus PDFs.

- `webserver1.lsb.state.ok.us`: its TLS certificate does not match the host name, so I did not fetch it.
- `www.okhouse.gov/robots.txt`: 404, so no rules. The site is Next.js and carries news only, no bill data.
- `former.okhouse.gov/robots.txt`: 404, so no rules.
- `www.oksenate.gov/robots.txt`: standard Drupal rules. It disallows only `/core/`, `/profiles/`, `/admin/`, `/search/`, `/user/...` and similar paths, so content is allowed.

**New finding (seen): House floor votes on `former.okhouse.gov` (allowed).** The okhouse.gov home page still links to it.
- `https://former.okhouse.gov/Legislation/ShowVotes.aspx` lists "House Floor Votes for 2026 - 60th Legislature". Each row gives the date, measure, title, author, the action with its result, and Yea/Nay counts, for example `05/14/2026 SB1589 ... VETO OVERRIDE WITHOUT EMER. PASSED 68/19`.
- Details open `ViewVotes.aspx?include=OKH01971.TXT`. My one fetch of it returned "Unable to open file: ~/61LEG/OKH01971.TXT. Actual Link to Vote: http://former.okhouse.gov/61LEG/OKH01971.TXT". The named roll-call text files therefore sit under `former.okhouse.gov/<NN>LEG/` (path unverified; I did not fetch it).
- The same host has `Committees/ShowVotes.aspx` (committee votes), `FloorAgenda/Default.aspx`, and `Publications/HouseJournals.aspx` (none fetched).
- Senate: `oksenate.gov/senate-votes/...` pages list floor roll calls by year (seen only in search results; the 2026 page is unverified).
- Email alerts: LENS (Legislative Electronic Notification System) at `oklegislature.gov/EBillTrack/...` sends "Email Updates" for tracked measures (from search; the host is blocked, so I could not read it). An inbound-email adapter could use it after the owner creates an account. Whether it sends per event is unverified.
- The House also has a GovDelivery signup (`public.govdelivery.com/accounts/OKHOUSE/subscriber/new`, linked from okhouse.gov) for House news, not bill actions (unverified).

**Best allowed source:**
- House floor votes from `former.okhouse.gov/Legislation/ShowVotes.aspx`: 1 request per poll, then 1 per new roll call. That is about 5 minutes after the vote posts (lag at the source unverified). The action text gives House floor passage and failure as well.
- Senate floor votes from `oksenate.gov` (unverified).
- Other bill actions (introduction, committee, governor) still have no allowed source.

**Verdict:** partly refuted. A House floor vote and action adapter is buildable now at about 5 minutes. Full bill status still needs permission from the Legislative Service Bureau.

## DC District of Columbia: blocked confirmed

robots.txt, fetched today:

`lims.dccouncil.gov/robots.txt`:
```
# Group 1
User-agent: *
Disallow: /
Sitemap: https://lims.dccouncil.gov/sitemap.xml
```
`dccouncil.gov/robots.txt`:
```
User-agent: *
Disallow:
Sitemap: https://dccouncil.gov/sitemap_index.xml
```

Other hosts:
- `limsapi.`, `lims-api.` and `api.dccouncil.gov` do not resolve.
- `dccouncil.granicus.com` resolves only through Granicus's wildcard DNS.
- `dcregs.dc.gov` (the DC Register) has a content-signals robots.txt. It is the executive Office of Documents, and it publishes acts after enactment, so it is not fast.
- `dccouncil.gov/ecirculation/` (allowed, seen) lists PDF reports, for example "EMERGENCY BILL STATUS REPORT ... LEG MEETING", one per legislative meeting. That is a meeting-cadence status report, not live data.
- A third-party vendor page says LIMS supports bulk JSON download (unverified). It is on the blocked host either way.

**Best allowed source:** dccouncil.gov hearing notices and the legislative meeting report PDFs, once per meeting. Bill actions and votes are only on LIMS.
**Freshness:** none for bill actions without permission.
**Verdict:** confirmed.

## RI Rhode Island: blocked confirmed for status, but there are official hourly email alerts and allowed text and vote hosts

robots.txt, fetched today:
- `status.rilegislature.gov`: `User-agent: *` / `Disallow: /`
- `www.rilegislature.gov` and `rilegislature.gov` ("Updated: August 2026"):
  ```
  User-agent: *
  Disallow: /Special/comdoc/*.pdf
  Disallow: /Special/comdoc/*/*.pdf
  Disallow: /senators/SenateComDocs/*.pdf
  Disallow: /senators/SenateComDocs/*/*.pdf
  ```
- `votes.rilegislature.gov`, `webserver.rilegislature.gov` and `billtracker.rilegislature.gov`: 404, so no rules.

New findings:
- **Official Bill Tracker with email alerts (seen):** `billtracker.rilegislature.gov` redirects to `pages/Login.aspx`, and robots allows it. A 2018 ASRI post says it emails updates on followed bills "hourly, daily or weekly" (unverified). An inbound-email adapter on an owner-created account could catch actions within about 1 hour for every bill the account follows. How many bills one account may follow is unverified.
- **Bill text indexes (seen):** `webserver.rilegislature.gov/BillText26/` links to `/BillText26/HouseText26/HouseText26.html` and `/Billtext26/SenateText26/SenateText26.html`. These are allowed, so new text versions can be found by diffing two pages.
- Votes: `votes.rilegislature.gov/Votes/House` and `/Votes/Senate` are allowed (as the survey said).
- `www.rilegislature.gov` is SharePoint and holds the journals (`/journals/...`). The `/_vti_bin/` list APIs are not disallowed, but they cover site lists, not bill status (the survey's note, which I did not re-check).

**Best allowed source:**
- Floor votes from `votes.` at about 15 minutes. My estimate is better than the survey's 1 hour: 2 list pages per poll and 1 per new day. Posting lag unverified.
- Bill actions from Bill Tracker emails at about 1 hour (unverified).
- New text versions from the text indexes at about 15 minutes.

**Verdict:** confirmed for `status.`. Partly refuted on actions: the hourly email alerts are an allowed official channel, if the owner accepts an inbound-email adapter.

## VT Vermont: confirmed, small gain possible

robots.txt (`legislature.vermont.gov`, fetched today):
```
User-agent: *
Crawl-delay: 30
Disallow: /bill/loadBillDetailedStatus/
Disallow: /bill/loadBillRollCalls/
Disallow: /bill/loadBillRollCallDetails/
Disallow: /bill/loadBillsIntroduced/
Sitemap: https://legislature.vermont.gov/sitemap.xml
```

What one bill page (`/bill/status/2026/H.1`, seen) loads:
- disallowed: `bill/loadBillDetailedStatus/2026/27`
- **not disallowed:** `committee/loadHistoryByBill/2026/...`, `committee/loadFullReport/...` and `committee/loadListOfWitnesses/...`. The first gives a bill's committee history, including committee actions and possibly committee votes (contents unverified; not fetched).

Allowed list pages linked from the bill page: `/bill/passed/`, `/bill/released/`, `/bill/bills-in-out-committee/`, `/bill/acts/`, `/bill/all-house/` and `/bill/all-senate/`. Whether they render server-side or fill from a disallowed loader is unverified.

- No `api.` host (it does not resolve).
- No official email alerts found. Only third-party ones (FastDemocracy).

**Best allowed source:**
- Journals (daily), plus the "Last Recorded Action" line on bill pages and the allowed list pages.
- At 30 s per request there are 120 requests an hour. Polling 3 or 4 list pages every 5 minutes would catch passage and committee release within about 10 minutes, if those lists are server-rendered (unverified).
- Full per-bill action history stays disallowed.

**Verdict:** confirmed (no full action feed). A milestone-only gain (passed, released, reported) is possible at about 10 to 30 minutes, if the list pages are server-rendered.

## IL Illinois: refuted, probably. ilga.gov has intraday last-action reports.

robots.txt (`www.ilga.gov`, `ilga.gov` and `ftp.ilga.gov` are the same, apart from the trailing comments on www). The `*` rules:
```
User-agent: *
Disallow: /account
Disallow: /admin
Disallow: /search
Disallow: /api
User-agent: *
Crawl-delay: 10
# Automated / bulk data retrieval:
# https://ftp.ilga.gov/
# Automated systems should prefer the file repository above
# instead of repeatedly crawling the interactive website.
```

New findings on `www.ilga.gov/Reports` (allowed, seen):
- A section headed **"Standing Reports Updated Periodically Throughout The Day"**, with static PDFs:
  - `/documents/reports/static/Bill Synopsis-All Introduced Bills-with Last Action-<Monday..Friday>.pdf`
  - `...-Weekly.pdf`
  - `...-Cumulative.pdf`
  - the same set for "All Bills Passed Both Houses"
- A HEAD request on the Wednesday file returned `Last-Modified: Thu, 26 Nov 2026 04:58:03 GMT` (10:58 PM Central on Wednesday) and 92,735 bytes. So it is rebuilt on the day itself, not only by the nightly ftp sync.
- A "Daily Informational Reports" form with a date field (`txtDIRDate`) covering:
  - "All Bills", "Bills Introduced" and "Bills Amended"
  - "Passed the House" and "Passed the Senate"
  - "Out of Committee", "Advanced to Third Reading", "Sent to the Governor"
  - and about 30 more
- My one POST to that form returned the form page again, not a report. Its output format is unverified.

**Best allowed source:**
- Poll the current weekday's "with Last Action" PDF by conditional GET (1 request at 10 s) every 5 to 10 minutes. Diff it into a change list.
- Fetch each changed bill's status page on www.ilga.gov at 10 s each, or wait for the ftp XML that night.
- 100 changed bills take about 17 minutes.
- Freshness is bound by how often the PDF is rebuilt ("periodically", unverified). My estimate is 1 to 2 hours in session, which beats the 6-hour Open States run.

**Ask:** LIS whether a Kestrel agent may poll the static reports every 5 minutes. Also ask whether the ftp BillStatus XML could sync more than once a night.

**Verdict:** refuted that IL is "no faster than Open States". Best freshness is about 1 to 2 hours (unverified cadence).

## ID Idaho: mostly confirmed. The source is end of day, but we can beat Open States on it.

robots.txt (`legislature.idaho.gov`), `*` group:
```
User-agent: *
Disallow: /wp-admin/
Allow: /wp-admin/admin-ajax.php
Sitemap: https://legislature-simweb.idaho.gov/wp-sitemap.xml
Disallow: /committee-calendar/action~posterboard/
... (more /committee-calendar/action~*/ lines)
Disallow: /committee-calendar/action~*/
Disallow: /*controller=ai1ec_exporter_controller*
Disallow: /*/action~*/
Disallow: /wp-content/uploads/wpo-plugins-tables-list.json
```
Semrushbot, Dotbot, SeekportBot, MJ12Bot, PetalBot, AspiegelBot, AhrefsBot and MauiBot get `Disallow: /`.

`lso.legislature.idaho.gov/robots.txt`: `User-agent: *` / `Disallow: /`. That host runs "MyBillTracker" (`/MyBillTracker/Login_input.do`), so it is blocked.

Other paths, from `/sessioninfo/2026/` (seen):
- "Bill Center" (`/sessioninfo/bill-center/?year=2026`, 3.6 MB)
- "Legislation by Bill Number (Mini-Data)"
- `WeeklyBillStatus.pdf`, `2026_Key_Actions.pdf` and `ProgressRpt.pdf`
- Reading calendars and journals
- None is faster than the journal-driven status.
- The site uses a WordPress "email-subscribers" plugin, a site newsletter (unverified that it covers bills).

**Best allowed source:** the list page (or Bill Center), diffed every 15 minutes. Statuses change when the day's journals post at the end of each legislative day (the survey's quote, not re-checked).
**Freshness:** about 15 minutes after the journal posts, against 0 to 6 hours for Open States on the same data, so we gain about 3 hours on average.
**Verdict:** confirmed that no intraday source exists. Partly refuted on "no faster": a 15-minute poll beats Open States by hours. It is cheap to build (Ease 3), but the gain is small.

---

## Contacts

Every contact came from the office's own site unless the row says unverified.

| Jurisdiction | Office | Email or form | Phone | What to ask | Source URL |
| --- | --- | --- | --- | --- | --- |
| AZ | Arizona Legislative Council (the Legislature's web is run with the webmaster) | webmaster@azleg.gov (unverified: seen only in search snippets of azleg.gov and azsenate.gov) | (602) 926-4236 (Legislative Council) | Written permission for `apps.azleg.gov` BillStatus and its JSON at 1 request per second, or a data feed. Also whether Bill Status Inquiry email alerts cover status changes. | https://www.azleg.gov/location/ |
| TN | Office of Legislative Information Systems, Tennessee General Assembly | No email found. capitol.tn.gov blocks us, so I could not read its contact pages (unverified) | Unverified | An API token for `api.capitol.tn.gov` (the page says "not currently accepting new users"), or an allow-listing for `wapp.capitol.tn.gov`. Also whether an "actions since date" endpoint exists. | https://api.capitol.tn.gov/ and https://api.capitol.tn.gov/Help |
| OK | Legislative Service Bureau | webmaster@oklegislature.gov (unverified: from search; oklegislature.gov blocks us) | 405-521-5575 (unverified: from search). House main lines on okhouse.gov: (405) 521-2711 and (800) 522-8502 (seen) | Permission for `BillInfo.aspx` and the vote PDFs, or a feed. Confirm that `former.okhouse.gov` vote pages may be polled. | https://www.okhouse.gov/ (phones); search result for https://oklegislature.gov/welcome.htm (email) |
| DC | Office of the Secretary to the Council: Nyasha Howard, Secretary; Lolita Alston, Director of Legislative Services | nsmith@dccouncil.gov (Secretary), jtaylor@dccouncil.gov (Assistant Secretary), lalston@dccouncil.gov (Legislative Services) | (202) 724-8080 (Secretary), (202) 724-8050 (Legislative Services) | Written permission and an API key covering automated LIMS use at 1 request per second, despite the `Disallow: /` | https://dccouncil.gov/office-of-the-secretary-2/ |
| RI | Legislative Data Systems: Nicholas Budano, Director | No email on the page. publicinfo@rilegislature.gov is the JCLS public-records address (unverified, from search) | (401) 222-3580 | Permission for `status.rilegislature.gov`, or a feed. How many bills one Bill Tracker account may follow, and whether hourly emails cover every action. | https://www.rilegislature.gov/Pages/LegislativeData.aspx |
| VT | Office of Legislative Information Technology: Kevin Moore, Director; Adam Wood, Web Developer | kevin.moore@vtleg.gov, adam.wood@vtleg.gov; site form https://legislature.vermont.gov/home/site-resources/feedback (link seen, form not opened) | (802) 828-2228 (State House main). The IT help desk (802) 828-0291 is for legislative staff | Permission for `loadBillDetailedStatus` and `loadBillRollCalls` at our pace, or a lower Crawl-delay for one identified agent | https://legislature.vermont.gov/staff-and-offices/staff-offices/legislative-information-technology |
| IL | Legislative Information System: Brian Windisch, Executive Director | webmaster@ilga.gov | 217-782-3944 | Whether a Kestrel agent may poll `/documents/reports/static/*Last Action*.pdf` every 5 minutes, how often those are rebuilt, and whether the ftp BillStatus sync could run intraday | https://www.ilga.gov/agencies/LIS and https://www.ilga.gov/ |
| ID | Legislative Services Office | lsoweb@lso.idaho.gov (site maintainer), idleginfo@lso.idaho.gov (Information Center) | 208-334-2475 (LSO), 208-332-1000 (Information Center) | Whether an intraday status source exists, or whether bill pages could update before the journal | https://legislature.idaho.gov/redistricting/2021/contact/ (site footer) |
| WI | Legislative Technology Services Bureau, Technical Services Team | Technical.Support@legis.wisconsin.gov | (608) 267-9528 (Technical Services), (608) 264-8582 (general) | Allow `/feed/` (for example `/feed/custom/allfloor` and the per-proposal feeds) on docs.legis.wisconsin.gov for our agent | https://legis.wisconsin.gov/LTSB/contact |
| NE | Clerk of the Legislature: Brandon Metzler, Clerk | No Clerk email on the page. Use legislaturehelp@leg.ne.gov (general help) or the form https://nebraskalegislature.gov/contact/email_form.php | (402) 471-2271 | Permission to use `bills/search_by_date.php` at the 3 s Crawl-delay | https://nebraskalegislature.gov/divisions/clerk.php |
| SC | Legislative Services Agency (maintains scstatehouse.gov) | Web form https://www.scstatehouse.gov/email.php?T=L. It has a CAPTCHA, so the owner must send it | (803) 212-4490 (unverified: from the LSA manual PDF via search). Address on the form: 223 Blatt Building, 1105 Pendleton Street, Columbia, SC 29201 | Permission for `votehistory.php` and `pdfvotehistory.php`, or a data export | https://www.scstatehouse.gov/contact.php |
| CO | Legislative Information Services (site "Contact Us") and Legislative Council Staff | lis.ga@coleg.gov (site contact), lcs.ga@coleg.gov (LCS). The Office of Legislative Legal Services page was not found (404) | 303-866-3521 (LCS) | Allow `/bill_files/*/download` for our agent. Their robots.txt invites this: "revisit only if there's a specific, valid reason to grant a particular crawler access". | https://leg.colorado.gov/agencies/legislative-council-staff (redirects to content.leg.colorado.gov) |
| HI | Legislative Reference Bureau | lrb@capitol.hawaii.gov | (808) 587-0690 | Confirm that `data.capitol.hawaii.gov` is an official host we may poll every 15 minutes, and whether www's Cloudflare block on our agent can be lifted | https://lrb.hawaii.gov/ (site footer) |
| MT | Legislative Services Division | No email on the page | (406) 444-3064 (general), (406) 444-0912 (technical) | Confirm bot use of undocumented `api.legmt.gov` (Crawl-delay 10) is OK, and its stability for 2027 | https://www.legmt.gov/lsd/information/ |
| KS | Legislative Administrative Services (linked as "Contact Us" from kslegislature.gov). That KLISS sits under LAS is unverified. | LegServ@las.ks.gov | 785-296-2391 | Whether `/li/api/v13/rev-1/bill_status/` will be kept for the 2027-28 biennium (`b2027_28`), and whether an 8 MB pull every 5 minutes is OK or the Atom feeds are preferred | https://www.kslegislature.gov/las/ |
| UT | Utah Legislature webmaster | Form "Contact the Webmaster" at https://le.utah.gov/contact.htm. Token signup: https://le.utah.gov/tracking/trackingCreateNewDeveloperToken.jsp (button target seen on the developer page; not opened, and whether it needs a login is unverified) | (801) 538-1408 (Senate and House) | Whether `billlist` may be polled every 5 to 15 minutes in session instead of "no more than once an hour", and whether bill JSON includes roll calls | https://le.utah.gov/data/developer.htm |

### Robots re-checks for the ask hosts (fetched today)

- `docs.legis.wisconsin.gov`: unchanged. It disallows `/frame$`, `/frame/`, `/scroll/`, `/feed/`, `/doc/feed/`, `/breadcrumbs/`, `/preferences$`, `/preferences/`, `/search` and one LRB PDF. No Crawl-delay.
- `nebraskalegislature.gov`: unchanged. `Disallow: /trans/search.php`, `/bills/search_by_date.php`, `/bills/search_by_introducer.php`, and `Crawl-delay: 3`.
- `www.scstatehouse.gov`: unchanged. `Disallow:/images/ /jpeg/ /gif/ /dashboard/ /sys/ /query /votehistory /pdfvotehistory.php`.
- `leg.colorado.gov`: unchanged in effect. It also disallows `/initiative_files/*/download`, `/laws/session-laws/*/download`, `/summary_attachment/`, `/house/ss` and `/senate/ss`, then `Allow: /`.
- `data.capitol.hawaii.gov`: `User-Agent: *` / `Allow: /`, with `Disallow: /*.axd` and related lines. SiteimproveBot gets `Disallow:/*.htm$`.
- `api.legmt.gov`: `User-agent: *` / `Crawl-delay: 10`.
- `kslegislature.gov`: robots.txt is 404, so no rules.
- `glen.le.utah.gov`: 404, so no rules.
- `le.utah.gov` was **rewritten 2026-11-23** ("Curated on pubngx for Google organic indexing"; "nginx rate limits remain"). The `*` group still has `Crawl-delay: 10` and disallows `/templates/`, `/includes/`, `/lfa/cobi/t3$t/`, `/lfa/dashboard_dev/`, `/lfa/devTest/`, `/DynaBill/svotes.jsp`, `/av/floorArchive.jsp`, `/av/committeeArchive.jsp` and `/av/redirect.jsp`. The developer page still says "We recommend you check this no more than once an hour" for `billlist` and calendars, and "Applications found abusing the system may be blocked."
