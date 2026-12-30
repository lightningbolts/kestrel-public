# NELIS fixtures (K-135)

Recorded once on 2026-11-27 (UTC) from `www.leg.state.nv.us/App/NELIS/REL/83rd2025/` with

    python -m kestrel_ingest.adapters.nv_nelis.record tests/fixtures/nv_nelis 83rd2025 \
      AB1 AB6 AB44 AB100 AB250 SB2 SB10 SB300 AJR1 AR1 ACR1 SR1 SCR1 SJR1

through `PoliteClient` (robots.txt, 1 request per second, the rule 13 User-Agent). Nevada was
not in session, so these are the 2025 session's final pages; the live check waits for the 2027
session (February 2027).

`manifest.json` maps each URL to its gzipped body. `tree-assembly.json.gz` and
`tree-senate.json.gz` are both houses' full bill trees; the tests cut them down to the recorded
bills. The bills cover a law signed by the Governor (AB 1, AB 6, SB 10), a veto with a
reconsidered Senate vote (AB 44), a bill dead at a deadline (AB 100) and one with NELIS's
placeholder "No Vote Recorded" roll call (SB 2), amended bills with concurrence (AB 250,
SB 300), joint, concurrent and one-house resolutions (AJR 1, SJR 1, ACR 1, SCR 1, AR 1, SR 1),
and committee and member sponsors with co-sponsors.
