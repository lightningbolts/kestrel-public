# 0468 The Firm plan's price is $5,000 a year

- Date: 2026-12-03
- Task: K-410
- Replaced by: decision 0856

## Context

Spec section 11 listed the Firm plan at $4,000 per year as a price to test. On 2026-12-03 the owner set it to $5,000 a year.

## Decision

1. Spec section 11, the public for-organizations page and `PLAN_OFFERS` in `apps/web/lib/billing/plans.ts` say $5,000.
2. The amount charged is not in the code. Decision 0013 finds each plan's Stripe price by its lookup key (`kestrel_firm`), so the change takes effect in Stripe only when a new $5,000 yearly price is created on the Firm product and the `kestrel_firm` lookup key is moved to it (`transfer_lookup_key`). That is the owner's step in the Stripe dashboard. Existing subscriptions keep their price; the webhook still maps them to Firm through the price or product metadata (decision 0013).

## Consequence

Until the Stripe price moves, a new Firm checkout charges the old Stripe price while the site says $5,000.
