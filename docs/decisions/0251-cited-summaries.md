# 0251 Cited summaries in English and Spanish

## Context

Spec section 18 B11 (K-72) asks that every sentence of a summary link to the lines it comes from in the named version, that a sentence the checker cannot tie to the text be dropped before the summary is stored, and that a Spanish version be offered with the same citations. B11 never guesses, and it keeps the section 9 summary rules: cached per version and prompt version, labelled "Machine-written". Before K-72, `core.summaries` held one free-text body per version, style, compared version, and prompt version, with no line ranges and no language.

The spec does not say how a sentence is tied to its lines, what the checker accepts, how the citation is stored, or which summaries B11 covers.

## Decision

**Which summaries.** The plain summary of a version (style `plain`, the one the bill page and the text page show) is cited. The "what changed" note describes a diff between two versions, not one version's lines, so it stays uncited. The detailed summaries and summary lengths (K-54, K-61) are lists and short forms, not sentences of a summary, and stay as they are; citing them is later work if the owner wants it.

**How the model cites.** The summarize job (`kestrel_ingest.text.summarize`, a worker job from `ingest.jobs`, AGENTS.md rule 24) sends the version's text one line per row, each labelled `[n]`, and asks for JSON: each sentence with `first_line` and `last_line`. The lines are the printed lines of `core.bill_version_line_maps` when the version has a map, else the clean text's own non-blank lines. The new prompt version is `k72-v1` (`CITED_PROMPT_VERSION`); the "what changed" note keeps `k12-v1`.

**The checker** (`kestrel_ingest.text.cite`) never asks the model again and never guesses. It keeps a sentence only when:

- its first and last line are whole numbers inside the text, first before or equal to last, and at most 30 lines apart;
- every number in it (amounts, dates, section and RCW cites) appears in those lines, with thousands separators ignored; and
- at least half of its content words, and at least two, appear in those lines, compared by their first five letters so "landlords" matches "landlord". Common words that say nothing about a bill ("shall", "section", "state") do not count.

Every other sentence is dropped before the summary is stored.

**Spanish.** The kept English sentences go to the model once more, to be put into Spanish one for one. Each Spanish sentence keeps its English sentence's citation only when it carries the same numbers. English words cannot be checked against Spanish text, so the numbers are the check. With a different count of sentences nothing is kept, since no sentence can be matched to its citation.

**Storage.** `core.summaries` gains `language` (`en` or `es`), which joins the cache key (`summaries_cache_key`), and `cited`. A Spanish row must be cited. `core.summary_sentences` holds one row per kept sentence, in order: its body, its first and last line in the list the model saw, the printed page and line of each end (null without a printed map), and the character range of those lines in the clean text. A cited summary whose every sentence was dropped is still stored, with an empty body and no sentences, so the model is not asked again; its Spanish row is stored empty without a model call.

**Display.** The bill page and the text page show each kept sentence followed by a small line reference, "Sec. 2, lines 4–9" (design spec, "Cited summary"), which opens the text page at the paragraph that holds those lines (`#at-<offset>`) and marks it. A Spanish version sits behind "En español" beside the English sentences, with the same references in Spanish words. A cited summary with no kept sentence shows "Not available" with a link to the official text (B11). Every reader of `core.summaries` other than the summarize job reads English rows only, and the comparison synthesis (K-58) skips an empty cited summary.

## Consequence

- Every stored sentence of a cited summary is tied to lines of its version, and a reader can open those lines from the sentence.
- A new version costs one more small model call, for the Spanish sentences.
- Existing plain summaries (`k12-v1`) stay as they are and keep showing until their version gets a `k72-v1` summary; the page prefers the newest row. K-72 regenerates nothing. Re-summarizing current versions in production is the owner's call, through queued `summarize` jobs on the worker.
- The checker is a word and number test, not a meaning test: a sentence that uses the cited lines' words to say something they do not say can pass. It removes made-up numbers and sentences cited to the wrong lines, which are the failures a lobbyist would act on.
- Changing the checker's rules or either prompt means a new `CITED_PROMPT_VERSION`.
