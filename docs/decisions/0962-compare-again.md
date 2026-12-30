# 0962 An older comparison stays until its replacement is ready

- **Task:** K-1184
- **Date:** 2026-12-26
- **Changes:** decisions 0960 and 0961, which kept `LAW_VERSION` at `l2`.

## Context

Decision 0961 kept stored comparisons valid so that nobody paid for one twice. That left them stuck: "energy" was compared just before the change, so it asks how strict each state is, on questions too narrow for the topic, with no way to do it over. The owner asked for a button, with the old result kept until the new one is ready.

## Decision

- `LAW_VERSION` is `l3`. A new comparison is stored beside the older one under its own version, which the tables already allow. Nothing stored is changed or deleted.
- The page and the assistant show the newer one once it has read every state the older one did and Kestrel still holds. Until then they show the older one, and the page offers "Compare again", or "Finish comparing" when a new one was begun.
- Only the version just before is shown this way.

## Consequence

A reader chooses whether to pay for a new comparison. One state that cannot be read holds the new one back until it is tried again.
