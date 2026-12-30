# K-04 fixtures

Recorded once on 2026-11-19 from the live sources (AGENTS.md rule 14). Tests never call a
source. Each file is a verbatim copy or a verbatim subset of one stored payload.

| Directory | Source payload | What was kept |
| --- | --- | --- |
| `billstatus/` | `https://www.govinfo.gov/bulkdata/BILLSTATUS/{congress}/{type}/BILLSTATUS-{congress}-{type}.zip` | Four member files, unchanged: 119 H.J.Res. 106 (enacted), 118 S.J.Res. 9 (vetoed, override failed), 119 H.Res. 991 (agreed simple resolution), 117 H.R. 9426 (died in committee). The test zips them into one payload. |
| `legislators/` | `https://unitedstates.github.io/congress-legislators/legislators-current.yaml` and `legislators-historical.yaml` | Whole entries for J000298, B001323, C000127, M001111 (current) and S000709 (historical, party change in 2009). |
| `people/` | `https://raw.githubusercontent.com/openstates/people/main/data/wa/legislature/<file>.yml` | Three whole files: the Legislative District 34 senator and representatives. |
| `tiger/` | `https://www2.census.gov/geo/tiger/TIGER2025/CD/tl_2025_53_cd119.zip`, `TIGER2026/SLDU/tl_2026_53_sldu.zip`, `TIGER2026/SLDL/tl_2026_53_sldl.zip` | The records for WA-7 and WA-9, and for Legislative District 34, rewritten with pyshp with the same fields and the original `.prj`. |
