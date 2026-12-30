# 0641 One all-sessions bill total

## Context

The audit (finding #3) and the owner found three bill totals: the home page's current-session count, `/bills`, and the Law hub. The home figure is labeled "this session". The other two both meant every stored session but came from different queries: the hub summed `ml.bill_counts`, which includes appointments and misses legislatures without a stored count, while `/bills` used `countBills` (decision 0624).

## Decision

The Law hub's "Bills tracked" figure is `countBills(client, {})`, the same function and filters as the unfiltered `/bills` list. The hub's enacted and jurisdiction counts still read `ml.bill_counts`.

## Consequence

`/law` and `/bills` always print the same all-sessions total, and the hub's figure links to a list that holds exactly that many bills. The count costs the same precomputed read `/bills` already makes, plus its appointment count.
