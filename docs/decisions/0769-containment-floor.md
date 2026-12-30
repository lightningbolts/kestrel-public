# 0769 Require more evidence for cross-state containment

- Date: 2026-12-14
- Task: K-859
- Builds on decision 0763 and technical spec section 9 (M3)

## Context

Of 165 production cross-state rows admitted by containment alone, most appeared
unrelated. A few generic phrases can account for much of a tiny bill. Even large
compacts can share boilerplate. The 737 cross-state rows with Jaccard at least
0.25 all had at least 60 shingles on each side.

“Same” counts equal signature values out of 126. Sizes are the two stored
shingle counts in `core.bill_minhash`.

| Pair | Same | Sizes | Verdict |
| --- | --- | --- | --- |
| LA HB 297 lease termination ↔ IL SB 3907 child care terminology | 10 | 11 / 94 | False |
| WY HB 10 explicit library materials ↔ LA SB 518 LSU public lands | ~11 | Small | False |
| IL HB 5487 law firm ownership ↔ LA HB 101 mottled duck state symbol | 23 | 37 / 10 | False |
| LA SB 380 crime district ↔ IL SB 3509 biomarker testing | 13 | 6 / 43 | False |
| WY HB 111 capital construction ↔ LA SB 331 waterways | 10 | 2 / 35 | False |
| MN HF 3635 teacher mobility compact ↔ AK SB 281 healthcare compacts | 16 | 4958 / 23733 | Likely false (compact boilerplate) |
| NH SB 606 ↔ MA S 3102 biomarker testing coverage | 21 | 817 / 169 | True |
| IA SF 2497 ↔ WV SB 949 assignment for benefit of creditors | 27 | 7202 / 2675 | True |
| NJ S 3648 / MT HB 25 EMS compact ↔ AK SB 281 / AK HB 352 healthcare compacts | 23, 29 | ~6000 / ~21000 | True |
| GA HR 1352 / KY SR 191 lineworker day ↔ AR resolution | 13–22 | 129–221 / 28 | True but tiny, acceptable to lose |

## Decision

For cross-state pairs below 0.25 Jaccard, require at least 100 shingles on
each side, at least 20 equal signature values and estimated containment of
at least 0.65. Apply both new floors in the candidate query. Keep Jaccard
qualification, ranking, the ten results per group and the signature version
unchanged.

## Consequence

Some short resolutions will lose genuine links. Existing signatures remain
usable. After deployment, find the owners of affected lists with this query.

```sql
select distinct bill_id
from core.related_bills
where not same_jurisdiction and similarity < 0.25;
```

Queue each returned bill through `queue_related_many(cur, bill_ids, notify=False)`.
A recheck compares even an unchanged signature and deletes outgoing rows absent
from the refreshed list. Reciprocal rows have their own bill IDs in the query.
