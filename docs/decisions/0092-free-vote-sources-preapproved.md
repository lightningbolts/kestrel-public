# 0092. Free official vote sources are approved in advance

## Context

Open States lacks roll calls for several states (Arkansas has none after April 2023). Each state's own legislature site often publishes them for free. Rule 1 required the owner to approve every new source, which slowed down filling these gaps.

## Decision

The owner approves in advance any new source that meets all of these:

- It is the legislature's own official site or feed, or a feed from another body the legislature runs.
- It is free and needs no key, login or payment.
- Its data is accurate: the recorded fixtures match the chamber's own journal or totals, and the vote-sum test passes.
- It is close to real time: votes are posted within a day of being taken.
- It honors `robots.txt`, 1 request per second per host, and the rule 13 User-Agent (rules 12 to 14).

A source that fails any test still needs the owner's approval, as does any third-party aggregator. Each adapter still gets its own decision file naming the source.

## Consequence

Agents may add state vote adapters (Arkansas first, then Massachusetts and the other thin states) without asking, and report each in its pull request.
