# K-77 Census population fixtures

Recorded once on 2026-11-23 from the live source (AGENTS.md rule 14). Tests never call a source.

| File | Source payload | What was kept |
| --- | --- | --- |
| `index.html` | `https://www2.census.gov/programs-surveys/decennial/2020/data/119th-congressional-district-summary-file/` | The whole directory listing. |
| `Washington.html` | The `Washington/` listing in that directory | The whole listing. |
| `wageo2020.cd19` | The geographic header in `Washington/wa2020.cd19.zip` (54 MB) | Eight lines, unchanged: the state, congressional districts 7 and 9, one district-by-county part (summary level 510), and Legislative Districts 14 and 34 in both chambers. The test zips it under its own name. |

The congressional districts and District 34 match the K-04 TIGER fixtures (`../k04/tiger/`).

## `pl/`: 2020 Census Redistricting Data (PL 94-171)

Recorded once on 2026-11-24 from the live source.

| File | Source payload | What was kept |
| --- | --- | --- |
| `pl/index.html` | `https://www2.census.gov/programs-surveys/decennial/2020/data/01-Redistricting_File--PL_94-171/` | The whole directory listing. |
| `pl/Washington.html` | The `Washington/` listing in that directory | The whole listing. |
| `pl/wageo2020.pl` | The geographic header in `Washington/wa2020.pl.zip` (35 MB zip, 104 MB header) | Thirteen lines, unchanged: the state record, one block group (summary level 150), nine populated blocks whose internal points fall in District 34 (six in WA-7, three in WA-9), one block with no people, and last one populated block in WA-9 outside District 34. |

The state record's POP100 is the real state total (7,705,281). The tests set it to the sum of the blocks they keep, because the parser checks that the blocks add up to the state.

## `popest/`: Census Bureau Vintage 2025 population estimates

Recorded once on 2026-11-24 from the live source. Each file keeps its header and the rows below, byte for byte (Latin-1).

| File | Source payload | What was kept |
| --- | --- | --- |
| `popest/co-est2025-alldata.csv` | `https://www2.census.gov/programs-surveys/popest/datasets/2020-2025/counties/totals/co-est2025-alldata.csv` (2.0 MB) | Eight rows: Washington (summary level 040) with Adams and King counties; Illinois with Cook and DuPage counties; Missouri with St. Louis city. |
| `popest/sub-est2025.csv` | `.../2020-2025/cities/totals/sub-est2025.csv` (7.1 MB) | Seventeen rows. Washington: the state, Seattle and Bellevue (162), Adams and King counties (050), their place parts (157), and their "Balance of" rows (157, place 99990). Connecticut: Hartford town (061) and Hartford city within it (071), in the Capitol Planning Region (county 110). Illinois: Chicago as an MCD (061) and its place part (071), each with a Cook County row and an empty DuPage County row. Missouri: one township (061), which makes it an MCD state, and St. Louis city's place part (157), which is in no MCD. |
| `popest/cc-est2025-agesex-72.csv` | `.../2020-2025/puerto-rico/asrh/cc-est2025-agesex-72.csv` (250 KB) | Two rows: Adjuntas Municipio, YEAR 1 (the April 1, 2020 base) and YEAR 7 (July 1, 2025). |

The trimmed county file keeps only a few counties of each state, so the tests set each state row to the sum of its counties, because the importer checks that the counties add up to the state. The real figures are a base of 7,707,519 and an estimate of 8,001,020.

## `rejected/`: the Census Bureau firewall page (K-92, decision 0109)

| File | Source payload | What was kept |
| --- | --- | --- |
| `rejected/request-rejected.html` | What `https://www2.census.gov/programs-surveys/decennial/2020/data/01-Redistricting_File--PL_94-171/` returned to the Azure worker server on the production `census-population` run: HTTP 200 and a 608-byte HTML page titled "Request Rejected". | Rebuilt, not copied. The production payload stays in production storage, which K-92 did not read. The file has the same shape as that page: the "Request Rejected" title, the "requested URL was rejected" line, and a support ID, which is zeroed here. It is 602 bytes. |

The tests put this page in place of a state zip and an estimates file. They check that the run logs each one as refused and fails when no state loads.
