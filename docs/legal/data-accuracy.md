# Kestrel Data Accuracy Statement

Draft — not yet reviewed by counsel. Last updated 2026-11-26.

Kestrel, owned by Click Platforms LLC, shows legislative data that we collect from free public sources and store ourselves. This statement says where the data comes from, how fast it should update, what we do to keep it right, and where it can go wrong.

**The official record always wins.** If Kestrel and a legislature's own website, journal, or printed bill disagree, trust the legislature. Kestrel is not an official record, and we do not guarantee that any data in it is accurate, complete, or current.

## 1. Where the data comes from

Every source is free and public. Kestrel uses no paid data. The only data source keys we use are free keys that a legislature issues itself to anyone who asks; a state whose key we do not have is skipped, not guessed.

| Source | What it gives us |
| --- | --- |
| Washington Legislative Web Services (the Legislature's official feed) | Washington bills, actions, committee meetings, amendments, sponsors, committees, and roll call votes |
| Washington Legislature bill files (`lawfilesext.leg.wa.gov`) | Printed bill text, with page and line numbers |
| Washington Legislature cutoff calendars | Washington session cutoff dates |
| Washington Office of Financial Management fiscal note system (`fnspublic.ofm.wa.gov`) | Fiscal notes for Washington bills: each agency's cost by biennium and fund, staff, and local impact |
| Washington Governor's executive order pages | Washington executive orders |
| Open States scrapers, run on our own server | Current bills, actions, versions, votes, and hearings for other states |
| Legislatures' own vote pages (Arkansas, Massachusetts, Minnesota, New Jersey, Vermont) | Roll call votes, in place of the Open States copy for those states |
| Legislatures' own bill text files (PDF, HTML, and Word) | Bill text for other states |
| Open States database dump | Past bills, actions, votes, and people for all states |
| openstates/people | State legislators, their roles, and office contact details |
| govinfo BILLSTATUS bulk files (US Government Publishing Office) | Congress bill status, actions, cosponsors, and committees |
| govinfo BILLS and Federal Register bulk files | Bill text for Congress, and federal executive orders |
| unitedstates/congress | House and Senate roll call votes, and bill text |
| unitedstates/congress-legislators | Members of Congress, their terms, and IDs |
| Census Bureau TIGER files, 2020 Redistricting Data (PL 94-171), and Vintage 2025 population estimates | District maps, and residents per district |
| Census Bureau Geocoder | The map point for an address you type in the district finder or map search |
| Photon and Nominatim (OpenStreetMap search) | Address suggestions as you type, and "did you mean" choices when the Census Geocoder finds nothing |
| Hand entry from each legislature's published calendar and website | Links to official comment, testimony, and election pages |

Planned for Washington, not live yet: committee sign-in records, which we plan to request from the House and the Senate by public records request (not sent yet); lobbying reports and PAC contributions from the Public Disclosure Commission; and current law from the Revised Code of Washington.

Each panel in Kestrel names its source and the time we last read it.

## 2. How fast data should update

These are our targets, from a change at the source to the change showing in Kestrel. They are goals, not promises. Kestrel offers no service-level guarantee.

| Source | Target |
| --- | --- |
| Washington (official feed) | 5 minutes, during session |
| Congress bill status | 30 minutes after each Government Publishing Office batch. GPO publishes about every 4 hours. |
| Congress roll call votes | 60 minutes, during session |
| Other states (Open States scrapers) | 6 hours, during session. Out of session, our target is daily. |

What can slow this down:

- A source can be down, slow, or changed. We limit ourselves to about one request per second per site and follow each site's robots.txt, so a very busy day can push Washington past 5 minutes. (Three hosts are exceptions to robots.txt, each a documented public service whose own terms allow our use: the Washington Legislature's web services, Photon, and Nominatim.)
- Open States scrapers break when a legislature changes its website. A broken scraper means that state stops updating until it is fixed.
- We are adding states in stages. A state may show past sessions before it shows live updates.

Our public health page at `kestrel.joinclick.co/health` shows each source's last successful update and, for each target we have set up there, whether the source is behind it. Not every target above is set up yet: for the Open States scrapers, only Oregon's in-session target is. Our team gets an alert when a source misses its target twice in a row.

## 3. How we keep the data right

- **We keep the original.** We store a copy of every file we fetch, with its fetch time and a fingerprint, before we read it. If our reading has a bug, we fix it and re-read our copies.
- **We record only real changes.** A bill's "changed" time moves only when its content changes. Fetching a bill again with no change creates no update and no alert.
- **No alerts on history.** When we load past sessions, we create no alerts.
- **One bill is one bill.** Washington labels such as S, E, 2S, and ESSB mark versions of a bill, not new bills, so ESSB 5001 and SB 5001 are the same bill. The same number in a new two-year session is a new bill.
- **Dates are the legislature's dates.** We store the date of each action as the legislature's own local date. We show separately when we detected it.
- **Votes are checked.** We store each roll call member by member. We check that the members' votes add up to the totals the chamber reported. A vote that does not add up is flagged, and its alert is held until a person checks it or a later fetch brings counts that add up. A voice vote shows that the chamber recorded no names. Committee report signatures are shown as signatures, not as Aye or Nay votes.
- **No made-up data.** Kestrel never shows sample or placeholder data outside tests. If we have no data, the page says so. A cutoff date we have not entered shows as "not entered", never as a guess.
- **Every number has its bills.** Each count on a dashboard links to the bills behind it.

## 4. Known limits

- **Sources make mistakes.** If a legislature posts a wrong date or vote and corrects it later, Kestrel shows the error until the correction reaches us.
- **Summaries are written by a language model.** Plain-language summaries, detailed summaries, "what changed" notes, and bill comparisons are written by a language model (Google Gemini) from the bill text. Kestrel labels them. They can be wrong, miss important details, or misstate a bill's effect. Read the bill text before you rely on one.
- **Amendment language must be checked.** Generated amendment lines cite page and line numbers that we read from the printed bill. Washington prints line numbers, so these should match. Other states fall back to section references. Check every line against the printed bill before you use it. Kestrel never files anything.
- **District lookups use the maps in effect today.** After redistricting, new maps take effect when the new members take office, so the finder may differ from the newest published maps until then. The Census Geocoder can fail to find an address. When it does, we offer close matches from OpenStreetMap search, and you can share your device location or drop a pin instead. A suggestion matched only to a street, not a house, is never used to pick your district.
- **Residents per district are estimates.** We show the Census Bureau's Vintage 2025 estimate, summed from 2020 census blocks. It is not a count.
- **Scanned bills are read by machine.** When a legislature posts a bill as a scanned image with no text, we read it with optical character recognition. It can misread characters, such as 1 for l, or drop a comma.
- **Fiscal notes are read from PDFs.** We read each agency's amounts from the Office of Financial Management's PDF. A note we cannot read reliably shows as "Not parsed" with its link, never as zero.
- **Cutoff dates come from published calendars.** Washington's cutoff dates are read from the Legislature's cutoff calendars and checked against each calendar's own day of the week; a draft calendar is skipped. Legislatures change calendars, and a change reaches Kestrel only when the new calendar is posted.
- **Civic links are entered by hand,** from each legislature's website. We check them, but a person can make a typing error.
- **Testimony is counted, not named.** When this feature is live, testimony from committee sign-in shows organizations by name and individuals only as counts. It reflects who signed in, not who spoke, and not everyone who holds a view. A testimony panel is planned and not built yet. Until the Legislature sends the records, it will say no sign-in data is available and link to the Legislature's own sign-in page.
- **Organization names are matched.** Lobbying and testimony records spell organization names many ways. We match them by machine with a person's review. A match can be wrong.
- **Predictions are not offered yet.** Passage odds, timing, and vote predictions are planned for after the pilot. When they arrive, each will show its published accuracy score.
- **Reports in PDF** print a few uncommon characters as "?".

## 5. Report an error

If you find an error, email `<contact email>` with the bill or page and what you think is wrong. We trace each error to its cause and fix the cause, not just the one record.

## 6. No warranty

Kestrel provides this data "as is". Click Platforms LLC makes no promise that it is accurate, complete, or current, and is not responsible for decisions made on it. Our [terms of service](terms-of-service.md) set out the full disclaimer and the limits of our liability. [LAWYER: confirm this section matches the terms of service disclaimer and limit of liability.]
