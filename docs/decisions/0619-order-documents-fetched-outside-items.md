# 0619 Order loaders fetch each document before its run item

## Context

The live getter (`backfill.loader.Loader.get`) commits each raw payload before any parsing
(AGENTS.md rule 3). Louisiana, Nevada, and New Mexico (K-570), and Michigan (K-566), read each new
order's own document for its signed date, and they called the getter inside `Run.item`. Its commit
ended the item's savepoint, so `release savepoint item` raised `savepoint "item" does not exist`
and the whole run failed. In production, all four adapters failed every run since they shipped,
and none stored an order. Their tests replayed recorded files through a getter that never commits,
so the tests passed.

## Decision

- `_prefetch` returns a row's stored signed date, or else its fetched document. The loaders call
  it before the row's `run.item`, and the item does only the parsing and the writes.
- A failed fetch is skipped as before: the getter logs why and the row is not stored.
- `tests/test_k590_orders_fetch_outside_item.py` replays the K-566 and K-570 files through a
  getter that fails when it is called inside an item.

## Consequence

A parse or write error still rolls back only its own order. A fetch's raw payload stays committed
even when the order's item rolls back, which is what rule 3 asks for.
