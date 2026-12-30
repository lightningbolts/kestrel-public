# 0546 Arizona's documents through the legservice service

- Date: 2026-12-05
- Task: K-496 (follow-up to decisions 0540 and 0545)

## Context

The owner asked that Arizona's bill text come through the Legislature's legservice service too, not from Open States' guesses at `legtext` paths. The WSDL offers `DocumentsByBillNum`, `DocumentsBySessionID`, `DocumentsFromDate` and their variants. The owner recorded `DocumentsByBillNum` for eight bills of the 57th Legislature's second session on 2026-12-04, along with `BillInfo` (`tests/fixtures/az_legservice`).

Three things were found in the recordings and in production (read-only, 2026-12-05):

1. **`BillInfo` already holds the document list.** `DocumentsByBillNum` is a log, one row per change (`Transaction_Type` A adds a document, U replaces it, D deletes it). Played in order, it leaves exactly `BillInfo`'s `DOC` children for all eight bills: same type, format, description and file. The adapter already calls `BillInfo` for every bill and stores it raw (rule 3).
2. **The document types** in the recordings are B (bill versions: introduced, engrossed, chaptered), A (adopted amendments: committee, floor and conference), P (proposed amendments), S (House summaries and Senate fact sheets) and F (fiscal notes, "FISCAL NOTE: Introduced", under `legtext/<leg>/<session>/fiscal/`). Arizona's fiscal notes are written by the Joint Legislative Budget Committee.
3. **The two sources write one file with different cases.** Open States stores every Arizona file as `https://www.azleg.gov/legtext/57leg/2r/bills/hb2001p.pdf`: 10,592 live version rows, all lower case, of which the text worker has read most. The service names the same file `legtext/57leg/2R/bills/hb2001p.pdf`. The commit's take-over (decision 0014) and its same-document test (decision 0460) compare URLs exactly, so a bill Open States wrote first would get a second copy of every version from the service, each a `version.added` alert and a second 120-second fetch. www.azleg.gov serves a file under any case of its path: the text worker read the lower-case paths although the Legislature's own pages link `2R`.

## Decision

1. **The adapter reads documents from `BillInfo`, with no fourth call per bill.** `DocumentsByBillNum` would give the same list at the cost of 2,000 more calls a session. `DocumentsFromDate` and `DocumentsBySessionID` are not read: the runner already reads a bill again when `BillsUpdated` lists it and at least every 30 minutes otherwise (`REREAD`), and an unrecorded answer would break rule 14. A follow-up may record them if a document is ever found to change without the bill being listed.
2. **Versions** are the type B documents, one per description, the PDF when there is one (unchanged from decision 0540). The text worker fetches exactly the files the service names.
3. **Case-insensitive paths.** `host_moves.CASELESS_PATHS` lists www.azleg.gov. On such a host, two URLs whose paths differ only in case are one document. The service's read takes over Open States' row for the same file: one row, its text kept, no event and no text job. Scheme, host, query and the rest of the URL must still match. No other host changes.
4. **Fiscal notes** are the type F documents, written as link-only rows of `core.fiscal_note_packages` (decision 0301's tier, as decision 0517 does for other states) under the new source `az-jlbc` (migration `k496_az_jlbc`). A note is keyed by session and file name without its format (`57th-2nd-regular/sb1216.docx`), so the PDF and HTML copies are one note, and links to the PDF. Its title is "Fiscal note: Introduced" (the source's words, not in capitals), it costs the version of the same name ("Introduced Version") when the bill lists one, and it is dated by the document's `Last_Updated`. No event, as for every link-only note.
5. **The bills already held** get their notes from the stored `BillInfo` answers: `python -m kestrel_ingest.fiscal.link_fill az-legservice` (no request; a backfill run; no events). The runner skips a bill whose payload has not changed, so without the fill those bills would wait for their next change.
6. **Amendments and summaries are not written yet.** No snapshot field carries amendments (`core.amendments` has no writer in the pipeline) or summaries. Types A, P and S are stored raw with every bill, so a later task can write them from the raw store without a new crawl.
7. **The files stay on www.azleg.gov at robots.txt's pace.** The Legislature's written grant covers only `/xml/legservice.asmx` (decision 0540). robots.txt allows `/legtext/` with a 120-second Crawl-delay, and the text worker fetches each file there, in the host's pacing slot (decision 0545). This change does not widen the grant in code. Fetching the files faster would need the Legislature's written OK for those paths.

## Consequence

- New bills get one row per version, and the text worker fetches each file once.
- The 57th Legislature's sessions stay as Open States wrote them. The runner follows only the current session, so their JLBC notes would need each bill's `BillInfo` read once (about 2,200 calls a session, roughly 40 minutes at one a second). That is a follow-up if the owner wants them.
- Testimony (`RequestToSpeak...`, `ForAgainstNeutral...`) is K-497 (decision 0547 is taken; it will take the next free number). It needs a recording of those operations first (rule 14).
