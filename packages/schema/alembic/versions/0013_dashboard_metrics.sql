-- Alembic revision 0013: more national map modes and dashboard metrics (K-59).
-- docs/decisions/0070-dashboard-metrics.md
-- The dashboard job rewrites these ml tables each hour, so wait for it as decision 0063 says.
-- The work itself is two catalog changes.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

alter table ml.dashboard_panels drop constraint dashboard_panels_panel_check;
alter table ml.dashboard_panels add constraint dashboard_panels_panel_check check (panel in (
  'makeup', 'pace', 'topics', 'sponsors', 'committees', 'unity', 'district_map', 'summary',
  'bottlenecks', 'passage_time', 'sponsor_success', 'bipartisan'));

alter table ml.dashboard_figures drop constraint dashboard_figures_measure_check;
alter table ml.dashboard_figures add constraint dashboard_figures_measure_check check (measure in (
  'seats', 'introduced', 'passed', 'bills', 'sponsored', 'unity', 'unity_votes',
  'enacted', 'enactment_rate', 'acted_7d', 'actions_per_week',
  'median_days', 'multi_sponsor', 'bipartisan_share', 'top_topic', 'share_change',
  'referred', 'reported', 'reported_share', 'waiting', 'passed_share'));
