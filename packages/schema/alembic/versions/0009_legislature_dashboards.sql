-- Alembic revision 0009: dashboards for every legislature and the national map figures (K-51).
-- docs/decisions/0061-legislature-dashboards.md
-- The dashboard job rewrites these ml tables each hour and the health job rewrites
-- ingest.adapter_health, so wait for their writers as decision 0063 says. The work itself is a
-- few catalog changes and one small index.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

alter table ml.dashboard_panels drop constraint dashboard_panels_panel_check;
alter table ml.dashboard_panels add constraint dashboard_panels_panel_check check (panel in (
  'makeup', 'pace', 'topics', 'sponsors', 'committees', 'unity', 'district_map', 'summary'));

alter table ml.dashboard_figures drop constraint dashboard_figures_measure_check;
alter table ml.dashboard_figures add constraint dashboard_figures_measure_check check (measure in (
  'seats', 'introduced', 'passed', 'bills', 'sponsored', 'unity', 'unity_votes',
  'enacted', 'enactment_rate', 'acted_7d', 'actions_per_week'));

-- The national map reads every legislature's summary panel in one query.
create index dashboard_panels_panel on ml.dashboard_panels (panel);

-- The summary panel marks a legislature "Not current" when a source is past its freshness target.
grant select on ingest.adapter_health to kestrel_ml;
