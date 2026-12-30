-- Alembic revision k16_workspace_insights: the workspace insights job (kestrel_ingest.insights,
-- K-16) reads ml.predictions for the "Biggest movers" panel. Read only; ml keeps one writer.
grant usage on schema ml to kestrel_ingest;
grant select on ml.predictions to kestrel_ingest;
