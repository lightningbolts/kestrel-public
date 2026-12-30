# 0744 Merge bounded floor vote pages across chambers

## Context

A New York page sorted 16,033 index rows across chambers and took 474 ms in production.

## Decision

For multiple chambers, take up to limit plus offset matching votes per chamber in floor order. Merge those rows in the same order and apply pagination once.

## Consequence

Any excluded vote already has enough votes ahead of it in its own chamber to fall beyond the page. The vote ID breaks time ties. Counts and single-chamber reads stay unchanged.
