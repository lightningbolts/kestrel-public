# K-171 fixtures

Real files recorded once on 2026-11-27 (rule 14). Tests never call the live sources.

- `openstates/data/<state>/committees/*.yml`: committee files copied unchanged from the
  openstates/people archive (`https://codeload.github.com/openstates/people/tar.gz/refs/heads/main`).
  Alaska covers the House, the Senate, and one joint committee. Washington and `us` are there
  to show the importer skips them.
- `openstates/people/*.yml`: the Alaska legislators those committees name, from
  `data/ak/legislature/`.
- `congress/committees-current.yaml` and `congress/committee-membership-current.yaml`: whole
  committee blocks cut from the unitedstates/congress-legislators files, without editing:
  HSBU, HSII (with HSII06), HSRU, JSTX, SSAP (with SSAP02), and SSFI (with SSFI12).
