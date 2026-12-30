# Maryland reprinted House tally sheets (K-356, decision 0427)

Recorded once on 2026-12-01 from `mgaleg.maryland.gov` through `PoliteClient` (robots.txt, 1
request per second, the Kestrel User-Agent). Tests read these files and never call the source
(rule 14).

| File | What |
| --- | --- |
| `2026RS/SB0323/details.html.gz` | SB 323's bill page (`/mgawebsite/Legislation/Details/sb0323?ys=2026RS`), with its full history. The tests serve it with every roll call link but House sheet 1050's turned to plain text, so the bill reads one sheet. |
| `2026RS/votes/house/1050.pdf.xz` | House sheet 1050 (SB 323, floor amendment 503923/1, rejected 38-89, 8 not voting, 6 absent). |
| `2026RS/votes/house/1049.pdf.xz` | House sheet 1049 (SB 323, the amendment before, 38-88). |
| `2026RS/votes/house/1400.pdf.xz` | House sheet 1400 (128-1, 8 not voting, 4 absent). |

Each of the three sheets is a reprint whose stamp pypdf hands over joined to the closing line:
`COPY - * Indicates Vote Change`. Before decision 0427 the parser took that line for one more
absent member, so the names did not add up and the roll call was stored with its counts only.
