# 0618 U.S. Code cite lists match atomically

## Context

After K-586 (decision 0615) made U.S. Code link extraction linear in the number of cites, the
statutes `links` pass still sat at full CPU on one 500-section batch for over an hour. On the
worker, one real 204 KB Congress section took 11 s in `links_in` and named a single cite.
`_SECTIONS_OF_TITLE` was the cause. A section number started with `\d+[0-9A-Za-z]*`, which can
split a run of digits many ways. Each list separator could also put its space in `,\s*` or in the
trailing `\s*`. So a long list of section numbers not followed by "of title" ("sections 101, 102,
… of the Act") made the engine retry every combination, exponential in the list's length.
A list of 20 numbers did not finish in two minutes.

## Decision

- `_SECTION_NUMBER` is `\d[0-9A-Za-z]*(?:-[0-9A-Za-z]+)*`. It matches the same strings, and a digit
  run splits only one way.
- `_NUMBER_LIST` is an atomic group (`(?>…)`, Python 3.11 and later). Once it has taken every
  number it can, the engine never retries it with fewer. A shorter list cannot reach "of title"
  where the longer one failed, so no match is lost.
- The parenthesized parts after the list (`(b)(2)`) are a possessive repeat for the same reason.
- `tests/test_k589_us_links_backtracking.py` holds a 400-number list without a title under one
  second, and checks that lists, ranges and hyphenated numbers still resolve.

## Consequence

The slow real section now takes 0.025 s with the same result. A links pass is bounded by the
volume of text, not by how its lists are worded.
