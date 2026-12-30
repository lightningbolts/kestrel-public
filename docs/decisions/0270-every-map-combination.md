# 0270 Every map combination shows data or says why

## Context

The national map's Districts view offered only Party, Bills sponsored, Legislator score, and District shape. Recent activity, Legislative pace, Enactment rate, and Time to passage existed only by state. By state, several modes went blank without a stated reason. Bipartisan sponsorship was blank for states whose sponsors were not matched, or whose source lists only prime sponsors. Recent activity and Legislative pace said "fewer than 20 bills" when the stored count was zero.

## Decision

- The dashboard job writes, per district, the state map's bill measures (`maps.ACTIVITY_MEASURES`): `acted_7d`, `actions_per_week`, `enacted`, `enactment_rate`, and `median_days`. Each one counts the bills the district's current members sponsor as prime sponsor in the map's bill session, using the same definitions as the summary panel. They appear as the Recent activity, Legislative pace, Enactment rate, and Time to passage overlays.
- The 20-bill rule by district:
  - A count needs 20 bills behind the whole map.
  - The enactment rate needs 20 sponsored bills in the district.
  - The median needs 20 passed bills in the district.
- Switching between States and Districts carries the figure across (Bipartisan sponsorship becomes the bipartisan legislator score).
- Rising topic stays a state mode. One district has too few bills to compare topics, and the map says so.
- New reasons:
  - `no_passed_bills` (district activity measures).
  - `prime_only` (district bipartisan score; the source lists only prime sponsors).
- The summary panel's facts gain `reasons` for `bipartisan_share` and `median_days`: `sponsors_unlinked`, `prime_only`, `no_cosponsored_bills`, and `no_passed_bills`. The national map lists each blank state with its reason.
- A state whose Recent activity or Legislative pace count is 0 is called idle, not small. The map says how many states recorded no actions in the period, and the "fewer than 20 bills" note ignores them.

## Consequence

Every metric, view, scale, and jurisdiction combination is shaded or explained. `test/k182-map-combinations.test.ts` checks the grid, and `test_district_activity`, `test_summary_reasons`, and the audit dry run check the job. A state's blank still depends on its data: unmatched sponsors are fixed by the sponsor backfill, and stale actions by the state adapters.

## After review

- A missing enactment rate or passage median gets `no_sponsored_bills` when no current member on the map is prime sponsor of a bill this session; `no_passed_bills` stays for a map whose members have bills but none passed its first chamber. The audit uses the same order.
- A district alone without a rate or median, on a map that has them, says why in the district panel and in the district table's hover text (`districtReason`).
- A map whose only shaded values are 0 (every qualifying district at a 0% rate) draws them in one lightest step instead of leaving the map gray.
- Switching to Districts and back keeps the state mode, so Rising topic survives the trip; only a district figure the reader picks moves the state mode (`withOverlay`).
