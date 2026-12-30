# K-338 fixtures

Real data, recorded once on 2026-12-01 (rule 14). Tests never call the live source.

- `../openstates/mi_k338_votes.json`: four Michigan bills and their seven roll calls from the
  2026-11 Open States dump (`https://data.openstates.org/postgres/monthly/2026-11-public.pgdump`),
  in the format `openstates.record_fixture` writes. The rows for these bills (actions, votes, vote
  counts, person votes, versions, version links, sponsorships), Michigan's jurisdiction and
  organizations, and its 2023-2024 and 2025-2026 sessions were restored from the dump into a
  scratch database and read with `record_fixture`'s queries. The bills are those of
  `ocd-vote/a3b8d6c3-...` (House, 2023-06-21: "Stone", "Coleman"),
  `ocd-vote/463f0493-...` (Senate, 2024-12-20: "7:56 a.m.", production's
  `ocd-vote/771d9ccc-...`), `ocd-vote/97ea4ef3-...` (Senate, 2025-05-20) and
  `ocd-vote/ac51ce31-...` (Senate, 2026-06-23), whose casts print several senators in one name.
- `mi_people.tar.gz`: openstates/people `data/mi/legislature/` and `data/mi/retired/`, copied
  unchanged from the repository archive on `main`
  (`https://codeload.github.com/openstates/people/tar.gz/refs/heads/main`) on 2026-12-01, under
  the archive's `people-main/` prefix. Lori Stone's and Kevin Coleman's files
  (`retired/Lori-Stone-9b708d84-...yml`, `retired/Kevin-Coleman-ddc4204e-...yml`) list each
  role with an end date and no start date. The data is CC0.
