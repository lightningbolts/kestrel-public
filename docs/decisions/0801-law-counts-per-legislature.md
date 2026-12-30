# 0801 Law counts per legislature

## Context

Since December 17 the hourly dashboards job has hit the statement timeout while
counting all legislatures together. Every row in ml.law_counts stayed stale.

## Decision

Use one reference time for the windows in decisions 0622 and 0623. Upsert and
commit each jurisdiction independently. On failure roll back that transaction,
log the legislature and report its abbreviation in the job failures, then continue.

Use the existing jurisdiction and start-time index for hearings. Check coverage
separately so a legislature with only older hearings still reports zero. Sum each
testimony source by hearing item to avoid multiplying people. Count distinct cites
and bills in one join from live session bills to statute links by bill ID.

## Consequence

Readers can see different refresh times across legislatures. Each row remains
complete, and the next hourly run retries failed legislatures. No migration or
change to the role timeout is needed for this approach.

Measured on production on 2026-12-19 with `explain analyze`: Minnesota, the legislature with the most statute links (362,315), takes 11.2 seconds alone, almost all of it the code-changes count over 188,123 link rows. That is well inside the statement timeout, and each legislature is now its own statement.
