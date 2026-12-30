# 0761 Wait out provider rate limits, and point every proposal turn to its card

## Context

The 44-turn harness on a Gemini key (2026-12-14) passed 33. Three long turns (17 to 21 steps) failed with "The model provider's rate limit was reached." A 429 got only two retries, after 1 s and 3 s, but a per-minute quota needs up to a minute. Two answers showed stage codes such as `in_second_chamber`: the model wrote them as code spans, which the plain-words pass leaves alone. Three action turns made a card, but the answer only named the bill, so the reader was not told that nothing changes until they confirm. The owner wants keyed models able to do complex, many-step work without limits.

## Decision

- **Rate limits:** a 429 is retried up to five times.
  - Each wait is what the provider asks for: the `Retry-After` header, or Gemini's `retryDelay`. It is capped at 60 s.
  - Without a hint, the waits are 2, 5, 10, 20 and 30 s.
  - A daily quota (`PerDay`) is not retried.
  - Server errors keep their two short retries.
  - A turn has 15 minutes, so the waits fit.
- **Stage codes:** a code span holding only a stage code is unwrapped, so it becomes the stage's plain label. Other code stays as written.
- **Proposals:** a turn that proposed changes ends with a line pointing to the card, unless the answer already says review or confirm. The line lives in `proposal-pointer-copy.ts`, marked for Neon.

## Consequence

Long turns on free keys slow down under a quota instead of failing. Answers never show stage codes, and an action turn always says how to finish it.
