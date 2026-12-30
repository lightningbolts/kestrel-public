# New Jersey fixtures (njleg.state.nj.us)

Recorded on 2026-11-25 from the archbox with `python -m kestrel_ingest.adapters.nj_njleg.record
<dir> A2025 S2025 A2026 S2026 -- A4071 S2260 A3318 S420 A4077`:

- `A2025.zip`, `S2025.zip`, `A2026.zip`, `S2026.zip`: the floor vote zips from
  `https://pub.njleg.gov/votes/`, exactly as served. They are compressed already, so they are not
  gzipped again. The 2025 zips also hold `A2025End.txt` and `S2025End.txt`, the 221st
  Legislature's last day (January 12, 2026).
- `totals-<bill>.json.gz`: the vote API's answer for five bills of the 222nd Legislature,
  `https://www.njleg.state.nj.us/api/billDetail/sessionVotes/<bill>/2026`, gzipped. A4071 has two
  roll calls on one motion in one day in each chamber; S420 has two reconsideration votes.

The runner tests serve the zips cut down to the bills they seed, keeping the files' own rows,
names, and order. Tests answer the site's URLs from these files and never call the site
(AGENTS.md rule 14).
