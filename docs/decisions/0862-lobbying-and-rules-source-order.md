# 0862 Which lobbying and rules sources to build, and in what order

## Context

Kestrel holds lobbying and agency rules for Washington and Congress. The owner wants as many other jurisdictions as possible, without straining a small database. Decision 0369 already approves any free source whose terms, `robots.txt` and the law allow our use.

## Decision

- `docs/lobbying-and-rules-sources.md` is the list of sources, checked by hand on 2026-12-22. Whoever builds a source reads its terms and `robots.txt` again first, and corrects the row.
- Build bulk files and open-data sets first, then published or site JSON, then page crawls, then PDFs.
- A source closed by its terms, its `robots.txt` or a bot wall is not built. The site names that reason for the jurisdiction. We never work around a block.
- A source licensed for non-commercial use only (Maryland's recent rules, North Carolina's rules, South Carolina's rules) waits for written permission.
- Every state uses the shared `core` lobbying and rules tables. There are no tables for one state.
- Very large sets are read as grouped totals at the source, or limited to recent sessions. Each load records its measured rows and bytes in its own decision before it runs in production.
- Rules adapters are built and tested for every usable source, but only the WAC, the Washington State Register, the CFR and the Federal Register are loaded in production, because full codes need a lot of storage (owner, 2026-12-22). The other adapters' schedule lines stay commented out.
- Lobbying is loaded for every jurisdiction with a usable source.

## Consequence

About half the jurisdictions have no usable lobbying source today, and 15 have no usable rules source. Their pages say so. Money is reported differently in each state, so it is never added or ranked across states.
