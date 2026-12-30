# Arizona legservice fixtures (K-488, decision 0540)

Every file here is a real answer from `https://www.azleg.gov/xml/legservice.asmx`. The owner
recorded them on 2026-12-04 with `python -m kestrel_ingest.adapters.az_legservice.record`, for the
57th Legislature's second regular session (SessionID 130). They are response bodies only and hold
no credential.

- `BillInfo-130-<bill>.xml`, `StandingByBillNum-130-<bill>.xml`, `FloorActionsByBill-130-<bill>.xml`:
  as recorded, for HB 2001, HB 2003, HB 4161, HCR 2001, HR 2001, SB 1001, SB 1216 and SCM 1001.
- `DocumentsByBillNum-130-<bill>.xml`: as recorded, for the same eight bills (K-496, decision
  0546). The tests play each log (A adds, U replaces, D deletes) and check it ends as BillInfo's
  `DOC` list.
- `RequestToSpeakBySessionIDBillNum-130-<bill>.xml`: the Request to Speak sign-ins for the same
  eight bills, recorded 2026-12-04 on Kestrel-1 with `record --testimony` (K-497, decision 0548),
  **with every person taken out**: each `First_Name` is `Witness`, each `Last_name` a placeholder
  numbered per person within the file (`W0001`, ...), and each `Comment` is `(withheld)`. Every
  other attribute is as recorded. The repository holds no name from a testimony record (rule 11).
  The two `...FromDate` operations answered HTTP 504 and are not kept.
- `Sessions.xml`: as recorded.
- `BillsBySessionID-130-new.xml`: the recorded session listing (2,190 bills), trimmed to the eight
  bills. `BillsBySessionID-130.xml` is the same without HB 2003, for the newly listed bill test.
- `BillsUpdated-130.xml`: the recorded `BillsUpdated` (SessionID 130, UpdatedDate 2026-04-01; the
  service answered `04012026` the same), trimmed to the two of the eight bills it lists, HCR 2001
  and HR 2001.
- `BillsUpdated-131-empty.xml`: the answer when no bill changed (K-499, decision 0550). It is
  `BillsUpdated-130.xml` without its `Bill` rows and with SessionID 131, byte for byte the 13
  answers production stored on 2026-12-05 (same 445 bytes and SHA-256 in `ingest.raw_objects`).
- `*-HCR2001-before.xml` and `BillsUpdated-130-before.xml`: HCR 2001's recording **cut at
  2026-06-12T00:00**. Every `TRANSMIT_TO`, `DOC`, `TRAN` and dated field from that time on is
  removed, and HCR 2001's `LastUpdated` stamp is set to 2026-06-10, so the database tests see the
  bill as of June 11 and then as recorded.
- `legservice.wsdl` (the public `?WSDL`) and `fault-login.xml` (the answer to a made-up login), both
  from 2026-12-04.

The recorder also recorded `FloorVotesByBill`, `StandingVoteForBillNum`,
`AgendaBySessionIDFromDate` and `CalendarsFromDate`. The adapter does not read them yet, so they
are not kept here. Record them again when a follow-up writes roll calls or hints.
