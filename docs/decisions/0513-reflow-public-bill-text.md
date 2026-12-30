# 0513 The public bill text without the printer's line-end hyphens

- Date: 2026-12-04
- Task: K-455

## Context

K-452 (decisions 0508 to 0511, `apps/web/lib/text/reflow.ts`) took the printer's line-end hyphens out of the drafting page's text on read: "foreign assist-" / "ance" is stored as "assist-ance", and only the printed line table (`core.bill_version_line_maps`) says the hyphen ended a line. The public bill text page, the version comparison, and the bill text search passages still showed "Representa-tives". Those pages hang several things on character offsets of the stored text: each paragraph's anchor (`at-<offset>`, which a cited summary's line reference opens, K-72), the limit of 200,000 characters a page prints (decision 0056), and the worker's stored diff (`core.bill_version_diffs`), computed on the stored text, so a version reprinted with the line breaks elsewhere shows "Representa-tives" against "Representatives" as a change. The law-as-amended view (K-65) is not built yet, so there was nothing to change there.

## Decision

1. **Same rules, read side only.** Every public place that prints bill version text cleans it with K-452's rules (`sectionJoins`, `rejoinWithMap`), each section on its own body, so a section reads the same on the text page as on the drafting page. The stored rows never change (AGENTS.md rule 3); the worker's text, diffs, and search index are untouched.
2. **Read only the lines that matter.** The page already holds the section bodies, so it sends the offsets just after every hyphen in them, and the database unnests the version's line map and returns only the lines that end at one of them, each with the next line's start (`lib/data/reflowRead.ts`, `breakLines`). That is all `sectionJoins` reads of a line. A version with no hyphen reads no line row; one with no line map (read with no margin numbers, decision 0077) cleans nothing.
3. **Offsets stay in the stored text.** Cleaning only deletes characters, and each cleaned section keeps the offsets of the ones it removed. Paragraph anchors map back to the stored offset (`storedOffset`), so every existing link and cited summary still opens the right paragraph. The print limit and the "Kestrel shows the first N of M characters" count stay in stored characters; a cut at a stored paragraph break is the same break in the cleaned body, because a newline is never removed.
4. **Comparisons clean both sides.** `versionDiff` cleans the stored hunks: the earlier version's text (unchanged and removed) with the earlier version's rewrites, the later's (unchanged and added) with the later's. A change cleaning touched loses the text its removed and added sides share at the start and end (by the worker's tokens), so "assist-ance" against "assistance" is no change, and a change left with nothing removed or added is dropped. A change cleaning does not touch keeps the worker's segments exactly. The comparison's word counts, and the same step's counts in the list of versions, drop the words those changes counted; other steps keep their stored counts.
5. **Text not tied to one section.** A comparison's change or a search passage is not cut at a section, so its rewrites come from the sections of its version that hold one of its hyphenated words (one regular expression in the database; a passage looks only inside its window), and a rewrite is kept only when every such section agrees (`mergeJoins`): where one section keeps "low-income" and another would join it, the hyphen stays, the conservative side of reflow.ts.
6. **Search marks move with their characters.** A passage's match marks are taken out, the text cleaned, and each mark put back at its offset less the characters removed before it (`cleanMarked`), so a match after a removed hyphen still marks exactly its own word.

## Consequence

- Measured on the local database with a synthetic Congress-style version of 160,890 characters, 3,000 printed lines, and 300 broken words in 300 sections: the text read takes about 8 ms with cleaning (11 ms before each section was given only its own lines), against 1.3 ms for the stored section read alone; the cleaning itself is a few milliseconds of CPU. It runs only when the shared cache is filled (`sharedRead`), and the line rows read are 300 (one per hyphen), not 3,000.
- A comparison or a passage costs nothing extra unless it shows a hyphenated word; then one read of the matching sections and one of their line ends per version.
- Word counts of steps other than the one shown are the worker's, so they may still count a hyphen-only change until the worker cleans text itself.
- A workspace note saved on a change before this keeps its quote with the hyphen; it still matches its change by printed page and line, and falls to "elsewhere" only when it had no line.
