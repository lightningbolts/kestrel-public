# 0680 Slow down and retry on 429 Too Many Requests

## Context

Decision 0677 (K-678) let state code hosts with no robots.txt Crawl-delay be read at 4 requests a
second. On 2026-12-09 Alaska's www.akleg.gov answered 429 Too Many Requests to 639 of 1,000
statute requests at that rate. `PoliteClient` had no 429 handling: each one came back to the
caller as a failure, the client kept its pace, and the run finished with most of the code missing.

## Decision

- On a 429, `PoliteClient` doubles that host's gap for the rest of the process (at least 1
  second, at most 60, and never under a Retry-After the host sent), waits (the Retry-After, or at
  least 10, 30, then 60 seconds), and asks again, up to three times. A Retry-After over 5 minutes,
  or a fourth 429, returns the 429 to the caller as before.
- www.akleg.gov leaves the fast list in decision 0677 and goes back to 1 request a second.
- A host that answers 429 to an approved fast rate comes off the list in the same way.

## Consequence

A host that says slow down gets slower at once, in every client and run, instead of failing a
run. A fast rate is safe to try: the worst case is a slower run, not a missing code.
