-- Alembic revision k943_connections_lobby_rules (K-943, decision 0844).

-- The connections explorer reads lobbying and rules only through indexes. Two reads had none:
-- the organizations whose federal LDA reports name a given agency (an agency's map), and agency
-- names typed into the explorer's picker.

-- One key for an agency name as LDA.gov writes it ("Environmental Protection Agency (EPA)") and
-- as the Federal Register loader stores it in core.agencies.normalized_name: lower case, a
-- trailing parenthetical dropped, punctuation read as a space, a leading "the" dropped, and runs
-- of space collapsed. Only an exact key links an organization to an agency.
create function core.agency_name_key(name text) returns text
  language sql immutable parallel safe strict
  return regexp_replace(
    btrim(regexp_replace(
      regexp_replace(lower(regexp_replace(name, '\s*\([^()]*\)\s*$', '')), '[^[:alnum:]_[:space:]]', ' ', 'g'),
      '\s+', ' ', 'g')),
    '^the ', '');

-- The federal agency keys in a lobby_org_summaries.agencies list ([{j, name, reports}]).
create function core.lobby_us_agency_keys(agencies jsonb) returns text[]
  language sql immutable parallel safe
  return array(
    select distinct core.agency_name_key(e->>'name')
      from jsonb_array_elements(case when jsonb_typeof(agencies) = 'array' then agencies else '[]'::jsonb end) e
     where e->>'j' = 'us' and e->>'name' is not null
     order by 1);

create index lobby_org_summaries_us_agencies on core.lobby_org_summaries
  using gin (core.lobby_us_agency_keys(agencies));

create index agencies_name_trgm on core.agencies using gin (name gin_trgm_ops);
-- Two letters match only the start of a name. A trigram index can't narrow those: " of" is in most
-- agency names, so it would return nearly every row.
create index agencies_name_prefix on core.agencies (lower(name) text_pattern_ops);
