# 0407 Named states on people pages and a bipartisan bill filter

## Context

The second website review (2026-12-01, K-335) found that a U.S. Representative's page said
"Congressional District 33" with no state, a state legislator's profile never named the state,
the member card repeated the district in parentheses, and the profile's "Bills with a cosponsor
from the other party" figure linked to every bill the member sponsored.

## Decision

1. **District labels.** `districtLabel` (`lib/chambers.ts`) names the state of a U.S. House seat
   from its code: "California's 33rd Congressional District", "Alaska, at large". A code with no
   known state keeps "Congressional District 7" and "At large". State seats are unchanged.
2. **Profiles.** `MEMBER_SELECT` (`lib/data/people.ts`) reads the chamber's jurisdiction name,
   code and kind. A state legislator's eyebrow ends with the place (`placeLabel`, decision 0406):
   "Representative, House of Representatives, Washington". A member of Congress gets no extra
   part, since the district or the senator's seat names the state.
3. **Member card.** The card spells out the party and the district, so it drops the "(D-33)"
   suffix the name link uses elsewhere.
4. **Bipartisan filter.** The bill list takes `bipartisan=1`: bills whose prime sponsors and
   cosponsors matched to members include both a Democrat and a Republican, each by their role in
   that legislature on the day the bill was introduced (today with no date), else their latest
   role. This is the dashboard's rule (`kestrel_ml.dashboards.metrics.bipartisan`); the
   legislator score `bipartisan_cosponsor_rate` has no job writing it yet, so the dashboard rule is
   the only definition in code. The filter is kept only with a legislature or a sponsor chosen,
   because it reads each bill's sponsors and would be too slow across every bill at once. The
   cache key gains a part only when the filter is set, so every other list keeps its key. The
   profile's figure links to the member's own bills in the scores' session with the filter.
5. **Congress's name.** The people directory names the federal legislature `CONGRESS`
   ("Congress", decision 0396), not "U.S. Congress".
6. **Executive orders.** A one-place list is titled with `placeLabel` ("District of Columbia
   executive orders"); the President's list is "Executive orders of the President", not "United
   States executive orders". The order page's crumbs end with "Executive Order N", and the text
   has its own source line with the time Kestrel last read the text file
   (`core.executive_orders.text_fetched_at`).
7. **Committee page.** The seat chart note says "the chair is ringed" only when a seat is the
   chair. An empty hearings list has the legislature's newest read as its source line.

## Consequence

A profile, card or search line that names a U.S. House district now carries the state. The
bipartisan filter has no menu control on /bills yet; it arrives by link, shows in the list's
sentence ("with a Democratic and a Republican sponsor"), and is cleared with the other filters.
