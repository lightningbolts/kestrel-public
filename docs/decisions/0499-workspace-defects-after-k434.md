# 0499 Fix the workspace defects the owner found that K-434 left

- Date: 2026-12-03
- Task: K-441. Builds on decisions 0129 (domain joining), 0155 (recently viewed), 0481 (the
  not-found page's HTML) and 0492 (K-434, the workspace bar and frame).

## Context

On 2026-12-03 the owner reviewed the workspace in their own browser, signed in to the Click
Platforms workspace (Firm plan), after K-434. They found seven defects that K-434 did not fix:

1. After a long page scrolled, the folder tree scrolled away with it on a desktop. Only "Members
   and settings" stayed at the tree's top.
2. On `/w`, the new workspace form's Name field was a pill, but its Web address field was a
   rectangle with 4 px corners (K-198's `.input-group`).
3. Join by email domain showed the check box "Allow anyone with a verified @gmail.com email..."
   for a gmail.com admin. Below it, the page said gmail.com cannot be used.
4. The same block said "takes a seat on the Team plan" on a Firm workspace.
5. `/w/click-platforms/lists`, and any other path under a workspace with no page, showed the
   site's bare not-found page with no workspace bar or tree. Next.js sends a URL that matches no
   route to the root `app/not-found.tsx`. `app/w/[ws]/not-found.tsx` shows only for a
   `notFound()` thrown inside the workspace layout.
6. The workspace home's Share button showed "KC KC". Two members with the same initials looked
   the same, and the row did not guard against one person showing twice.
7. The "Pick up where you left off" cards showed a time alone, such as "1:20 PM PST".

## Decision

1. **The tree is sticky above the sheet width.** At 901 px and up, `.ws > .tree` is
   `position: sticky` at `top: var(--sticky-top)`, just under the bar (`--sticky-top` is the bar's height on workspace pages). It is one window tall
   (`calc(100vh - var(--sticky-top))`) and scrolls on its own (`overflow-y: auto`,
   `overscroll-behavior: contain`). A scroll box clips anything past its edge, so the workspace
   menu's drop-down now opens within the tree's width (`right: 0`). It used to reach 120 px past
   the tree's right edge. At 900 px and below, the sheet is unchanged.
2. **One field shape.** `.input-group` (only the `/w/` web address uses it) draws its prefix and
   its field as one pill: 22 px outer corners, the radius every text field has (design spec
   section 4). The prefix gets the field's 16 px left padding.
3. **A public mail domain shows only its sentence.** When the admin's domain is on the public
   mail list (`isPublicMailDomain`) and no domain is open, the section shows only the existing
   sentence "<domain> is a public email service and cannot be used here." There is no check box
   and no Save. The server action still refuses a public domain (decision 0129). If a domain is
   already open, the form stays, so an admin can turn it off.
4. **The plan name comes from `PLAN_NAMES`,** the source the page's plan line ("Firm plan. Your
   role: Owner.") uses. The help sentence's "the Team plan" becomes "the Firm plan" on a Firm
   workspace. `DOMAIN_COPY` keeps its words; only the plan name is swapped in, so there is no new
   copy.
5. **A catch-all page, `app/w/[ws]/[...missing]/page.tsx`,** calls `notFound()` for any path
   under a workspace that has no page of its own. The workspace layout runs first:
   - A non-member's `loadWorkspace` throws not found before anything from the workspace renders,
     so they get the same plain 404 as for any workspace they cannot see (rules 15 and 16).
   - For a member, the 0481 patch renders `app/w/[ws]/not-found.tsx` inside the workspace layout,
     with the bar and the tree, and the status stays 404.
   - The middleware still gates the path, so a request without a session gets 401, as the auth
     sweep checks.
6. **The share circles.**
   - They are deduplicated by member id, or by email when there is no id.
   - Each circle has the member's name as its tooltip (`title`), and the group keeps its
     "Shared with …" accessible name.
   - Each circle gets one of three neutral tones: the track, `--line-strong`, or ink with the
     raised color as text. The tone comes from a hash of the member id. A tone an earlier circle
     already has moves to the next free one, so the three circles shown never share a tone. There
     is no red or blue, which mean party (AGENTS.md section 8).
7. **Pick up where you left off** keeps the time alone for a bill opened today. A bill last opened
   before today shows the site's date-and-time format (`formatDateTime`, "Nov 30, 2026, 1:20 PM
   PST"), not the date alone.

## Consequence

- `test/k441-workspace-defects.test.tsx` covers 2, 6 and 7 and the CSS of 1.
- `test/k441-browser.test.tsx` opens the real `WorkspaceFrame` in headless Chrome, styled by the
  whole site stylesheet. At 1,280 px, after a 1,500 px scroll, it checks that the tree sits under
  the bar.
- `test/k441-pages.test.ts` serves the production build and signs in through a local stand-in
  for Click's Auth server. It checks 3, 4 and 5 on the real pages. `startNext` (k433-next.ts)
  takes extra run-time env for the stand-in.
- The 13 defect tests fail on main. The five non-member 404 checks pass on main too and guard
  against a regression.
- The K-434 page frame test skips a page that only calls `notFound()`, because it has no content
  of its own.
- On a desktop, a workspace name longer than the tree's width wraps inside the menu, where it
  used to overhang the view.
