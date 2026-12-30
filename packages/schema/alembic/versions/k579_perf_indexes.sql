-- Missing hot-path indexes identified in docs/reviews/2026-12-05-performance-audit.md (PERF-06).

create index raw_objects_billstatus_xml on ingest.raw_objects (id)
  where source = 'govinfo-billstatus' and http_status = 200;

create index summaries_compare_to on core.summaries (compare_to_version_id)
  where compare_to_version_id is not null;

create index bill_topics_topic on core.bill_topics (topic_id, bill_id);

create index testimony_hearing_item on core.testimony (hearing_item_id);

create index lobby_bill_links_bill on core.lobby_bill_links (bill_id);

create index lda_filings_client_period on core.lda_filings (client_id, period_start);
