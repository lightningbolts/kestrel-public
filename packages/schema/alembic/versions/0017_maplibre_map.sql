-- Alembic revision 0017: the MapLibre map's figures (K-27). docs/decisions/0082-maplibre-map.md
-- The dashboard job rewrites these ml tables each hour, so wait for it as decision 0063 says.
set local lock_timeout = '15min';
set local statement_timeout = '20min';

alter table ml.dashboard_figures drop constraint dashboard_figures_measure_check;
alter table ml.dashboard_figures add constraint dashboard_figures_measure_check check (measure in (
  'seats', 'introduced', 'passed', 'bills', 'sponsored', 'unity', 'unity_votes',
  'enacted', 'enactment_rate', 'acted_7d', 'actions_per_week',
  'median_days', 'multi_sponsor', 'bipartisan_share', 'top_topic', 'share_change',
  'referred', 'reported', 'reported_share', 'waiting', 'passed_share',
  'missed_rate', 'cosponsor_bipartisan', 'polsby_popper', 'residents_per_seat'));

-- The map draws districts from PMTiles, so the SVG outlines and their viewBox go.
alter table ml.district_maps drop column width, drop column height,
  add column bbox double precision[] not null default '{}';
alter table ml.district_shapes drop column path, drop column bills_figure_id,
  add column bbox double precision[] not null default '{}',
  add column figures jsonb not null default '{}';
