# 0879: The law tree reads only the parts it draws

**Context.** A state's law page draws the first 700 parts of its code, two levels deep. The query read both levels whole, joined the bill counts, sorted, and then kept 700. Iowa lists 47,238 sections right under its chapters and Louisiana 42,142, so the first visit after a deploy took 6 to 9 seconds, and at the 5 second statement limit it answered with an error.

**Decision.** `statuteSubtree` walks the parents in order and stops once it has 700 parts of the last level. The last key it found is a cut: at least 700 parts sort at or before it, so nothing after it can be drawn. It then reads each parent's children only up to the cut, through `statute_nodes_children`. This holds even where a code's chapters and sections do not sort in tree order (Maryland, Nevada, New York). Ties sort by cite.

**Consequence.** The same rows, from an index and a few hundred table reads. Drawing more than 700 parts still costs what it draws.
