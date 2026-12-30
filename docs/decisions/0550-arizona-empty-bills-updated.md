# 0550 Arizona: a BillsUpdated answer with no bill is an empty list

- Date: 2026-12-05
- Task: K-499 (fixes the K-488 parser, decision 0540)

## Context

Starting 2026-12-05 at 04:25 UTC, every production run of `az-legservice` ended `partial` with `ShapeChanged: BillsUpdated: records but no bill numbers`. A run that cannot read `BillsUpdated` falls back on the 30-minute re-read, so a bill change could reach Kestrel up to 30 minutes late.

All 13 `BillsUpdated` answers stored in that window were identical: 445 bytes, one SHA-256 (from `ingest.raw_objects`, read-only). Each was the SOAP envelope with an empty `<BILLS app="ALIS_XML_Bills" version="2.0" SessionID="131" xmlns="">` element, because no 2027 bill had changed since the day before. That is what you get by removing the `Bill` rows from the recorded `BillsUpdated-130.xml` and changing the SessionID: the result matches the stored answers' size and hash byte for byte.

`records()` counts any element with attributes as a record. The wrapper has attributes, so an empty answer read as one record with no bill number, which `bill_numbers` treats as a changed shape. The recorded fixtures always listed bills, so the tests never met an empty answer.

## Decision

1. `bill_numbers` ignores the listing's `BILLS` wrapper. A listing of no bill is an empty list; the run succeeds and reads nothing extra.
2. A listing with real rows that have no bill number still raises `ShapeChanged`, as before.
3. The empty answer is kept as the fixture `BillsUpdated-131-empty.xml`. It is built from the recording and checked by a test against the SHA-256 production stored. No new recording is needed, because it is byte for byte the service's answer (rule 14).

## Consequence

- Once this is deployed, quiet days give `succeeded` runs, and `BillsUpdated` keeps reaching listed changes within 5 minutes.
- `BillsBySessionID` uses the same wrapper and the same reader, so an empty session listing now reads as an empty list too. That is fine for a session with no bills yet. But a session's bills do not vanish, so an empty listing after a full one still fails the start and keeps the stored list, as before (`live.list_bills`).
