# 0249 How to weigh in: sign-in close time and the embeddable link card

## Context

Spec section 18 (B8) and design spec section 11 ask for a box on every bill page with the next hearing, when testimony sign-in closes (with a countdown), which of the reader's legislators sit on that committee, and the official sign-in and comment links, plus a link card a group can embed on its own site. The spec does not say where the close time comes from, how the card is served, or what the card shows in place of the reader's legislators.

## Decision

- **Close time.** The close time is the meeting's start minus a per-legislature rule in `apps/web/lib/weighIn.ts`. Washington's Committee Sign-In closes one hour before the meeting starts (leg.wa.gov, "How to testify at a committee meeting"), for every committee. A legislature with no published rule has no entry, and the box shows no close time: Kestrel does not guess one. The countdown ("Sign-in closes in 2 hours, at 9:00 AM PST.") is worked out on the server for each request, so it reads the same with scripts off. Past the close, the button becomes a plain "Official sign-in page" link.
- **Reader's legislators.** The box lists the reader's own legislators (from the district cookie) with a current seat on the hearing's committee, officers first. With no saved address it links to `/reps`; with an address in another state, or a hearing that names no committee, the line is left out.
- **Link card.** `/embed/bills/[state]/[session]/[id]` is a new public route that shows the same box alone, with no site navigation, marked `noindex`. Every link opens a new tab, and the card links back to the bill and to "Find your legislators". A district cookie does not reach a frame on another site, so the card never names legislators. The bill page shows the embed code (an `iframe` with a plain link under it for readers without frames) in a closed `details` under the box.

## Consequence

- Adding another legislature's close time is one entry in `SIGN_IN_CLOSES_BEFORE`, with its source cited.
- The site sets no `frame-ancestors` or `X-Frame-Options` header, so any site can frame the card. If such a header is ever added, `/embed/` must be exempt.
- The card reads only public data, through the same cached `loadBill` read as the bill page.
