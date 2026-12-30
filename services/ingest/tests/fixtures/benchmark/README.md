# Recorded benchmark inputs

- `house.xml` is the decompressed House Clerk recording in
  [us_house_floor](../us_house_floor/README.md) for November 18, 2026.
- `wa.xml` retains the first two LegislativeStatus entries from
  `../wa_wslws/live/status-changes-2026-02-11.xml`, with LF line endings and the
  closing root tag. Both versions describe the same action on HB 1104.

Tests also read the original Washington introduction list and the K-07 Senate
vote menu and GovInfo feed directly. The K-760 synthetic RSS pair exercises replay.
