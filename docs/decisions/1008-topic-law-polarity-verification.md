# 1008. Topic-law polarity verification and retirement of l14

## Context

Under prompt version `l14`, AI-generated topic-law comparisons could invert statutory polarity on two-sided topics where some states prohibit an act while others require it or prohibit local restrictions on it. For example, on `immigration`, a one-sided plan offered `Full prohibition of sanctuary policies` without an answer for statewide non-cooperation laws; both Look 1 and Look 2 on `gemini-3.5-flash-lite` then placed Washington (`RCW 10.93.160`) and roughly a dozen other non-cooperation states under `Full prohibition of sanctuary policies`, directly contradicting the quoted statutory text shown on the page.

## Decision

1. Require `planPrompt` and `settlePrompt` (in topic-agnostic terms) to provide distinct answers for each statutory direction whenever states go in opposite directions on the same act, avoid double-negative answer labels, and state the concrete direction in `needs`.
2. Add an explicit direction/polarity check to `NOT_AN_ANSWER` (shared across Look 1, Look 2, and Look 3) forbidding models from matching a law to an answer whose direction is reversed even when both use prohibition wording.
3. Upgrade Look 2 (`checkPrompt` and `secondSaid`) from `says: "yes or no"` to `says: "yes, opposite, or other"`. Any answer marked `opposite` is omitted from Look 2's verdict (`answers`), so if Look 3 also rejects it the item settles cleanly as `"none"` rather than surfacing a misleading `"Possibly"` hint; `no` and `other` continue to mark the answer `unsaid` and route it to Look 3.
4. Bump `LAW_VERSION` to `l15` and exclude `l14` from `OLDER_LAW_VERSIONS` so any stored `l14` comparison with inverted polarity is retired immediately until re-compared under `l15`.

## Consequence

Stored `l14` comparisons (including `immigration`) are no longer displayed on public or workspace topic pages once deployed; readers can run a fresh comparison under `l15` with bidirectional plan rules and Look 2 polarity rejection. Existing `l13`, `l12`, and `l11` comparisons remain unaffected in `OLDER_LAW_VERSIONS`.
