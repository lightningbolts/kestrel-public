# 0736 Store a large structural part's bills with the links

- Date: 2026-12-11
- Task: K-780
- Builds on: rule 4, rule 25, decisions 0641, 0686, 0690, 0693, 0694, 0720, 0721

## Context

A structural part's page counted its bills at request time. In production on 2026-12-11,
`/law/ca/CA-+Cal._Gov._Code` ran this count in 1.24 s on a quiet database:

```
count(distinct bill_id) over (links with ancestors @> array['Cal. Gov. Code'] union the cite-prefix arm)
```

That is 52,910 + 55,786 links for 5,119 distinct bills, hash-joined to every row of `core.bills`
(251,000). The web role's statement timeout is 2 s, so a cold load under load returned 500; one in
eleven did. Cal. Health & Safety Code (35,750 links), Mass. Gen. Laws pt. I (37,047) and Kan. Stat.
Ann. ch. 79 (26,997) are close behind. The list (newest action first, cursor, limit 200) reads the
same link set before it picks its page.

The stored tables that exist cannot give the same answer:

- `core.statute_activity` holds a distinct bill count per node and session. A bill belongs to one
  session, so summing the sessions would give the all-sessions and all-but-one totals, but the
  rollup counts removed bills and links under removed nodes, which the page leaves out, and it
  leaves out links to an unstored cite under the part's text prefix ("RCW 49.99.999" under
  "RCW 49"), which the page counts (decision 0690). Its totals differ from the page's in those
  cases. It also holds no bill ids, and the list needs them.
- `core.statute_code_bills` holds the bills of the whole code, not of a part. Decision 0721
  already reads it for a code's only root.

So the page needs a stored per-part bill list, as decision 0690 named for its follow-up.

## Decision

- **`core.statute_part_bills (jurisdiction_id, cite, bill_id)`**, primary key on all three, no
  foreign keys (decision 0686). One row per part and bill. Removed bills stay in, as in
  `core.statute_code_bills`; the page joins `core.bills` for `removed_at` and the session filters.
  Migration `k780_part_bills` creates the table and its grants only. It takes no lock on any
  existing table and fills nothing.
- **Only large parts are stored.** A part is a cite that at least 5,000 links name among their
  stored ancestors (`store.PART_BILLS_MIN_LINKS`). Below that, the page's live count reads at most
  5,000 ancestor links plus the cite's prefix range, about 60 ms at the rate Cal. Gov. Code
  measured (108,696 links in 1.24 s). A code's only live root is not stored, because the page reads
  it as the whole code (decision 0721).
- **The rows hold exactly what the page's live form reads.** For a filled code (decision 0720) the
  live form is the union of two arms, because the walked-subtree arm is empty once any link has
  ancestors: links that name the part among their ancestors, and links whose cite is the part's or
  extends it after a full stop or a space. `store.refresh_part_bills` writes the distinct bills of
  those same links. The prefix arm uses the page's byte ranges on `statute_bill_links_cite_prefix`;
  a cite with a LIKE metacharacter (`%`, `_`, `\`) keeps the LIKE form, as `leafLinks` does. Rows
  exist only when some link has ancestors, so a stored part is always in a filled code.
- **The loader writes them with the ancestors.** `refresh_links` calls `refresh_part_bills` right
  after `refresh_link_ancestors`, in the same transaction, on every path (Washington, the U.S. Code
  and each state). It is one statement per jurisdiction: it computes the wanted rows, deletes the
  stored rows not wanted, and inserts the wanted rows `on conflict do nothing`. A rebuild that
  changes nothing deletes and inserts nothing (rule 4). A part that falls under the threshold loses
  its rows, and its page reads its links live, which is right for any part. Its counts are not
  added to the run counts, like the ancestors'.
- **The page decides once per statement, as `filled` does.** For a walking node, `statuteBills`
  adds `stored as (select exists (... statute_part_bills where jurisdiction_id = $1 and cite = $2))`,
  one probe of the primary key. The count is `case when stored then <count of stored rows joined
  to core.bills> else <the live count> end`; the uncorrelated subqueries are init plans, and only
  the branch taken runs. The list has two picks behind one-time filters: a stored part picks its
  page from its rows joined to `core.bills`, with the same filters, cursor (`billAfter`), order and
  limit, then reads only those bills' links that name the part (ancestors or prefix), through
  `statute_bill_links_bill`; an unstored part picks from the live links exactly as before. Both
  statements still start with the recursive `subtree` CTE, whose anchor keeps its own `filled`
  filter. A leaf, a removed node, the whole code and a code's only root are unchanged.
- **Until the first rebuild after deploy, nothing changes.** The table is empty, every part reads
  its links live, and every page shows what it shows today (the Cal. Gov. Code page included).

### Size

The table is bounded by the threshold. A link names at most one part at each depth of the tree, so
the stored parts at one depth together hold at most as many links as the jurisdiction has, and
there are at most `links / 5,000` of them; a part's rows are its distinct bills, at most its links.
So a jurisdiction stores at most `depth x links` rows, and in practice about `depth x` its code's
bills times the few parts at each depth a bill touches. California (275,000 links, 161,750 nodes)
has at most 55 stored parts per depth; the U.S. Code's 54 titles and their chapters the same order.
Without the threshold, every node with a link below it would be stored, which for the 2.4 million
links and up to ten ancestor levels is the tens of millions of rows the task rules out.

These bounds are derived, not measured: K-780 has no production access. Before or after merge,
run this read-only query (one jurisdiction at a time, `$1` = `ca`, then `us`) to record the real
count beside this decision:

```sql
with parts as (
  select a.cite from core.statute_bill_links l cross join lateral unnest(l.ancestors) a(cite)
   where l.jurisdiction_id = $1 group by a.cite having count(*) >= 5000)
select (select count(*) from parts) as parts,
       (select count(*) from (
          select distinct a.cite, l.bill_id
            from core.statute_bill_links l cross join lateral unnest(l.ancestors) a(cite)
           where l.jurisdiction_id = $1 and a.cite in (select cite from parts)) x) as rows;
```

(The prefix arm adds the few bills whose links name only an unstored cite under the part.)

## Consequence

- Cal. Gov. Code's count reads its 5,119 rows and their bills by primary key instead of 108,696
  links and a hash join to all of `core.bills`, and its page picks its 200 bills from the same
  5,119 rows. The work now scales with the part's bills, not its links, about twenty times less
  for this part. That is still one `core.bills` lookup per stored bill in each statement; K-714
  measured 10,065 such reads at about 1 s cold, so a part with about 5,000 bills is about half of
  that. A part with many more bills than that would need the newest-first walk of decision 0694,
  which reads few bills only when the part holds most of its state's bills.
- `apps/web/test/k780-part-bill-counts.test.tsx` checks that a part whose sections its cite does
  not text-prefix returns the same rows and `total` with and without stored rows, for all sessions,
  one session and one session excluded, across cursor pages, and that a stored part reads its rows.
  `services/ingest/tests/test_k780_part_bills.py` checks the writes, the threshold, a link that
  goes, and that a second rebuild writes nothing.
- Between a links batch's commit and the end of that jurisdiction's rebuild, a stored part's
  count follows the stored rows, as a filled part's follows its stored ancestors (decision 0720).
  The rebuild's last statement brings them in line in one transaction.
- Every links rebuild now runs one more set-based statement per jurisdiction: one pass over the
  jurisdiction's links' ancestors, plus an index range per stored part. No page pays it.
- A part that is large only through its text prefix (links to unstored cites, which carry no
  ancestors) is not counted toward the threshold and keeps the live read.

### Production run after deploy

Run `python -m kestrel_ingest.statutes links` once after the deploy (or wait for the daily
`statutes links` step). It rebuilds each jurisdiction's links and, with them, the stored part
bills. Until it reaches a jurisdiction, that jurisdiction's parts read their links as they do
today.
