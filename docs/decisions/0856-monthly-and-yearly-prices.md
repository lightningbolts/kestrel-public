# 0856 Monthly and yearly prices, and an Enterprise plan by agreement

- Date: 2026-12-22
- Task: K-955
- Changes: decision 0468, which it replaces; spec section 11

## Context

Paid plans had one yearly price each, and Firm cost $5,000 a year for any number of seats. On
2026-12-21 the owner asked for monthly prices with a discount for paying yearly, round numbers,
prices no higher than established competitors charge, few plans, and separate terms for very large
firms so one flat price does not cap what they pay. On 2026-12-22 the owner asked for the updated
tiers to be built, and set Team at $100 a month or $1,000 a year and Firm at $300 a month or
$3,000 a year.

## Decision

| Plan | Monthly | Yearly | Seats |
| --- | --- | --- | --- |
| Public | $0 | $0 | 1 |
| Advocate | $25 | $250 | 1 |
| Team | $100 | $1,000 | Up to 10 |
| Firm | $300 | $3,000 | Up to 50 |
| Enterprise | By agreement | By agreement | 51 or more |

1. A year costs ten months. Every plan covers every legislature loaded and Congress.
2. Each paid plan has two Stripe prices, found by lookup key: `kestrel_<plan>_monthly` and
   `kestrel_<plan>_yearly`. The webhook still maps the old `kestrel_<plan>` keys and the
   `kestrel_plan` metadata, so an existing subscription keeps its price and its plan.
3. Firm holds 50 people. Migration 0040 gives `app.join_workspace_by_domain` the same limit.
4. Enterprise is not a new value of `plan`. It is Firm with a larger quantity on the Stripe
   subscription, which the webhook keeps in `app.billing.seats` and the seat limits read. The site
   prints no Enterprise price; it gives an address to write to.

## Consequence

The amounts charged live in Stripe, not in the code. Checkout for a plan works only after the owner
creates its two prices with these lookup keys. Until then the billing page says the plan cannot be
bought yet.
