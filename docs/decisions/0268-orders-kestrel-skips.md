# 0268 Executive order rows Kestrel skips, and older Washington status wording

## Context

On 2026-11-27 both executive order adapters ended every run as `partial`. Decision 0071 did not cover these rows.

- The Federal Register list for executive orders also returns documents with no `executive_order_number`. Some are corrections (document numbers such as `C1-2016-26070`, which correct a published order). The others are presidential orders the Federal Register types as executive orders but never numbered, such as "Regarding the Acquisition of Musical.ly by ByteDance Ltd." (85 FR 51297). The parser logged each one as an error.
- The Washington Governor's table prints statuses decision 0071 did not list for older orders: "Superceded by 18-01" (the site's spelling), "Abolished by 78-06", "Amended by 84-22", "Modified by 74-03", "Supplemented by 74-14", "Corrected by 87-08", and combinations such as "Amended by 84-08, Superseded by 84-16 and Rescinded by 97-04". Five orders from 1963 to 1983 have an empty status cell. Each was logged as an error and not stored.

## Decision

- Kestrel stores numbered executive orders only. The federal parser skips a document with no order number: a correction when its document number starts with a letter, a digit and a hyphen, otherwise an unnumbered order. A skipped row is counted in the run (`skipped_correction`, `skipped_unnumbered`), not logged as an error.
- A Washington status cell keeps its words in `source_status`, and its status follows the strongest action it names:
  1. a cell starting "Active" is in effect ("Active - Supersedes 13-02" names the order it replaced);
  2. "rescinded" or "abolished" anywhere in the cell makes it rescinded;
  3. otherwise the first word maps as in decision 0071 (Expired, Superseded, Rescinded, Terminated);
  4. otherwise "superseded" or "superceded" anywhere makes it superseded;
  5. otherwise a cell starting "Amended", "Modified", "Supplemented" or "Corrected" is in effect, as a federal order's "Amended by" note is (decision 0071).
  Any other wording is still an error.
- A Washington row with an empty status cell is skipped and counted (`skipped_no_status`). Kestrel does not guess a status for it.

## Consequence

Both adapters' runs succeed when every row is read or skipped. About 40 older Washington orders now load with a status, and the five with no status stay out until the table gives one. Unnumbered federal orders such as the acquisition orders are not on Kestrel's order pages.
