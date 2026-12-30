# 0637 Pick former members' seats with a semi-join

## Context

In production, uncached pages of `/people?status=former` returned 500. The directory's former filter (decision 0498) read `ml.member_activity` through the row joined on `a.person_id = r.person_id` and then tested `a.listed_role_id = r.id`. The planner multiplied the two join conditions' selectivities, expected one row, and chose a nested loop that rescanned the chambers and jurisdictions for each of the 24,662 former members. EXPLAIN ANALYZE gave 3,025 ms for the count, and the page query repeats the same join.

## Decision

The former filter is `r.end_date is not null and r.id in (select fa.listed_role_id from ml.member_activity fa where not fa.current)`. The left join to `ml.member_activity` on `person_id` stays for the columns the page shows. A listed role belongs to its own member, so the rows are the same.

## Consequence

The count runs in 83 ms with hash joins. `status=all` uses the same clause and gets the same plan. `k440-same-results` keeps checking the rows against the reference query.
