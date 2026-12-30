// K-869 (decision 0777): /for-organizations speaks to law firms. Its For law firms section lists only
// built features, each with the plan it starts on, and the plan lines name what spec section 11 sells.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { PLAN_OFFERS } from "@/lib/billing/plans";

const WEB = join(__dirname, "..");
const exists = (path: string) => {
  try {
    readFileSync(join(WEB, path));
    return true;
  } catch {
    return false;
  }
};

const page = (await import("@/app/(public)/for-organizations/page")).default as () => React.ReactElement;
const html = renderToStaticMarkup(page());
const text = html.replace(/<[^>]+>/g, "").replace(/&#x27;/g, "'");

describe("For law firms (K-869)", () => {
  it("names law firms in the description", async () => {
    const { metadata } = await import("@/app/(public)/for-organizations/page");
    expect(metadata.description).toContain("law firms");
  });

  it("puts the section between the demos and the plans", () => {
    const heads = [...html.matchAll(/<h2 [^>]*id="([^"]+)"/g)].map((m) => m[1]);
    expect(heads).toEqual(["follow-h", "amend-h", "try-h", "law-firms-h", "connections-h", "plans-h", "faq-h", "start-h"]);
  });

  it("lists six features, each with the plan it starts on", () => {
    const section = html.slice(html.indexOf('id="law-firms"'), html.indexOf('id="connections"'));
    const terms = [...section.matchAll(/<dt>([^<]+)<\/dt>/g)].map((m) => (m[1] ?? "").replace(/&#x27;/g, "'"));
    expect(terms).toEqual([
      "Statutes linked to bills that change them",
      "Compare any two versions",
      "Summaries cited to section and line",
      "Effective dates and expirations",
      "Conflict checks across clients",
      "Private access for client guests",
    ]);
    const plans = [...section.matchAll(/<span class="ac-plan-tag">([^<]+)<\/span>/g)].map((m) => m[1]);
    expect(plans).toEqual([
      "Free on the public site.",
      "Free on the public site.",
      "Free on the public site.",
      "Advocate and up.",
      "Firm.",
      "Firm.",
    ]);
    expect(section).toMatch(/<a [^>]*href="\/statutes">Browse codes and the bills changing them<\/a>/);
  });

  it("sells only features that are built: each has its page or component", () => {
    for (const path of [
      "app/(public)/law/[state]/[cite]/page.tsx", // statutes and the bills that change them
      "components/BillCodeChanges.tsx",
      "components/DiffView.tsx", // word-by-word version changes
      "components/CitedSummary.tsx", // cited summaries
      "components/AfterEnactment.tsx", // effective dates
      "app/w/[ws]/conflicts/page.tsx", // client conflict check
    ]) {
      expect(exists(path), path).toBe(true);
    }
    // Predictions stay planned, never listed as a feature (decision 0078).
    const section = html.slice(html.indexOf('id="law-firms"'), html.indexOf('id="connections"'));
    expect(section).not.toMatch(/odds|prediction/i);
  });

  it("names the conflict check on Firm and effective dates on Advocate, on the page and in settings", () => {
    const plans = html.slice(html.indexOf('id="plans"'));
    expect(plans).toMatch(/client conflict check/i);
    expect(plans).toMatch(/effective dates/i);
    expect(PLAN_OFFERS.firm.adds).toContain("client conflict check");
    expect(PLAN_OFFERS.advocate.adds).toContain("effective dates");
  });

  it("closes with Create an account before Sign in (decision 0078)", () => {
    const start = html.slice(html.indexOf('id="start-h"'));
    const [up, inn] = [start.indexOf('href="/sign-up'), start.indexOf('href="/sign-in')];
    expect(up).toBeGreaterThan(-1);
    expect(inn).toBeGreaterThan(up);
  });
});
