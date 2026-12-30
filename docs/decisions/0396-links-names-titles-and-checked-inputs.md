# 0396 Working links, one form for names and titles, and every input checked

## Context

A review on 2026-11-30 (K-323) found a footer link and the G then V key going to `/#votes`, an
anchor on the home page rather than the floor vote list; bill pages whose crumbs skipped "Bills";
the member page linking "Voted with party" to the roll calls where the member broke with party;
member names written by hand in workspace panels and the U.S. House suffix cut to the seat number
("D-9"); three inline ways to name Congress; pages with the bare site title; a Washington-only site
description; and inputs that trusted their shape: `decodeURIComponent` on the sign-in return path
with no `try`, `x in STATE_NAMES` (true for `constructor`), a district layer written into SQL, and
bill routes that read the database for any address. The address form kept a shared point after the
address changed, and the sign-in form stayed disabled after a request that threw.

## Decision

1. **Links.** "Recent floor votes" and G then V go to `/votes`, the list of every floor vote. The
   home page keeps its own votes section; nothing links to it by anchor.
2. **Crumbs.** The bill page reads "Kestrel / <Legislature> / Bills / <bill>" and the text page adds
   "/ Text". The legislature links to its dashboard, "Bills" to `/bills?state=<abbr>`. The vote
   pages' crumbs stay with K-326.
3. **Score links.** `SCORE_FILTERS` in `lib/data/voteRecord.ts` names the voting record filter behind
   each score, typed against `VOTE_FILTERS`, so a missing filter fails the type check. Missed votes
   link to Not voting. Party unity is the share of the member's Aye and Nay votes cast with their
   party's majority (`core.party_unity`), so it links to Aye or Nay, the votes it is computed over;
   the record's own "broke with party" count already links to Broke with party. The voting spectrum
   score links to Aye or Nay.
4. **Names.** `suffixDistrict` in `lib/chambers.ts` gives the district in a name's party suffix: the
   state seat's code ("D-15"), the U.S. House state and seat ("D-WA-9", "R-AK-AL"), and a U.S.
   senator's state from the seat label ("D-WA"). This replaces "the number alone for the U.S.
   House" on the member directory, the bill page's legislators, and the member card. The workspace
   people feed and Following list, the alert settings, the insight vote splits and sponsor table,
   the attention table, and the dashboard member tables name members through `PersonName`; a feed
   row with no party shows the name link alone. K-321's `BarChart`, `Delegates`, and `MemberName`
   are left as they are. No `STAGE_LABELS[` read remained after K-322.
5. **Congress.** `lib/congress.ts` holds `CONGRESS`, `legislatureName`, `ordinal`, and
   `congressName` ("119th Congress"). `legislatureLabel` and the pages that wrote
   `kind === "federal" ? "Congress" : name` use it.
6. **Titles.** Every public page exports a title or `generateMetadata`, checked over the route tree.
   The home page's title is the absolute "Kestrel" (the site's own name, not "Kestrel, Kestrel");
   the district map takes its map's name; `/bills` with one legislature takes its heading
   ("Washington bills"). The site description is Neon's C-5.
7. **Inputs.**
   - `decodeNext` decodes the OAuth return path in a `try` and falls back to `safeNext(null)`.
   - `isStateCode` is an own-key check (`Object.hasOwn`); all five callers use it, and the map's
     other-state message checks both codes before reading a name.
   - `layerData` checks the layer with `isLayer` and binds it as `$1`.
   - `isBillRoute` (`lib/billRoute.ts`) accepts a two-letter legislature abbreviation (the shape
     `billIdByKey` already required; the jurisdictions table, not `STATE_NAMES`, is the list), a
     session of letters, digits,
     spaces and `. _ ( ) ' - %` up to 80 characters (the `%` lets an escaped space through), and a
     bill slug `<letters>-<1 to 6 digits>`, the shape `parseBillSlug` reads. `loadBill` and
     `billTermRedirect` return null on a failed check before any read, so the bill, text, and embed
     pages and their metadata answer 404 with no query.
8. **Forms.** `AddressForm` clears the hidden latitude and longitude when the address field changes
   and before a picked suggestion submits, turns "Use my location" off while the lookup runs or the
   browser is locating, and gives the location error `role="alert"`. `SignInForm` wraps each request
   in `try/finally` and re-enables its buttons unless the browser is leaving for the provider or the
   next page; a thrown request shows its message as `role="alert"`, as a returned error already did.

## Consequence

A member card and a directory row now read "(D-WA-9)" for a U.S. Representative and "(D-WA)" for a
Senator. A bill address with a state that is not two letters, an odd session, or a malformed slug is a 404 that
costs no query; a real session identifier with a character outside the allowed set would also 404,
so a new source with such identifiers must widen `SESSION` in `lib/billRoute.ts`. The tests are
`apps/web/test/k323-links-names-inputs.test.tsx` and `apps/web/test/k323-forms.test.tsx`.
