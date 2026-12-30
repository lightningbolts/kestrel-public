# 0657 A toggle never reloads the page

- Date: 2026-12-08
- Task: K-645. Builds on decision 0656 (K-644, keep the place after a full load), decision 0463 (view switches keep the scroll position), and decision 0067 (controls work without scripts).

## Context

A toggle (a segmented choice, a pager link, a menu that changes the view, or any link or GET form
marked `data-keep-scroll`) changes only the content under it. Once React has hydrated the page, the
router handles it in place. The owner still saw toggles reload the whole page, for example on
`/dashboards/districts/wa-lower`. That happens in two cases, both Next.js fallbacks:

1. **Before hydration.** A toggle is the server's plain `<a href>` or form until React hydrates, so a
   click in that window is a full page load. On a fast Mac it lasted about 0.6 s on `tx-lower`; on a
   phone, with the map's scripts, it lasts seconds.
2. **Build skew.** A tab opened before a deploy gets page data from the new build that its old
   build cannot use, so Next.js loads the whole page. Decision 0656 only restores the scroll position
   after that load.

Four components also opened in-site pages with `window.location.assign` (a seat, a map shape, a
statute web node, a bill graph node), which reloads the document.

## Decision

- **A guard before hydration.** A `<head>` script (`lib/toggleGuard.ts`, root layout, next to the
  K-644 script) watches clicks, submits, and select changes until the root element carries
  `data-hydrated`. A plain click on a link marked `data-toggle` or `data-keep-scroll`, or the submit
  of a GET form so marked, is stopped and remembered (the last one only), and the control is marked
  `aria-busy`. `ToggleGuard` (last in the root layout) sets `data-hydrated` in an effect and replays
  the remembered click or submit, which the router now handles. If the page has not hydrated 10 s
  after the click (its scripts failed), the guard turns off and replays it as a plain page load, so a
  control never stays dead. A native `<select>` marked `data-toggle` (MenuSelect before hydration)
  loads nothing on a change, but the hydrated menu used to forget the choice; the script keeps it and
  the hydrated MenuSelect applies it as if chosen there (its `onChange` and submit on change run).
  With scripts off the script never runs, and every control is the plain link or form of decision
  0067.
- **One marker.** `Segmented` (so `LiveSegmented`), `PagerLink`, and `MenuSelect` (so
  `BillTypeMenu`) render `data-toggle`. Links and forms already marked `data-keep-scroll` count as
  toggles without a second attribute. `BillTypeMenu` is one `MenuSelect` that takes the router from
  context, instead of swapping a plain menu for a live one after hydration, so the early choice
  reaches the menu that applies it.
- **In-site pages through the router.** `lib/softNav.ts` (`useSoftNav`) pushes an address through
  the router. SeatKeys, VoteShapeMap, StatuteWeb, and BillGraph use it. SignInForm keeps its full
  load: the server must read the new session cookie.
- **A check.** `make check` runs `scripts/checks/soft_nav.py`, which fails on `location.assign`,
  `location.replace`, `location.href =`, or `window.location =` in `apps/web/app`, `components`, or
  `lib` outside an allowlist with a reason per file (SignInForm, `lib/keepScroll.ts`), and on a raw
  `<a href="/...">` in a file that has in-place view switches (`scroll={false}` or
  `data-keep-scroll`). `test/k645-toggles.test.tsx` checks that each shared toggle carries the marker
  and runs the guard script itself.
- **Skew protection stays off.** `@opennextjs/cloudflare` 1.21.2 (checked on 1.20.17, and the same files exist in 1.21.2) can route a request carrying an
  old deployment id (`x-deployment-id`, or `?dpl=` on assets) to that deployment's Worker version.
  Its code (`dist/cli/commands/skew-protection.js`, `dist/cli/templates/skew-protection.js`) needs:
  - `deploymentId` in `next.config.ts`, unique per build (for example the commit SHA), and
    `cloudflare.skewProtection.enabled` in `open-next.config.ts`;
  - at build and deploy time, `CF_WORKER_NAME` (`kestrel-web`), `CF_ACCOUNT_ID` (the existing
    `CLOUDFLARE_ACCOUNT_ID`), `CF_PREVIEW_DOMAIN` (the account's workers.dev subdomain, which is in
    neither the repo nor the secrets), and `CF_WORKERS_SCRIPTS_API_TOKEN`, a token that can list the
    Worker's versions and read their bindings (Workers Scripts Read). Whether the existing
    `CLOUDFLARE_API_TOKEN` has that scope cannot be checked from the repo;
  - at run time, `CF_WORKER_NAME` and `CF_PREVIEW_DOMAIN` as Worker variables. It reaches an old
    version at `<version>-kestrel-web.<CF_PREVIEW_DOMAIN>.workers.dev`, so the account needs a
    workers.dev subdomain and the Worker needs preview URLs turned on (Cloudflare account and Worker
    settings). Cloudflare does not generate preview URLs for a Worker that has a Durable Object, and
    `kestrel-web` has one (`WorkspaceLive`, K-438). This limit is from Cloudflare's previews page and
    was not re-read for this task (fetching the page was refused in that session), so check it
    first;
  - for old asset files, `assets.run_worker_first`, which makes every static file request a Worker
    invocation (more billed requests), and old versions served publicly on workers.dev with
    production bindings.

  The guard covers the reload a reader sees most (a click before hydration). For build skew, the
  K-644 script keeps the reader's place and finishes the lost click.

## Consequence

A toggle clicked before hydration takes effect through the router once the page hydrates, with no
reload; a click on any other link is untouched, and so is everything after hydration. A new toggle
built on Segmented, PagerLink, or MenuSelect is marked already; a hand-made one carries
`data-toggle` or `data-keep-scroll`. A new page load in app code fails `make check` unless it is
added to the allowlist with its reason.

A reload from build skew after a deploy still happens. To remove it, the owner would provide: the
account's workers.dev subdomain, preview URLs for `kestrel-web` (which means moving `WorkspaceLive`
into its own Worker, bound by `script_name`, if Cloudflare's Durable Object limit holds), a token with
Workers Scripts Read as a `production` secret (or confirmation that `CLOUDFLARE_API_TOKEN` has it),
and approval for `run_worker_first` and for old versions reachable on workers.dev. The repo side is
then `deploymentId`, `skewProtection.enabled`, the two Worker variables, and the deploy workflow's
env.
