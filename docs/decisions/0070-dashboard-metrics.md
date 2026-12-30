# 0070: Dashboard map modes and metrics for paying customers

## Context

The StatePulse dashboard map offered more state modes than Kestrel's national map (K-51): bill
velocity, bipartisan sponsorship, trending topics, representatives, voting power, and the state
lower, state upper, and congressional district views. Spec section 7 lists most of them under
"State modes" and "District layers". K-59 asked which of them Kestrel's data supports now, and for
the four to six figures most useful to lobby firms, advocacy groups, and campaigns.

What the production data holds (read-only checks, 2026-11-22):

- Bills, actions, stages, and referrals for every loaded state. Referrals carry a committee id for
  about 21,600 of 75,000; committee reports (`committee-passage*`) number about 31,000.
- Sponsors are matched to members (`core.bill_sponsors.person_id`) for Congress only. Washington
  has about 28,000 sponsor rows and none are matched yet.
- `core.session_cutoffs` is empty. `core.districts.population` is null everywhere. Hearings (1,149)
  are not linked to bills.
- District maps exist for 154 chambers (52 U.S. House, 50 lower, 50 upper or one-chamber).

## Decision

The hourly dashboard job (`kestrel_ml.dashboards`) precomputes every new figure into
`ml.dashboard_figures`, with its bills or members (rule 25). Migration 0013 widens the panel and
measure check constraints. Each figure links to its list, and a figure with fewer than 20 bills
behind it is a table (or an unshaded tile), as before.

### Metrics (legislature dashboards)

1. **Where bills stop** (`bottlenecks`). This session's bills by the furthest stage reached, per
   chamber of origin, and for the 15 committees per chamber with the most referrals: bills
   referred, reported out, the share reported, and still in committee. A lobbyist's first question
   about a bill is whether it will get out of committee; this shows which committees hold bills
   and how many. A bill counts as reported out of a committee when, after the referral, a
   committee report names that committee, a report naming no committee comes from the
   committee's chamber (many sources do not name the committee on the report), or the bill passes
   the floor of the committee's chamber. A report naming another committee does not count.
2. **Time to passage** (`passage_time`). The median days from introduction to the first passage in
   the chamber of origin, per chamber and for both, with the bills that passed. It tells a client
   how fast a bill can move this session, and it is the spec's "Time to passage" map mode.
3. **Sponsor success** (`sponsor_success`). For members with five or more bills as prime sponsor:
   the share that passed their chamber or went further, the count, and the bills enacted, plus the
   member whose bills on each topic passed most often (three or more topic bills, one passed).
   Choosing a sponsor is the most common decision a campaign makes; the raw "most bills" list
   (K-11) rewards volume, this one rewards results.
4. **Bipartisan sponsorship** (`bipartisan`). The share of bills with two or more matched sponsors
   that have a Democrat and a Republican among them, per chamber and for both, and the same share
   for each member's bills. A sponsor's party is their party on the day the bill was introduced.
   Advocacy groups look for cosponsors who cross the aisle; this is the spec's map mode.
5. **Topic trends** (`topics`, replacing K-11's panel). For each of the 22 fixed topics (decision
   0066): bills this session, the change in the topic's share of all bills against the session
   before, counted to the same day of that session, in percentage points (stored unrounded, so the
   rising topic is the largest gain; the page rounds to a tenth), and the topic's bills
   acted on in the last seven days. K-11 read `core.bill_topics`, which few sources fill, so the
   panel was empty almost everywhere; the word lists work in every state.

### Map modes (national map, `/dashboards`)

- **Time to passage**, **Bipartisan sponsorship**, and **Rising topic** read figures the job copies
  into each summary panel (`median_days`, `bipartisan_share` with `multi_sponsor`, `top_topic`), so
  the map number and the panel number are one count. The 20-bill rule counts the passed bills,
  the bills with two or more sponsors, and the rising topic's bills.
- The rising topic is the topic with the largest positive change in share. The spec names a
  z-score from `ml.topic_trends`; that table waits for the ML work after the pilot (section 9), and
  the share change needs no model. A z-score can replace it later under the same mode.
- **Legislators** colors each state by the party holding a majority of every chamber's seats filled,
  hatched when the chambers differ, neutral when no party holds one or when any chamber's roster
  is not loaded (one loaded chamber never stands for the legislature). This is the one mode that
  uses party colors, and it uses them only for party. Its table lists seats by party in each
  chamber, each count linking to its members, and cites the makeup panel's source (the roster),
  not the bills' source.
- **District layers**: a tile map per layer (state house, state senate, congressional), each state
  linking to its existing district map (`/dashboards/districts/<key>`). A one-chamber legislature
  appears in both state layers. The list of every map stays below as the plain path.

### Not built, and why

- **Near a cutoff** (bills that must clear a stage soon): no cutoffs are loaded.
- **Hearing to floor**: hearings are not linked to bills.
- **Representation and voting power**: district population is not loaded.
- These are not shown as empty modes. Each can be added when its data lands.

### Left for K-27

The MapLibre map: real state and district shapes in one map with pan and zoom, the overlays on
district layers (party, bills sponsored, legislator score, district shape) in one view, the address
search, the light and dark basemaps, PMTiles, and the Representation mode once population is
loaded. The tile maps here stay as the table-backed fallback the spec asks for.

## Consequence

- The sponsor-based panels (sponsor success, bipartisan sponsorship, and the bipartisan map mode)
  fill only where sponsors are matched to members: Congress now, each state once its roster
  matching lands. Until then those panels say so, and those states stay unshaded in the
  bipartisan mode.
- Washington's topics panel changes from K-11's subject tags to the word lists. Its test
  expectations change accordingly.
- Every new figure adds about 10 to 40 rows per legislature to `ml.dashboard_figures`; the job's
  queries read one session's bills at a time.
