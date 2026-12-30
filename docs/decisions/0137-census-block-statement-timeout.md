# 0137 The census block join may run up to 30 minutes

- Date: 2026-11-26
- Task: K-92 (district population)

## Context

The first production `census-population` load, run from the archbox on 2026-11-26 (run 2372), set population for 6,743 districts. It failed for California, Florida, New York and Texas with "canceling statement due to statement timeout". Those are the four largest states. For each of them, the spatial join in `districts/blocks.py` `apply_blocks`, which matches every census block to its district, runs longer than the production database role's default statement timeout.

## Decision

`apply_blocks` sets `statement_timeout` to 30 minutes with `set local`, so the longer limit lasts only until the end of the transaction that loads one state. The role's default stays as it is for everything else. `set local` is transaction-scoped, so it is safe on a pooled connection (rule 15).

## Consequence

- A rerun with `--state ca --state fl --state ny --state tx` loads the four missing states.
- A single state still can't hold the database for more than 30 minutes.
