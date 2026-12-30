create index statute_search_cite on core.statute_nodes (lower(cite) text_pattern_ops, jurisdiction_id)
  where removed_at is null;
create index statute_search_number on core.statute_nodes (lower(split_part(cite, ' ', -1)) text_pattern_ops, jurisdiction_id)
  where removed_at is null;
create index statute_search_heading on core.statute_nodes using gin (to_tsvector('simple', heading))
  where removed_at is null;
