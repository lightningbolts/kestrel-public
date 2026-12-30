# 0707 The Privacy policy and Terms of service pages

## Context

K-20 drafted the terms, privacy policy, and a review packet in `docs/legal/` (2026-11-26), with blanks for counsel and the owner. The owner asked on 2026-12-09 to publish both documents on the site, written by Neon, with every claim taken from the code and docs. Since the drafts, Kestrel added bring-your-own-model AI answers (decisions 0681 to 0683), the MCP server with OAuth (0157, 0262, 0703), self-hosted fonts (`next/font`), and the $5,000 Firm price. The spec does not cover the pages, their place in the footer, the contact address, or what to show where the repo has no fact.

## Decision

- **Routes.** `/privacy` and `/terms`, both `route.public`, at reading width, in the sitemap, with a `legal` skeleton (the date line, the contents list, then sections). The frame is `components/LegalPage.tsx`; the text is `lib/legal-copy.ts`.
- **Text.** Neon's, from one prompt of facts, applied verbatim with four edits: headings in sentence case (design spec section 3), "Third-party" for Neon's "Third-Party", the date line moved from the first section to the page's metadata line, and one factual fix: only owners manage billing (decision 0013, point 8), where Neon wrote that admins do too.
- **Footer.** The last column, "Data", becomes "About" and adds Privacy policy and Terms of service after About our crawler and Data health. The footer keeps four columns, so its layout at every width is unchanged. The top navigation lists only the main sections, so it gets no link.
- **Contact.** `{CONTACT}` in the text is `SCRAPER_CONTACT_EMAIL`, the one address the site publishes (decision 0027, as on `/bot` and `/for-organizations`); without it, the page links to `/bot` rather than inventing an address. Both pages render per request for that reason.
- **Governing law and address.** The pages first showed placeholders for both. The owner answered on 2026-12-10: Washington law governs, and Click Platforms LLC has no headquarters, so the contact sections list only the email address. The governing-law sentence is one plain factual line, not Neon's; venue is not stated.
- **Dates.** Effective and last updated December 9, 2026 (`LEGAL_EFFECTIVE`). A later change edits `lib/legal-copy.ts` and the date line together.
- **Liability and bulk copying.** The terms limit liability to what the reader paid in the 12 months before a claim, exclude indirect losses (missed or late alerts, wrong dates, votes, AI answers, or amendment language), and forbid bulk copying beyond the MCP caps and normal use, as the owner's brief asked. Counsel has not reviewed any of it; the K-20 review packet's questions still stand.

## Consequence

- Both documents describe Kestrel as the code stood on 2026-12-09. A change to cookies, processors, retention, AI key handling, MCP caps, or plans should update `lib/legal-copy.ts` in the same pull request; `test/k733-legal-pages.test.tsx` pins the facts most likely to drift (the MCP caps and token lifetimes, the prices, the key rule).
- `docs/legal/` stays as the counsel packet; the live text is `lib/legal-copy.ts`.
