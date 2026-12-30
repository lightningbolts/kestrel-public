# 0460 A version whose host alone moved keeps its text

- Date: 2026-12-03
- Task: K-402. Builds on decisions 0014 (a primary takes over another source's rows), 0057 (a
  new URL under a stored version is a new document), 0106, 0230, 0312 and 0459 (Alabama reads
  ALISON on alaleg.gov).

## Context

ALISON moved its files from `alison.legislature.state.al.us` to `alaleg.gov` (decision 0459): the
same path on a new host. The first Alabama run on the new code (2026-12-03 08:22Z) read 265 bills
again, and `commit._write` saw each stored version's URL change. Under decision 0057 a new URL is
a new document, so it cleared each version's text, diffs and summaries, queued its text again, and
recorded 515 `version.added` events, every one false. About 7,200 more stored Alabama versions
still carried the old host, and each bill the next run touched would have done the same. A false
alert is the StatePulse mistake (AGENTS.md section 1).

## Decision

1. **One explicit table.** `kestrel_ingest/pipeline/host_moves.py` holds `HOST_MOVES`, old host
   to new host. Today it has one entry: `alison.legislature.state.al.us` -> `alaleg.gov`. A host
   counts as moved only when it is in the table: no guessing from paths, no fuzzy matching. A new
   move is a new line, with its decision.
2. **Same document.** `same_document(old_url, new_url)` is true only when the two URLs are equal
   after a moved host is replaced by its new host. Scheme, port, path, query and fragment must
   match exactly; the host is compared in lower case. `http` and `https` do not count as the same:
   Alabama's stored and new URLs are both `https`, and no real case needs more.
3. **Commit.** Wherever commit compares version URLs to decide a document is new or held, it
   compares them through the table:
   - `_match_versions` treats a moved-host URL as the same URL, so the row is found under its
     key or, when the key changed too, under its URL (decision 0057's rules keep their order);
   - when a stored version's URL changes and `same_document` holds, the row takes the new URL
     and the snapshot's other columns as before, but its text, diffs, summaries, summary lengths,
     detailed summaries, line maps and sections stay, no text job is queued, and no
     `version.added` is recorded, in any run kind;
   - the primary's take-over of another source's version at the same URL (decisions 0014, 0170,
     0188) also takes it over at its old-host URL, so a moved host never makes a second row;
   - a secondary's "the primary already lists this URL" check compares canonical URLs.
   The text index feed path (decision 0187) and the bill source's skip of a feed's document
   already compare `precedence.doc_name`, the file name on any host, so a moved host is already
   one document there; they are unchanged.
4. Any other URL change behaves exactly as before: a new path on the new host, or a host not in
   the table, is a new document (text cleared, a job queued, and `version.added` outside a
   backfill).

## Consequence

- The next Alabama run rewrites the old-host versions it reads onto alaleg.gov quietly: their
  text and summaries are kept, and nothing is announced.
- The 515 events already written stay as they are; this task changes no stored data.
- The Alabama adapter keeps its own `OLD_FILES` prefix for its history digests (decision 0459);
  it describes the same move, and the two must change together.
- K-396 (decision 0457, open at the time of writing) also edits the versions block of
  `commit.py` and compares documents by `precedence.doc_key`. Whichever lands second keeps both
  rules: `same_document` decides whether a stored row's own URL change is a new document.
