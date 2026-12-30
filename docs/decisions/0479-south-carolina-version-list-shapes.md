# 0479 South Carolina's other version list shapes

- Date: 2026-12-03
- Task: K-421. Follows decision 0170 (the South Carolina fast adapter, rule 13: a page the parser cannot read raises `ShapeChanged`).

## Context

Since 2026-12-01 every `sc-statehouse` live run ends `partial`. Five bills of the 2025-2026 session fail on every run, so their versions never update: H 3969, H 5164 and H 5182 with "unexpected version list", and H 4025 and H 5126 with "a version list this parser cannot read". One backfill run on 2026-11-29 also stopped with "status activity report without a 'bills found' count".

The five bill pages were recorded once on 2026-12-03 (rule 14; robots.txt allows `/sess126_2025-2026/bills/`, 1 request a second, the Kestrel User-Agent). They show two version list shapes the K-133 fixtures did not:

1. **Relative links on the older layout** (H 3969, H 5164, H 5182, all enacted). The list is `<a href="../prever/3969_20250212.htm">2/12/2025</a><br>`, one line a version, closed by the next `<p>`, not by `</p>`. The K-133 parser read only absolute `https://www.scstatehouse.gov/.../prever/` links and took the list up to the next `</p>`, which on these pages is far down the bill text.
2. **The appropriations act's index** (H 4025, the 2025 act, and H 5126, the 2026 act). Under "VERSIONS OF THIS BILL" the page says "NOTE: THE FOLLOWING IS AN INDEX OF THE DOCUMENTS CONTAINING SECTIONS OF THE APPROPRIATIONS ACT ..." and names the act's parts as Word and PDF file names (`4025.docx`, `4025.1A.pdf`), which are not links. It lists no printed version.

## Decision

- The version list is read item by item after the heading: one link a version, each followed by `<br>`, ending at `</p>` or `<p>`. A link is either the absolute `prever` URL or `../prever/<n>_<YYYYMMDD>.htm`. A relative link is resolved against the bill page's own URL (`bill_page(body, base)`), so it gives the same absolute URL Open States stores. The key and date still come from the file name, as before (rules 3, 4, 6 and 8 are unchanged).
- The appropriations index is read as no printed version. As for any measure with no printed version listed (decision 0170, rule 5), the bill page is its one version.
- Anything else still raises `ShapeChanged`: a link that is not a `prever` page, text or a table where the list should be, an index of anything but the appropriations act, a `prever` link with no heading, and a relative link with no page URL to resolve it.
- **The missing "bills found" count stays an error.** Every recorded report has the count, including a range with no activity ("0 bills found.", decision 0170 and the 2026-12-01 to 12-02 reports recorded for this task). So a report without it is not a quiet day. The one failure was a backfill month report read on 2026-11-29 while the site was answering bill pages with HTTP 502, and the backfill read the same months cleanly on its next runs. It was most likely an error page served with HTTP 200, which must not be read as zero bills.

## Consequences

- The five bills' versions update again, and their runs stop ending `partial` for this reason.
- The two appropriations acts carry their bill page as their one version, labeled "Introduced", until the site lists printed versions for them. Versions this adapter stored earlier for them that the page no longer lists get `removed_at`, as for any version a source stops publishing.
- A report served without its count still fails the run, and the next run reads it again.
