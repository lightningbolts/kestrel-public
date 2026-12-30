// K-733 (decision 0707): the Privacy policy and Terms of service. Both are public pages at reading
// width, linked from the footer, listed for crawlers, with a skeleton; each renders its date line, a
// contents list whose links reach every section, and Neon's text with the contact address filled in.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, describe, expect, it } from "vitest";
import PrivacyPage from "@/app/(public)/privacy/page";
import TermsPage from "@/app/(public)/terms/page";
import { FOOTER_COLUMNS, SiteFooter } from "@/components/SiteFooter";
import { LEGAL_DATE_LINE, PRIVACY_SECTIONS, TERMS_SECTIONS, type LegalSection } from "@/lib/legal-copy";
import { SKELETON_ROUTES } from "@/lib/page-loading";
import { pageWidth } from "@/lib/page-widths";
import { PUBLIC_ROUTES, isPublic } from "@/lib/route";
import { SITEMAP_PATHS } from "@/lib/site";

const PAGES: [string, () => unknown, LegalSection[]][] = [
  ["/privacy", PrivacyPage, PRIVACY_SECTIONS],
  ["/terms", TermsPage, TERMS_SECTIONS],
];

const text = (html: string) => html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'").replace(/&amp;/g, "&").replace(/&quot;/g, '"');
const allText = (sections: LegalSection[]) =>
  sections.flatMap((s) => [s.title, ...s.blocks.flatMap((b) => (b.kind === "p" ? [b.text] : b.items))]).join("\n");

const saved = process.env.SCRAPER_CONTACT_EMAIL;
afterEach(() => {
  if (saved === undefined) delete process.env.SCRAPER_CONTACT_EMAIL;
  else process.env.SCRAPER_CONTACT_EMAIL = saved;
});

describe.each(PAGES)("%s", (path, Page, sections) => {
  it("is a public page at wide frame width, in the sitemap, with the legal skeleton", () => {
    expect(isPublic(Page)).toBe(true);
    expect(PUBLIC_ROUTES as readonly string[]).toContain(path);
    expect(SITEMAP_PATHS as readonly string[]).toContain(path);
    expect(pageWidth(path)).toBe("wide");
    expect((SKELETON_ROUTES as Record<string, { shape: string }>)[path]).toEqual({ shape: "legal" });
  });

  it("is linked from the footer", () => {
    expect(FOOTER_COLUMNS.flatMap((c) => c.links.map(([href]) => href))).toContain(path);
    expect(renderToStaticMarkup(<SiteFooter />)).toContain(`href="${path}"`);
  });

  it("renders the date line, a contents list that reaches every section, and every section", () => {
    process.env.SCRAPER_CONTACT_EMAIL = "bot@example.test";
    const html = renderToStaticMarkup(Page() as React.ReactElement);
    expect(text(html)).toContain(LEGAL_DATE_LINE);
    expect(html).toContain('aria-labelledby="contents-h"');
    const ids = sections.map((s) => s.id);
    expect(new Set(ids).size).toBe(ids.length);
    for (const s of sections) {
      expect(html).toContain(`<a href="#${s.id}">${s.title}</a>`);
      expect(html).toContain(`<section class="section" id="${s.id}" aria-labelledby="${s.id}-h">`);
    }
    // Every placeholder of the source text is filled in; the contact address is a mail link.
    expect(html).not.toContain("{CONTACT}");
    expect(html).not.toContain("**");
    expect(html).toContain('<a href="mailto:bot@example.test">bot@example.test</a>');
    expect(text(html)).toContain("Click Platforms LLC");
    // The owner has no headquarters, so the contact sections list no mailing address (2026-12-10).
    expect(text(html)).not.toMatch(/Mailing address|\[[A-Z][^\]]*\]/);
  });

  it("points to the crawler page when no contact address is set, rather than inventing one", () => {
    delete process.env.SCRAPER_CONTACT_EMAIL;
    const html = renderToStaticMarkup(Page() as React.ReactElement);
    expect(html).toContain('<a href="/bot">the address on our crawler page</a>');
    expect(html).not.toContain("mailto:");
  });

  it("follows the design spec: sentence-case headings, no emoji, Aye and Nay", () => {
    const keep = new Set(["AI", "MCP", "(MCP)", "Kestrel", "Click", "Stripe"]);
    for (const s of sections) {
      for (const word of s.title.split(" ").slice(1)) {
        if (!keep.has(word)) expect(word, s.title).toBe(word.toLowerCase());
      }
    }
    const body = allText(sections);
    expect(body).not.toMatch(/\p{Extended_Pictographic}/u);
    expect(body).not.toMatch(/\b(Yea|Yeas)\b/);
  });
});

describe("the facts the pages state", () => {
  const privacy = allText(PRIVACY_SECTIONS);
  const terms = allText(TERMS_SECTIONS);

  it("says reader AI keys are never stored or logged, and on-device answers stay private (decisions 0681, 0683)", () => {
    expect(privacy).toContain("Kestrel never stores or logs your key");
    expect(privacy).toContain("never goes to an outside provider");
    expect(privacy).toContain("private cache only you can read");
  });

  it("names the MCP sign-in and its caps as lib/mcp/oauth.ts and lib/mcp/tiers.ts set them", () => {
    expect(privacy).toContain("OAuth 2.1 (authorization code with PKCE)");
    expect(privacy).toContain("Access tokens expire within an hour. Refresh tokens expire after 30 days.");
    expect(privacy).toContain("100 calls a day, 20 calls a minute, and 5,000 characters of bill text per call");
  });

  it("names the processors and the address rule", () => {
    for (const name of ["Cloudflare", "Supabase", "Stripe", "Resend", "Microsoft Azure"]) expect(privacy).toContain(name);
    expect(privacy).toContain("We never store or log your address.");
  });

  it("says who can see viewing history, and names the other stored data K-936 added (decision 0837)", () => {
    expect(privacy).toContain("Owners, admins, and editors of the workspace can see this history for its members, except client guests.");
    expect(terms).toContain("including bills opened on Kestrel's public pages while signed in");
    for (const kind of ["lobbying activity entries", "notes placed on bill text", "profile picture", "opted out of email"]) expect(privacy).toContain(kind);
  });

  it("carries no review marker from the drafts", () => {
    expect(privacy + terms).not.toMatch(/\[(Confirm|Proposed)|Review draft/);
  });

  it("lists the five plans at the prices on the For organizations page, and only owners manage billing", () => {
    for (const plan of ["**Free (public plan).**", "**Advocate.** $25 a month or $250 a year", "**Team.** $100 a month or $1,000 a year", "**Firm.** $300 a month or $3,000 a year", "**Enterprise.**"]) {
      expect(terms).toContain(plan);
    }
    expect(terms).toContain("only owners manage billing");
    expect(terms).toContain("The laws of the State of Washington govern these terms");
  });
});
