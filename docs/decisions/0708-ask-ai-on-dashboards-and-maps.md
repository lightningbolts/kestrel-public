# 0708 Ask AI on dashboards, the time slider's weeks, and district maps

## Context

K-725 (decision 0702) defined dashboard, trend, and district-map subjects and their facts; K-726
built the facts builders; K-727 (decision 0706) mounted the panel on people, committees, and roll
calls. The dashboards index, one legislature's dashboard, the map's time slider, and a district map
are the next pages the owner-approved plan names. Each already has the data the panel needs when it
renders, so none of them may read anything new for AI (rule 25).

The dashboards page has several precomputed panels. "Explain one panel" needs a way to say which
one, and a district map's side panel names one district. The map's own loading is progressive by
design (decision 0655), and its time slider counts whole stored weeks; asking about the chosen
range must not change either.

## Decision

**Mounts.** `AskAiSection` mounts on:

- `/dashboards`, as the `dashboard:national` subject, with the newest legislature `computedAt`
  from `legislatures()` (the page's "Counted" time), not a national row's own time.
- `/dashboards/[scope]`, as `dashboard:<scope>[.<bill type>]`, with the newest panel time. The
  page's non-null panels except `district_map` are the subject's parts, each with its own computed
  time; the district map stays in the page's as-of but is not offered as a panel it does not draw.
- `/dashboards/districts/[map]`, as `district_map:<map>`, with the district-map panel's time.
- The map's side panel, through one same-page event, described below.

Every mount is the same fixed-height reserve (decision 0682) and passes an `asOf`; a page render
still reads nothing for AI and loads the panel chunk only in the browser.

**Parts.** A `SubjectMount` may carry `parts`: `{value, label, asOf}` for each part a part task can
name. `subjectAtPart()` appends the chosen part to the base id (`wa.bills/makeup`,
`wa-lower/<district uuid>`), and `subjectPartAsOf()` uses that part's own time so an older panel's
answer is not called stale by a newer sibling. The task registry already marks `dashboard_panel`
and `map_district` as part tasks; `subjectTasks()` offers a part task only when the mount names a
part or lists parts. The panel adds a part picker only while a part task is chosen; the five fixed
picker fields and the reserve heights do not change, except that a page whose address names the
part task reserves a sixth field so the chunk does not shift the layout when it arrives. The
chosen part is kept in the address as `?ai_part=<part>` beside the existing `?ai=` value. `ai_part`
is its own parameter, never `panel`, which is the site-wide side panel's address (decision 0042);
it is written only for a mount that lists parts, so a person, committee, vote, or bill address is
unchanged, and a district page keeps the district in its subject id rather than the address.

**The slider's weeks.** When the map is in a ranged mode with a state selected, its side panel
offers "Ask AI about these weeks". It opens `trend:<scope>[.<bill type>]@<from Monday>..<to
Monday>`, the whole weeks the slider counts, in the page's Ask AI section. A trend is one
legislature's weeks, so the link is in the chosen state's panel. Its as-of is that legislature's
own count time (`series.states[abbr].computedAt`), not the newest time across every legislature in
the series: each state is refreshed on its own (decision 0689), so the series-wide time would make
a quiet state's fresh answer look stale at once. It is a page section, never an overlay on the map.

**A chosen district.** A district's side panel offers "Ask AI about this district". It sends
`district_map:<map>/<district id>` to the panel already on the page and scrolls to it. The map, its
view, and its legend do not move. The event is `kestrel:ask-ai-subject`; only a page that passed a
subject listens, so a bill panel ignores it.

**What stays.** The map's loading and its layer batches (decision 0655) are untouched. No request
starts until the panel is within 400 px of the viewport (decision 0682). The bill registry,
`PRESET_VERSION`, prompt text, and cache keys are untouched, and no schema changes: the parts live in
the browser.

**The district map's as-of.** The page shows a district map's `district_map` panel time, but
K-726's builder dated a map's facts by `ml.district_maps.computed_at`, which moves only when the
outlines are rebuilt (at most every 20 hours). A fresh answer would then be older than its own page
and show the stale line at once. `MAP_SQL` now reads the map's panel time on the panel's primary
key (`coalesce(p.computed_at, m.computed_at)`), so a page and its answer agree, and a missing panel
row falls back to the map row. It is still one statement and one row, plus one primary-key row.

**Copy.** "Ask AI about these weeks", "Ask AI about this district", and the part picker's label are
short placeholders marked `// COPY: Neon`; Neon writes the final words later.

## Consequence

- The dashboards, the slider's weeks, and a chosen district can all be explained by the panel
  already on the page, with no page-view facts read and no extra server work.
- Choosing a part switches the panel's answers in place without remounting it; a map event that
  changes the whole subject (a chosen district, a slider range) remounts the panel about the new
  subject. Either way the map keeps its own state. The panel's outer key leaves the page's as-of
  out, so a LiveSync refresh does not remount a running answer.
- First-load script grows only by the small mount helpers; the panel remains a lazy chunk.
