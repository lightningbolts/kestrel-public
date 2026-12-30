# 0469 The bill page shows roll calls as counts and links to the names

- Date: 2026-12-03
- Task: K-411

## Context

The owner's rule (2026-12-03): every page loads in at most 1 s, preferably 0.5 s. In production, `/bills/us/119/hr-1` took 3.7 s (2.8 s to first byte) and sent 5,041 KB of HTML. `VotePanel` drew every roll call's full member list inline, in a closed `<details>`, once as HTML and again in the React Server Components payload. `billVotes` read every cast of every roll call to do it.

The design spec (section 1) gives the bill page "Votes (each roll call with its tally and seat chart)" and the vote page "the full roll call with filter and search". It also says every count on a vote page can be traced to named members. The bill page never drew a seat chart. It links "Chamber view" to the vote page's seats.

## Decision

1. The bill page's roll call names now live on the vote page. Each roll call on the public and workspace bill pages keeps its date, motion, result, tally, needed line, bar, Aye, Nay, and Not voting key, party table, and "Chamber view" link. In place of the inline list it shows a plain link, "Full roll call (435)", to `/votes/<id>#roll-call` (`/w/<slug>/votes/<id>#roll-call` in a workspace). A committee report shows "Committee signatures (n)" and links to `/votes/<id>`, which lists the signatures (rule 9).
   - Why a link and not a disclosure that fetches the list: the spec gives the member list (with filter, search, and party breaks) to the vote page, the link works with scripts off, and it needs no new route or cache.
2. The bill page reads counts, not casts. `billVoteCounts` (`apps/web/lib/data/bills.ts`) returns the votes and one row per vote, party, and position (`CAST_COUNTS_SQL`, a `group by` that the `vote_casts_party` index answers). No member name is read.
   - The tally and party table come from these counts. This is the same arithmetic as before (`lib/votes` reads a row's `n` as its number of casts), so a roll call stored with no names still falls back to the chamber's reported counts.
   - The vote sums check is unchanged. The "does not add up" warning still reads `counts_match`, and the vote page still draws every cast.
   - `billVotes` (every cast) stays for the bot's executor, which reads names.
3. "How your legislators voted" reads only the reader's own legislators' casts (`memberCasts`, cached per bill and member set under the bill's purge tag) instead of filtering the whole roll call.
4. The bill side panel (`PanelViews`) uses the same counts.
5. Markup trims that change no pixel, so a page of fifty panels stays short:
   - Each line of the tally, needed sentence, and key is one text node, so React emits no `<!-- -->` separators.
   - Bar widths are rounded to two decimals.
   - The party table no longer emits an undefined `aria-labelledby`.

## Measurements

Local production build (`next build` and `next start`, archbox, local Postgres 17). The test data copies a bill shaped like `/bills/us/119/hr-1`: 50 House roll calls of 435 casts each (21,750 casts). Each figure is from one cold request and five warm ones, measured with curl.

| | HTML | Time to first byte, cold | Time to first byte, warm |
| --- | --- | --- | --- |
| Before (main at 4f0c3637) | 19,630 KB; 43,405 `person-link`, 21,473 `sq aye` | 1.42 s | 1.08 to 1.19 s |
| After | 301 KB (15 KB gzipped); no `person-link`, no seat squares | 0.04 to 0.06 s | 0.02 to 0.04 s |

- The vote page `/votes/<id>` for one of these roll calls is unchanged at 713 KB and about 0.03 s warm.
- At 301 KB the HTML is 1 KB over the brief's 300 KB target with fifty full panels. Each panel is about 1.7 KB of HTML plus about 3.5 KB of its RSC copy.
- Production adds a source line per panel, about 0.4 KB.
- Production's own hr-1 sent about 2,850 casts, so it has fewer roll calls than this copy and its page will be well under 300 KB.
- If a bill with fifty or more roll calls needs to be smaller, the next step is to pass each folded panel's data (vote and counts, about 1 KB) to a client component instead of its element tree. That would cut the page to about 175 KB. It was left out here because it moves date and source formatting into the browser, where a different ICU can mismatch hydration.

## Other pages checked

- `/people/<id>` vote records page at 40 roll calls (`RECORD_PAGE`), one row each, and the session vote grid is keyset paged at 40.
- Committee pages list members, not casts.
- Dashboards read precomputed tables (rule 25).
- None of these draws a full member list per roll call, so none was changed.
- The vote page is over 500 KB for a 435-seat chamber, but it is the member list this rule points to. It draws every seat three ways (seat chart, tile grid, roll call). Shrinking it is a separate task.

## Consequence

A reader reaches every member's vote from the vote page, with or without scripts. A test that needs the names on a roll call renders the vote page, not the bill page. `apps/web/test/k411-bill-page-votes.test.tsx` renders a bill with 50 roll calls of 435 casts and checks that no member name appears, that each roll call links to its list, and that the page stays under 300 KB of rendered markup. It also checks that the vote read returns counts only.
