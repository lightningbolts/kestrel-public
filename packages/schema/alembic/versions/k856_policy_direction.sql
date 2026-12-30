-- Alembic revision k856_policy_direction (K-856, decision 0764).
set local lock_timeout = '15min';
set local statement_timeout = '20min';

-- One policy direction per bill and prompt, tied to its source summary (K-856, decision 0764).
create table core.policy_directions (
  bill_id uuid not null references core.bills on delete cascade,
  prompt_version text not null,
  version_id uuid not null,
  summary_prompt_version text not null,
  model text not null,
  topic text not null check (length(topic) between 1 and 80),
  object text not null check (length(object) between 1 and 120),
  direction text not null check (direction in ('expands', 'restricts', 'mixed', 'neutral')),
  confidence text not null check (confidence in ('high', 'medium', 'low')),
  basis text not null check (length(basis) between 1 and 400),
  created_at timestamptz not null default now(),
  primary key (bill_id, prompt_version),
  foreign key (version_id, summary_prompt_version)
    references core.detailed_summaries (version_id, prompt_version) on delete cascade
);
create index policy_directions_summary on core.policy_directions (version_id, summary_prompt_version);

-- Match schema.sql grant order (decision 0251).
revoke all on core.policy_directions from kestrel_normalizer, kestrel_ingest, kestrel_ml, kestrel_web;
grant select, insert, update, delete on core.policy_directions to kestrel_normalizer;
grant select on core.policy_directions to kestrel_ingest, kestrel_ml, kestrel_web;
