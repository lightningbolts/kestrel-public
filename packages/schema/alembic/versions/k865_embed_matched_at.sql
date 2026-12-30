-- K-865, decision 0775: track when each bill's vector was last matched so
-- --backfill-embed-only can automatically queue the matching pass once embed_bill
-- drains, without re-queuing bills that legitimately have zero matches.
alter table ml.bill_embeddings add column matched_at timestamptz;
create index bill_embeddings_unmatched on ml.bill_embeddings (bill_id)
  where matched_at is null;
