# 0430 Store lead sponsors and cosponsors as the source labels them

- Date: 2026-12-01
- Task: K-359

## Context

The completeness audit of 2026-12-01 (read-only, production at main 0584594a) found
current-session sponsors stored only as `kind = 'primary'`, several per bill, with no
`cosponsor`. The counts were Iowa 6,369 rows on 1,828 bills, Kansas 3,367 on 361, Oklahoma
8,551 on 6,006, Rhode Island 19,416 on 3,020, and Vermont 16,360 on 1,647. It also found Montana
2025 with 1,761 of 6,159 bills sponsored, and Oregon 2026R1 with 172 of 304.

Where each state's sponsors come from:

- Iowa (`ia-legis`), Kansas (`ks-kslegislature`), Montana (`mt-legmt`) and Oregon (`or-olis`)
  have fast adapters that are the primary source and write sponsors.
- Oklahoma, Rhode Island and Vermont bills, and their sponsors, come from Open States
  (decision 0014). Our `ok-okhouse`, `ri-rilegislature` and `vt-legislature-milestones` adapters
  are secondary: they write roll calls, versions or milestones, never sponsors
  (`pipeline/commit.py`). The Open States reader makes a row `primary` when the scraper's
  `primary` flag is set and `cosponsor` otherwise (`openstates.source.sponsor_snaps`, decision
  0102).

Each source was read on 2026-12-01 with the recording User-Agent at 1 request per second, after
its robots.txt. The pages are in `services/ingest/tests/fixtures/k359/`.

## Decision

1. **Iowa: all primary.** The bill history prints "By Staed, Winckler, Blake, ... and Weiner"
   (SF 100, 91st GA). That is one list, with no lead and no co label. The Open States scraper
   reads it the same way.
2. **Kansas: all primary.** The API's `ORIGINAL_SPONSOR` and `SPONSOR_NAMES` lists are the same
   on all 1,483 bills of the 2025-2026 biennium (161 bills have more than one name). The source
   names every sponsor as an original sponsor. The adapter already stores a name that is only in
   `SPONSOR_NAMES` as a cosponsor (K-123). No bill has one today.
3. **Rhode Island: all primary.** The bill text prints "Introduced By: Representatives Bennett,
   Corvese, Potter, ... and Read" (2026 H 7100), again one unlabeled list. The status reports
   the Open States scraper reads are on `status.rilegislature.gov`, whose robots.txt disallows
   `/` (decision 0363). Kestrel reads them nowhere.
4. **Oklahoma: no change, blocked.** The pages that label principal authors and co-authors
   (`www.oklegislature.gov/BillInfo.aspx`) are disallowed by that site's robots.txt for every
   crawler but the named search engines (decision 0314). Kestrel adds no fetch for them. The
   stored rows are what Open States stored as the principal authors of each chamber, which
   the page itself labels as principal, so `primary` is right for them. 8,551 rows on 6,006
   bills is 1.4 per bill: a House principal author, and a Senate one once the bill has one. Co-authors are missing
   and stay missing while the site is closed to us.
5. **Vermont: the source labels a lead sponsor, and the scraper drops the label. Not fixed
   here.** The bill status page lists the lead sponsor, then
   `<li><span class="additional">Additional Sponsors</span></li>`, then the rest (H.1 of
   2025-2026: LaLonde, then Cina, Ode and Sibilia). The pinned Open States scraper selects
   `li[a]` (items with a link). The label's item has no link, so it never switches to
   `cosponsor`, and every sponsor is stored primary. The fix is a one-line scraper patch in
   `infra/openstates/patches/` (decision 0045): select `li[a or span]`, so the label's item is
   seen. Once it runs, the reader stores the rest as cosponsors without any Kestrel change
   (`test_k359_sponsor_kinds.py` shows the rows it would write).

   It is **not** in this change, for two reasons. `infra/openstates` is outside the files K-359
   owns. More importantly, the rollout would alert. After the image is rebuilt, the next
   scheduled Vermont run would import every relabeled sponsor as a changed bill in a *live*
   run. The committer would then see each relabeled sponsor as one sponsor removed and one
   added, two `sponsor.changed` events each: about 14,700 sponsors (16,360 rows less one lead
   per bill), so about 29,000 events on 1,647 bills. Rule 5 needs a
   quiet path first. Either a current-session Open States reload as a backfill run (today
   `scheduled-run.sh --session` refuses a session that has not ended, decision 0380), or the
   committer updating a same-person kind change in place without an event. The owner picks one.
   The patch and the quiet path then ship together.
6. **Montana: the unsponsored rows are bill drafts, not bills.** The fast adapter drops drafts
   (an LC number with no bill type, decision 0241). The Open States Montana scraper, however,
   yields every draft that was never introduced as a bill whose identifier is its draft number
   (`LC0196`), with no sponsor (`sponsorId` is empty until a bill is introduced). The reader
   accepts `LC 196` as bill type `LC` (`openstates/identifiers.py`). A draft's requester
   (`draft.requesterId`) is not a sponsor of a bill. Decision 0387 already keeps Iowa, Nevada
   and Wyoming drafts out as not bills. Nothing is written or deleted here. The owner can
   confirm with the read-only query in the K-359 pull request. Keeping Montana drafts out
   (`_DRAFTS['mt']`) and retiring the stored ones is a follow-up.
7. **Oregon: committee sponsors and requesters.** OLIS marks a committee bill's sponsor row
   `SponsorType = 'Committee'` with a `CommitteeCode` and no member (HB 4177: `HRULES`). The
   parser kept only member rows. A presession-filed bill has only a `Presession` row, and the
   measure's `AtTheRequestOf` says who asked for it ("(at the request of Senate Interim
   Committee on Commerce and General Government)"). Now:
   - A committee sponsor row is a `primary` sponsor named as OLIS prints it ("House Committee
     On Rules"). The bill sponsor linker matches it to the committee and sets
     `entity = 'committee'` (decisions 0111 and 0306).
   - The measure request expands each sponsor row's committee
     (`MeasureSponsors/Committee`), so every measure carries its own committee name. A name
     taken from the other bills of a batch would change with the batch, and a changed name
     alerts. A payload stored before this change has no expansion, so the batch's agenda
     items name the committee, or the code stands.
   - `AtTheRequestOf` gives `requester` rows after the sponsors, on every bill that prints it.
     It splits on "for" or "and" only before a member's title, so "Ways and Means" stays whole.
     A member's title is taken off and gives the chamber ("Representative Nathan Sosa" is
     Nathan Sosa of the House).
   - Members keep their kinds: `Chief` is primary and `Regular` is a cosponsor.
8. **The Oregon reload reads the API again.** `python -m kestrel_ingest.adapters.or_olis.live
   --backfill <session>` lists the session and writes every bill through the adapter's own
   resumable backfill, as a `backfill` run: no events and no deliveries (rule 5). Every payload
   is stored raw before it is parsed (rule 3). The change-list marks stay where they were.
   It does not reparse stored payloads, because those were asked without the committee
   expansion. A reparse would store committee names that the next live read of the same bill
   could change, and that change would alert. A second reload changes nothing.

## Consequence

- Iowa, Kansas and Rhode Island keep their rows, now pinned by tests on recorded pages.
- Oklahoma and Vermont keep all-primary rows until the owner acts (items 4 and 5).
- Oregon's committee bills get their committee as sponsor, and every bill that prints
  `AtTheRequestOf` gets its requesters. A live run before the reload would announce those rows
  as added sponsors on any bill that changes, so the reload runs right after deploy. Oregon is
  out of session, so few bills change in the meantime.
- Montana's audit count stays as it is until drafts are kept out (item 6).
