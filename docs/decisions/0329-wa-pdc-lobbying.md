# 0329 Washington PDC lobbying open data

- Date: 2026-11-28
- Task: K-245

## Context

Spec section 18 part A puts lobbying next to each bill. `core.lobby_reports` and `core.lobby_bill_links` were in the schema with no writer, and `core.orgs` was empty. Spec section 2 lists the Washington Public Disclosure Commission (PDC) as a source. Its open data is on data.wa.gov (Socrata), free and keyless, so rule 1 holds. The owner approved PDC lobbying data as a source. Rule 11 covers testimony records only: PDC lobbyists and employers are registered and published by the PDC, and the schema comment on `lobbyist_name` already allows storing them.

The spec does not say how to read the PDC's datasets, how an L-2 report maps to rows, how a PDC employer becomes an org, or how a report's bill text becomes a bill link. This file records those choices.

## Decision

### The source

- **Host:** `https://data.wa.gov`. robots.txt sets `Crawl-delay: 1` and disallows only `/api/odata/` and `/browse` queries, so `/resource/` is allowed (rule 12). Reads go through `PoliteClient` (rule 13, 1 request per second per host).
- **Three datasets.** Each page is stored raw in R2 with its `ingest.raw_objects` row before it is parsed (rule 3).

  | Dataset | Contents | Rows (2026-11-28) | Page |
  | --- | --- | --- | --- |
  | `xhn7-64im` Lobbyist Employment Registrations (L-1) | lobbyist or firm, employer, year, months registered | 28,857 | 5,000 |
  | `biux-xiwe` Lobbyist Employers Summary (L-3) | each employer's annual compensation and expense totals | 17,157 | 5,000 |
  | `nuwx-ay5h` Lobbyist Reporting History, origins `L2` and `L2 AMENDED` | each monthly L-2 report, with the whole report as JSON in `report_data` | about 106,000 | 1,000 |

- **Not read:** `9nnw-c693` (the PDC's own sums of compensation and expenses by source, which the L-2 rows already give) and `bp5b-jrti` (individual agents). Contact details (addresses, phone numbers, emails) in any dataset are not stored.
- **Incremental reads.** Rows are read in `:id` order with `$where :updated_at >= <since>`. The cursor (`ingest.cursors`, adapter `wa-pdc`) holds the newest `:updated_at` seen per dataset, and the next run reads from that time less one hour. The first run has no cursor and reads every row as a backfill run. Socrata does not show deleted rows, so a row the PDC deletes stays stored. The PDC reset every `:updated_at` on 2026-11-17 (a full reload). A reload like that only makes the next run read everything again, and unchanged rows write nothing.
- **Errors.** A row that fails to parse is logged in the run and skipped. The cursor still moves past it, because the raw page is kept and can be replayed after a fix. A failed fetch or a non-200 status stops that dataset, and its cursor stays where it was.

### The L-2 formats

`report_data` comes in three formats, named by the row's `version`:

| Version | Months | Layout |
| --- | --- | --- |
| 2.0 | late 2024 on (and some refiled older months) | flat lists: `sources`, `compensation`, `sub_lobbyist_payments`, the expense lists, and `lobbying` lines (source, subjects, issues, who was lobbied, bill numbers) |
| 1.0 | 2016 to 2024 | Drupal fields: `field_compensation`, `field_sub_lobbyist_comp`, the expense fields, and `field_sub_mat` activity lines (`field_mat_of_prop` subjects, `field_legislative_agency`, `field_issue_or_bill_number`) |
| 0.9 | 2016 to 2019 legacy | totals per employer in `field_legacy_totals`, no activity lines; any itemized lines only detail those totals and are not added again |

- **A source id is a registration.** In every format, a funding source's id is the lobbyist's own id (own funds) or the number of the L-1 registration that names the employer: the L-1 row's `report_number`, stored as `core.lobby_employments.registration_id`. It is not the employer's id. A 1.0 report's `original_id` is an older registration number that the L-1 dataset does not carry, so it is not used. Every one of the 158 registrations the recorded fixture reports name is in the L-1 dataset.

### Rows and keys

- **`core.lobby_reports`**: one row per report month, lobbyist (filer), and funding source. The `source_key` is `pdc-l2:<filer>:<period start>:<source id>`. A row holds compensation, sub-lobbyist payments, total expenses, subjects, issues, who was lobbied, the bill numbers, and the bill text as written. The row's `employer_pdc_id` and `org_id` come from the registration it names. A report read before its registration takes them on a later run, when the registration has loaded.
- **Amendments.** An amended report replaces the values in place under the same keys. A row with `amended_by_report` set is skipped. A report never overwrites a row that a higher report id already holds. A source that an amendment no longer names gets `removed_at`. In the rare case of two reports for one filer and month, the newer report id wins.
- **`core.lobby_employments`** (new): one row per L-1 row (`<registration>-<year>`), with the lobbyist or firm, the employer, any contractor firm, and the months registered less exempt months.
- **`core.lobby_employer_years`** (new): one row per L-3 employer and year. It holds compensation, total expenses, and every L-3 money column as published, in `amounts`.
- **Change detection.** Each row's `content_hash` is SHA-256 of its parsed fields as canonical JSON. An unchanged hash writes nothing (rule 4). A row whose only change is its org link is relinked without moving `changed_at`.
- **No events.** Lobbying writes no `core.bill_events`, so no run alerts on history (rule 5).

### Orgs

Each PDC employer resolves to one `core.orgs` row, in this order:

1. The org whose `pdc_filer_id` is the employer's PDC id.
2. Otherwise, an org whose normalized name or alias equals the employer's normalized name. The PDC id is then set on that org if it has none.
3. Otherwise, a new org with the PDC id. If an org from another source (such as testimony) has a trigram similarity of 0.6 or more, the pair is also queued in `core.org_match_queue` (source `wa-pdc`) for review. A close name is never merged automatically.

A normalized name is the shared one in `kestrel_ingest/orgs.py` (decision 0324, the LD-2 job's), so a PDC employer and an LD-2 client with the same name land on one org: `core.orgs.normalized_name` is unique. Before it, the PDC adapter drops two PDC notes that never name a different organization: a "(contracted through ...)" note and a trailing "and its affiliates" or "and subsidiaries". Short forms (WA, Assn) are not spelled out, because the shared rule does not, and an org that both forms name is left to review or an alias.

### Bill links

- A report's bill numbers come from the 2.0 `bill_number` lists and the 1.0 `field_issue_or_bill_number`, where a bare number counts. They also come from issues and subjects when the text names a bill type ("SB 5796", "ESSB 5001", "House Bill 1110"), or when the text is nothing but two or more four-digit numbers ("5083, 1686 and 1881"). Only 1000 to 8999 count: House bills are 1000 to 4999 and Senate bills 5000 to 8999. A single bare number in free text ("2026") is not read as a bill.
- Rule 6: a Washington base number is unique within a biennium, and the written type (S, E, 2S) is a version label. So a number resolves to the bill with that base number in the biennium of the report's month, ignoring the written type: "SB1422" links to bill 1422.
- Every run rewrites `core.lobby_bill_links` (`via = 'report'`). It writes one link per org, bill, and month, and its evidence lists every report behind the link (source key, report id, URL). A link is written only when its evidence changed, and a Washington link no current report supports is dropped. Report links to other jurisdictions' bills (the federal LD-2 reports, K-246) are left to their own writer. The PDC-only columns on `core.lobby_reports` (`filer_pdc_id`, `registration_id`, `employer_pdc_id`, `report_id`, `source_url`, `content_hash`) are nullable and `changed_at` defaults to now(), so the LD-2 writer, which names only the table's original columns, keeps working. Every PDC row sets all of them. A bill stored after its report is linked on the next run.
- The run reports its link rates in its counts. These are the reports with an org, the bill references linked, and the references linked within the bienniums `core.bills` holds.

## Consequence

- PDC lobbying fills `core.lobby_reports`, `core.lobby_employments`, `core.lobby_employer_years`, `core.orgs`, and `core.lobby_bill_links` daily, from one cron entry (`infra/cron/crontab`, 12:33 UTC).
- A bill reference in a biennium Kestrel has not stored waits unlinked until that biennium's bills load.
- A deleted PDC row is not noticed. A full reread from no cursor would refresh the data but would not remove rows.
- Org review queue entries from `wa-pdc` need a reviewer, as testimony matches do.
