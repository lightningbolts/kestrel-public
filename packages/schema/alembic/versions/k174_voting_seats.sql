-- K-174, decision 0263: seats without a floor vote are shown apart from the chamber's seats.
alter table core.person_roles add column voting boolean not null default true;

-- The people importers set the column from then on (kestrel_ingest.backfill.roles.votes).
-- Current roles already stored: the House delegates and resident commissioner by district code,
-- and the Maine House's tribal representatives, the only Maine House roles with no district.
update core.person_roles r set voting = false
  from core.districts d
 where d.id = r.district_id and r.chamber_id = 'us-lower' and d.code ~ '^(AS|DC|GU|MP|PR|VI)-';
update core.person_roles set voting = false
 where chamber_id = 'me-lower' and district_id is null and end_date is null;

alter table ml.dashboard_figures drop constraint dashboard_figures_measure_check;
alter table ml.dashboard_figures add constraint dashboard_figures_measure_check check (measure in (
    'seats', 'delegates', 'introduced', 'passed', 'bills', 'sponsored', 'unity', 'unity_votes',
    'enacted', 'enactment_rate', 'acted_7d', 'actions_per_week',
    'median_days', 'multi_sponsor', 'bipartisan_share', 'top_topic', 'share_change',
    'referred', 'reported', 'reported_share', 'waiting', 'passed_share',
    'missed_rate', 'cosponsor_bipartisan', 'polsby_popper', 'residents_per_seat'));
