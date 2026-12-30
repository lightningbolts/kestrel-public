# 0620 The U.S. Code links pass reads sections by version

## Context

After K-589, the statutes `links` pass on production failed after nine minutes with a statement
timeout (2 minutes) on its own batch select. The select walked `core.bill_version_sections` by
primary key and joined to `core.bills` to keep only U.S. sections. There are 2.79 million sections
and about 228,000 of them are U.S. sections. Wherever U.S. sections were sparse in id order, and
always after the last one, one batch of 500 scanned every state's sections in between.

## Decision

- The pass lists the live U.S. versions once, through the bills jurisdiction index: 46,824 ids in
  2 seconds on production.
- It reads their sections 50 versions at a time, in keyset batches of 500 on `(version_id,
  ordinal)`. The `bill_version_sections_version_id_ordinal_key` index serves each batch directly.
- The per-batch compare, delete, insert, and commit (decision 0615) are unchanged, in
  `_apply_us_batch`.

## Consequence

A batch costs the same wherever it falls, and no batch reads another jurisdiction's sections. A run
cut short still leaves every finished batch correct.
