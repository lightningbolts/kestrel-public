# Indiana committee meeting fixtures (K-547, decision 0597)

Recorded once with the production `INDIANA_API_KEY` on 2026-12-05. The key travels in the
`x-api-key` header only and is not in any file here.

- `meetings-2025.json.gz`: `GET https://api.iga.in.gov/2025/meetings` (401 meetings).
- `meetings-2026.json.gz`: `GET https://api.iga.in.gov/2026/meetings` (252 meetings).
- `meeting-0.json`: `GET https://api.iga.in.gov/2025/meetings/d6faa969-70f9-4c70-91a0-5d76bd588693`,
  an interim task force with a blank committee chamber and no bill agenda.
- `meeting-1.json`: `GET https://api.iga.in.gov/2025/meetings/91248192-f47e-4ed5-86e1-66877eab0520`,
  Senate Judiciary on 2025-01-08 with `starttime` null, `customstart` "Upon Adjournment of
  Session", and an agenda naming SB 0011, SB 0080, SB 0142 and SB 0143.

Tests never call the API (rule 14). They trim the session lists to the meetings a case needs
and replay the recorded bodies through `fast.kit.ReplayHttp`.
