# Connecticut General Assembly fixtures (K-146, decision 0173)

Recorded once on 2026-11-27, between 08:00 and 08:30 UTC, from `ftp.cga.ct.gov` with
`python -m kestrel_ingest.adapters.ct_cga.record <dir> 2026 <vote pdf names>`: one anonymous,
paced FTP login with the rule 13 contact address as the password. Tests read these files and never
call the server (rule 14).

| File | Source | Notes |
| --- | --- | --- |
| `bill_info.csv.gz` | `/pub/data/bill_info.csv` | Whole file, gzipped. 1,283 bills of the 2026 session. |
| `bill_history.csv.gz` | `/pub/data/bill_history.csv` | Whole file. 11,614 actions. |
| `committee.csv.gz` | `/pub/data/committee.csv` | Whole file. |
| `introducer.csv.gz` | `/pub/data/introducer.csv` | Whole file. |
| `LegislatorDatabase.csv.gz` | `/pub/data/LegislatorDatabase.csv` | Only the columns the parser reads (district, office, names, party). The CGA's file also carries each member's home address, phones and email; they are left out of the repo. |
| `stamps.json` | MDTM of each file | UTC, as the server answers. |
| `vote-h.txt.gz`, `vote-s.txt.gz` | NLST of `/2026/vote/{h,s}/pdf` | 341 House and 412 Senate roll call PDFs. |
| `tob-h.txt.gz`, `tob-s.txt.gz` | NLST of `/2026/tob/{h,s}/pdf` | Bill text PDFs, names only. |
| `votes/*.PDF.gz` | Eight roll call PDFs | SB 83 (House 1 and 2, Senate 1 and 4), HB 5467 (House 93, Senate 411), and the two House roll call 3 files (SJ 11 and SJ 18), which share a number. |

The database tests serve five of these bills: each CSV keeps its header and those bills' rows.
Their "before" files take HB 5467's rows dated May 6, 2026 or later out of `bill_history.csv` and
leave out Senate roll call 411; the CGA keeps no history of its files, so the pair is made from
this one recording.

## Fiscal note listings (K-478, decision 0530)

Recorded once on 2026-12-04 from the archbox:

- `fn.txt.gz`: NLST of `/2026/fn/pdf/`, as full paths. It holds the 1,208 files of 2025 (the CGA's
  2026 folder repeats the 2025 one), so it links no 2026 bill.
- `fn-2025.txt.gz`: the file names of the LIST of `/2025/fn/pdf/`, as full paths (1,208 notes on
  918 bills).
