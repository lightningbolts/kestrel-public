-- K-857, decision 0765. One current vector, independent of the shared-text pass.
create table ml.bill_embeddings (
  bill_id uuid primary key references core.bills on delete cascade,
  version_id uuid not null references core.bill_versions on delete cascade,
  model_version text not null,
  embedding halfvec(384) not null
);
create index bill_embeddings_cosine on ml.bill_embeddings using hnsw (embedding halfvec_cosine_ops);

create table ml.policy_matches (
  bill_id uuid not null references ml.bill_embeddings on delete cascade,
  related_bill_id uuid not null references ml.bill_embeddings on delete cascade,
  same_jurisdiction boolean not null,
  rank smallint not null check (rank between 1 and 10),
  similarity real not null check (similarity between 0.85 and 1),
  computed_at timestamptz not null default now(),
  primary key (bill_id, related_bill_id),
  check (bill_id <> related_bill_id)
);
create index policy_matches_reverse on ml.policy_matches (related_bill_id);

grant select, insert, update, delete on ml.bill_embeddings, ml.policy_matches to kestrel_ml;
grant select on ml.bill_embeddings, ml.policy_matches to kestrel_web;
grant usage on schema ml to kestrel_normalizer;
grant select (bill_id, version_id, model_version) on ml.bill_embeddings to kestrel_normalizer;
