# 0880: Rules by cite prefix, and earlier vacuum of busy tables

**Context.** Every title and chapter page of a code asks for the rules resting on any law under it. The match was `like 'RCW 49.%'`, which a plain index cannot answer, so each of 30,000 requests read about 2,000 pages of `core.rule_statute_refs`, twice, and the table grows with every state's rules. Separately, `core.statute_nodes`, `bill_actions`, `bill_sponsors`, `bill_versions` and `related_bills` held 12% to 19% of rows no longer in use. Autovacuum waits for a fifth of a table to change, and every index read visits those rows.

**Decision.** The match is the byte range [X., X/), as decision 0693 did for bill links, on new `text_pattern_ops` indexes. The plain indexes stay. The five tables vacuum after a twentieth of their rows change, as `core.bills` does (decision 0498).

**Consequence.** The lookup reads what it returns. Vacuum runs about four times as often on these tables, with less to clear each time. The first run after the deploy clears what has built up, at autovacuum's usual slow pace.
