# 1006. Unified share button with UTM attribution and daily aggregation metrics

## Context

Every public content page (bills, bill text, votes, legislators, committees, executive orders, statutes, rules, agencies, rulemaking filings, lobbying organizations and lobbyists, and dashboards) needed a consistent way for readers to share records across devices and social platforms while staying inside Kestrel's design system and measuring share reach without collecting personal data.

## Decision

1. **One popover component (`ShareButton`).** Built on Kestrel's `.pick` / `.pick-menu` popover with `placeMenu`, `useExitRef` (`drop` / `drop-out`), and `useHoverGlide` sliding highlight. Offers a compact share-text preview, Copy link (with toast and clipboard-refusal fallback), native device sharing (`navigator.share` when supported), and monochrome icon rows for X, Bluesky, LinkedIn, Facebook, Reddit, and Email. Sits beside `CopyCitationButton` on bill, vote, and law pages.
2. **UTM attribution on every shared URL.** `buildShareUrl` attaches `utm_source=kestrel_share`, `utm_medium=<channel>`, and `utm_campaign=<contentType>` while preserving existing query parameters and hashes.
3. **Privacy-preserving daily aggregation (`app.share_metrics`).** A new `app.share_metrics` table aggregates daily counts keyed by `(day, content_type, content_id, channel, event_kind)` where `event_kind` is `'share'` or `'visit'`. No user ID, IP address, or session token is stored. Row-level security is enabled and forced; `kestrel_web` has no direct table grants and increments counters exclusively through the `security definer` function `app.record_share_metric()`.
4. **Public beacon route (`POST /api/share`) and inbound tracker (`ShareAttribution`).** `POST /api/share` opts out of session auth via `route.public(...)` under the middleware's per-IP public rate limit. `ShareAttribution` in the public layout detects `utm_source=kestrel_share` visits once per URL per tab and beacons a `'visit'` count. Counts are backend-only and are not displayed on public pages.

## Consequence

- Every public content page shares one themed, keyboard-accessible, motion-consistent share control.
- Outbound shares and inbound referral visits aggregate cleanly by day, content type, entity, and channel with zero PII.
- Adding a new content type requires adding it to `SHARE_CONTENT_TYPES` in both `packages/schema/src/app.ts` and `apps/web/lib/share.ts` with a migration updating the `CHECK` constraint.
