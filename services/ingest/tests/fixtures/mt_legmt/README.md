# Montana fixtures (api.legmt.gov)

Recorded once on 2026-11-27 (about 08:10 UTC) from the archbox with:

```
python -m kestrel_ingest.adapters.mt_legmt.record tests/fixtures/mt_legmt 2 1 3180 22 2043 61 2311 3140 5215
```

The recorder honored robots.txt (`Crawl-delay: 10`) and sent the Kestrel User-Agent. Every file is gzipped
and holds exactly what the API sent. Session 2 is the 2025 regular session (69th Legislature).
The 2027 session had only drafts on the recording day, so the fixtures come from the last
session (decision 0149, section 1, rule 7).

| File | Request |
| --- | --- |
| `sessions.json.gz` | `GET /legislators/v1/sessions` |
| `bill-types.json.gz` | `GET /bills/v1/billTypes` |
| `categories.json.gz` | `GET /bills/v1/billProgressCategories` |
| `legislators.json.gz` | `GET /legislators/v1/legislators` |
| `committees.json.gz` | `GET /committees/v1/standingCommittees` |
| `bills.json.gz` | `POST /bills/v1/bills/search` with `{"sessionIds": [2], "billIds": [...]}`: one page holding the eight bills |
| `votes-<id>.json.gz` | `GET /bills/v1/votes/findByBillId?billId=<id>` |
| `hearings-<id>.json.gz` | `GET /committees/v1/standingCommitteeMeetingBillHearings/findByBillId?billId=<id>` |
| `versions-<id>.json.gz` | `GET /docs/v1/documents/getBillVersions?legislatureOrdinal=69&sessionOrdinal=20251&billType=<type>&billNumber=<n>` |

The bills are:

| Id | Bill | Why |
| --- | --- | --- |
| 1 | HB 135 | Signed: hearings and roll calls in both chambers, and every version from introduced to enrolled |
| 3180 | HB 368 | Vetoed, then the veto overridden by mail poll after sine die |
| 22 | SB 239 | Vetoed |
| 2043 | HR 8 | A House resolution that died in committee; no roll calls (`votes-2043` is `[]`) |
| 61 | SB 158 | Failed on third reading |
| 2311 | HJ 32 | A joint resolution through both chambers |
| 3140 | SB 446 | A free conference committee, and a fourth version |
| 5215 | HB 570 | Withdrawn; no roll calls and no hearings (both files are `[]`) |

How the tests use them:

- `tests/fast/test_k141_mt_legmt_parse.py` parses each file.
- `tests/fast/test_k141_mt_legmt_db.py` answers the API's URLs from these files through
  `ReplayApi`, which is `fast.kit.ReplayHttp` plus `post()`. A search is answered by its URL
  (page size and page number) alone, and the body sent is kept so a test can check the filter.
- The "before" side of the change test and the smaller sweep pages are built in the test from
  these bytes.

No test calls the API (AGENTS.md rule 14).
