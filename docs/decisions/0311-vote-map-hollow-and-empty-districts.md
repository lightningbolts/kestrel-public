# 0311 The District map draws not-voting seats in lines and names its empty districts

- Date: 2026-11-28
- Task: K-233 (No unexplained unshaded district on a roll call's District map)

## Context

After decision 0305, the House map of roll call 01a20158 (H.R. 4464) still showed about 40 districts that looked black in dark mode. Against the live congress tiles and production casts, two causes accounted for all of them:

- **32 districts held by a member who did not vote.** In Party and vote, a not-voting seat is paper (`var(--surface)`) edged in its party's color (decision 0305). In dark mode, paper is the map's own near-black, and a 2 px edge disappears at national zoom. Those districts were CA-3, CA-16, CA-27, CA-34, CA-46, FL-2, FL-7, FL-13, FL-16, FL-17, FL-19, FL-27, GA-4, GA-11, IL-9, KS-2, LA-5, MD-7, MI-10, MO-2, NJ-2, NJ-9, NY-22, OH-7, OK-2, OK-5, TN-1, TN-4, TX-10, TX-15, TX-32 and WI-7.
- **8 districts with no cast.** Six are delegate seats with no floor vote (AS, DC, GU, MP, PR and VI at large, decision 0263). Two were vacant on the vote date (FL-20 and TX-23). The map said nothing about any of them.

Every district code matched a tile feature. Code formats, at-large codes and mid-decade redistricting were checked, and none of them left a district unmatched. The Senate map had no gap.

## Decision

- **Not voting is drawn in lines.** A single-group feature with an edge color (not voting in Party and vote) is filled with thin diagonal lines of its party color over paper. The pattern is shown at every zoom, in light and dark mode. The legend swatch uses the same lines. Split features keep the two-color hatch from decision 0305. The legend says "voted apart" only when a split is on the map.
- **Empty districts are named.** The route also returns the districts of the vote's plan that no cast is placed on, with a reason:
  - vacant, when no role covers the district on the vote date;
  - delegate, when only a non-voting role covers it;
  - no vote on record, when a voting member held it but has no cast.

  The note under the map lists them by code ("8 districts are not shaded: FL-20, TX-23 (vacant on the vote date); AS-AL, ... (delegates, who have no floor vote)."). This applies to every chamber except the U.S. Senate, which draws states, and to votes under the current plan only.
- **Index-bound.** The lookup reads the plan's districts by `districts_chamber_id_plan_year_code_key`, and the roles of only the districts with no cast by a new index, `person_roles_district` (rule 25). Without the index, production took 86 ms with bitmap scans over 25,000 House roles. With it, a local run with 26,000 roles took 3.4 ms by index scan.
- **Cache key.** The route's shared-cache key moves to `vote-map-2`, so no entry without the empty districts is read.

## Consequence

- On H.R. 4464 the unexplained dark districts go from 40 to none. The 8 districts with no cast stay unshaded, because no member voted there, and the note names each one.
- State chambers gain the same note. A state roll call with fewer casts than seats (an Ohio House vote has 86 casts for 99 seats) now lists its empty districts by code.
- Data gaps found here are not fixed by this decision: casts the matcher left unlinked, casts linked to a member of the other chamber, and seats with no Census shape (decision 0087).
