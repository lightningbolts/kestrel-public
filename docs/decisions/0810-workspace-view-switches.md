# 0810 Keep workspace pages on screen during view switches

- Date: 2026-12-20
- Task: K-909

## Context

On Insights, changing the map under “Your bills by district” changed the query and
Next.js showed the segment's loading.tsx. The document shrank from about 15,600 px
to 1,240 px. The browser clamped the scroll position before the new map arrived.
Turning off router scrolling cannot prevent that clamp. Decision 0656 covers full
reloads, while this happened during a client transition.

## Decision

Keep loading.tsx off workspace pages with in-place view switches and their ancestors.
Remove it from Insights (map, filters, segmented controls and attention pager) and
Home (FolderToolbar switches and filters, FolderBody pager). Both already have
SKELETON_ROUTES entries. PageLoading skips view switches and holds the old height
for slow links from other workspace pages (decisions 0068, 0201 and 0672).

Keep the three boundaries with no in-place view switch.

- Drafts lists drafts with links to individual drafts.
- Reports offers forms to save, run and delete reports. Its menus edit form fields.
- Settings uses ordinary links between tab pages and loads only the tab body
  (decision 0651). The role menu submits a membership change through ActionForm.

## Consequence

Home and Insights stay visible until the next view commits. Direct loads wait for
the page and need no script to reveal it. Neither removed boundary covered a page
that called notFound or redirected. Successful pages still answer 200, and no new
stream can flush a 200 before a missing record or redirect is resolved. The boundary
test checks the remaining subtrees for status changes and view switches.
