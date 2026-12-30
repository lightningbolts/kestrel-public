# K-942 federal rules fixtures

Recorded once on 2026-12-22 from the live sources with the fixture User-Agent
`Kestrel/0.1 (+https://github.com/lightningbolts/kestrel)`, at 1 request per second. Tests never
call the sources (rule 14). `manifest.json` maps every fixture file to the exact URL it was read
from.

- `fr-2026-12-22.json`, `fr-2026-12-04.json`, `fr-2026-11-30.json`, `fr-2026-11-18.json`, and
  `fr-2026-11-13.json` are real `documents.json` responses for those publication dates with the
  fields the loader requests (`list_url(day, day)`): RULE, PRORULE, and NOTICE. The responses
  are trimmed to the fixture documents below (with `count` and `total_pages` adjusted to the
  trimmed results, as the K-938 listings are), except it also keeps two non-rule notices on
  2026-12-22 (`2026-26034`, `2026-26083`) to check that they are skipped:
  - 2026-12-22: proposed rule `2026-26074`, final rule `2026-26085`, final-rule correction
    `2026-26073`, proposed-rule correction/comment extension `2026-25981`, and docket-only
    proposed rule `2026-26084`;
  - 2026-12-04: proposed rule `2026-24660` (the first filing of RIN 3076-AA32);
  - 2026-11-30: multi-agency final rule `2026-24344` (four agencies, two Public Laws);
  - 2026-11-18: rule-related NOTICE `2026-23416` (comment-period extension);
  - 2026-11-13: proposed-rule withdrawal `2026-23123`.
- `fr-full-<document_number>.xml` are those documents' full-text XML from their
  `full_text_xml_url` (2026-26034 and 2026-26083 were also recorded but are skipped by the
  filter). The authority citations are in their `<AUTH>` elements (2026-24344 has U.S.C. and
  Pub. L. 111-24/111-203; 2026-25981 and withdrawal 2026-23123 have none).
- `cfr-root.json` is the full govinfo ECFR JSON root (49 title folders, checked 2026-12-22);
  `cfr-title-3.json` is Title 3's folder JSON and `cfr-title-3.xml` is the whole Title 3 XML
  (32 KB, 27 sections in four parts). The database tests trim the root to Title 3 so only its
  folder and XML are requested.
