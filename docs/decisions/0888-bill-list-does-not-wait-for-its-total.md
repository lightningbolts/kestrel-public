# 0888: The bill list does not wait for its total

**Context.** `/bills` with a range of dates, or with a broad topic such as Education, took 5.5 s to show anything. The rows were ready in under a second. The page waited for the total, whose count read 22,000 pages of `core.bills`, ran into the 5 s statement ceiling, and was left out (K-647). Nothing was stored, so the next reader started the same count again.

**Decision.**
- `bills_count_by_date` holds the plain last-action date and the legislature of every listed bill, without appointments. A list chosen only by dates and legislatures is counted from it.
- Rows wait at most 0.6 s for their total. A slower one finishes after the page is sent and is stored for the next reader.
- A total that runs out of time is marked in the data cache, and is not counted again in that quarter of an hour.

**Consequence.** The first reader of a slow list sees "Bills 1 to 50." and later readers see "of N" once it is known. A list too large to count within the ceiling shows no total, as before, at the cost of one count each quarter of an hour. The index adds a few megabytes and one more entry to write when a bill's last action moves.
