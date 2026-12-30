# 0756 Keyed turns get headroom for strong models

## Context

On 2026-12-13 the owner asked that Kestrel's tooling not hold back stronger models on long, multi-step questions and actions. Three keyed-turn limits were sized for early small models:
- A 180-second turn clock (decision 0718), though the step budget had already grown from 20 to 500 (K-769).
- A 4,096-token output cap per provider call. A reasoning model's thinking counts against it.
- The failed-call guard built for the on-device model (K-797, K-805): it stopped all tool use after two failures in a row or one repeat of a failed call.

## Decision

- A keyed turn's clock is 15 minutes (`TURN_MS = 900_000`).
- A provider call may write 16,384 output tokens. The provider bills only what the call uses.
- A keyed turn stops calling tools after four failures in a row, or on the second repeat of a call that already failed. The first repeat gets the "already failed" result and the model may change course.
- The on-device loop keeps two and one, and its own budgets.
- Nothing else is lowered or removed. These still bound what one turn can read:
  - the 500 steps;
  - the per-minute tool rate and daily caps (decision 0718);
  - the query budget;
  - the handle caps.
- Proposals still need the reader's Confirm.

## Consequence

A long question on a strong model can run for up to 15 minutes and write long answers, and one missed id no longer ends its tool use. A runaway turn costs the reader more of their own provider budget, up to 15 minutes' worth. The Stop button still ends a turn at once.
