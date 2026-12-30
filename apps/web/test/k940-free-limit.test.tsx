// K-940 item 8 (decision 0841): the Free plan's 25 bills at the moment of need. A quiet line from 18
// bills; at the limit the offer names what was being done and, after Checkout, a link resumes it.
// The offer itself, the 25-bill refusal, and the Stripe-only plan write (rule 20) already existed
// (K-913); these tests cover what this task adds. Mocked actions, no database.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/cache", () => ({ revalidatePath: () => undefined }));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
const nav = vi.hoisted(() => ({ redirect: (to: string): never => { throw new Error(`REDIRECT ${to}`); } }));
vi.mock("next/navigation", () => ({ redirect: (to: string) => nav.redirect(to) }));
const ctx = vi.hoisted(() => ({ checkout: [] as Record<string, unknown>[] }));
vi.mock("@/lib/auth", () => ({ requireUserId: async () => "user-1" }));
vi.mock("@/lib/db", () => {
  class NotFound extends Error {}
  return {
    NotFound,
    inWorkspace: async (_u: string, slug: string, fn: (tx: unknown) => unknown) =>
      fn({
        ws: { id: "ws-1", slug, name: "Acme", plan: "public", role: "owner", canEdit: true, userId: "user-1" },
        client: { query: async () => ({ rows: [{ email: "owner@example.test" }] }) },
        audit: async () => undefined,
      }),
  };
});
vi.mock("@/lib/data/billing", async (orig) => ({ ...(await orig<object>()), billingFor: async () => null }));
vi.mock("@/lib/billing/env", () => ({
  appUrl: () => "https://kestrel.test",
  stripeFromEnv: () => ({
    priceByLookupKey: async (key: string) => ({ id: `price_${key}` }),
    createCheckoutSession: async (args: Record<string, unknown>) => {
      ctx.checkout.push(args);
      return { url: "https://checkout.stripe.test/cs_1" };
    },
  }),
}));
vi.mock("@/lib/actions/workspace", () => ({ createListAction: async () => ({ ok: true, message: "" }) }));

import { startCheckoutAction } from "@/lib/actions/billing";
import { LimitUpgrade } from "@/components/UpgradePrompt";
import { addingWords, cleanWhat, limitReason, quietLimitLine, resumeQuery, safeResume } from "@/lib/freeLimit";

const src = (...p: string[]) => readFileSync(join(__dirname, "..", ...p), "utf8");
beforeEach(() => {
  ctx.checkout = [];
});

describe("the quiet line", () => {
  it("shows from 18 of 25 up to 24, and not before or at the limit", () => {
    expect(quietLimitLine(17)).toBeNull();
    expect(quietLimitLine(18)).toBe("18 of 25 bills tracked on the Free plan.");
    expect(quietLimitLine(24)).toBe("24 of 25 bills tracked on the Free plan.");
    expect(quietLimitLine(25)).toBeNull();
    expect(quietLimitLine(0)).toBeNull();
  });
  it("is on All tracked bills and on a list, for editors on the Free plan only", () => {
    for (const file of [["app", "w", "[ws]", "(home)", "page.tsx"], ["app", "w", "[ws]", "lists", "[id]", "page.tsx"]]) {
      const page = src(...file);
      expect(page).toContain('ws.canEdit && ws.plan === "public" && quietLimitLine(facets.total)');
    }
  });
});

describe("the offer at the limit", () => {
  const viewer = { owner: true, billing: null };
  it("names what was being done and carries it into Checkout", () => {
    const html = renderToStaticMarkup(
      <LimitUpgrade slug="acme" message={undefined} viewer={viewer} refused doing={{ what: addingWords(12) + " to this list", resume: "/w/acme/lists/l1" }} />,
    );
    expect(html).toContain("Adding 12 bills to this list needs more room than the Free plan&#x27;s 25 bills.");
    expect(html).toContain('name="resume" value="/w/acme/lists/l1"');
    expect(html).toContain('name="what" value="adding 12 bills to this list"');
  });
  it("is the old offer, unchanged, when nothing was being done", () => {
    const html = renderToStaticMarkup(<LimitUpgrade slug="acme" message={undefined} viewer={viewer} refused />);
    expect(html).toContain("The Advocate plan has unlimited lists and bills.");
    expect(html).not.toContain('name="resume"');
    expect(limitReason("tracking HB 1")).toBe("Tracking HB 1 needs more room than the Free plan's 25 bills.");
    expect(addingWords(1)).toBe("adding 1 bill");
  });
  it("is named by Track this bill and by the bulk add", () => {
    expect(src("components", "TrackButton.tsx")).toContain("what: `tracking ${identifier}`");
    expect(src("app", "w", "[ws]", "lists", "[id]", "AddBills.tsx")).toContain("addingWords(state.overLimit.length)");
  });
});

describe("resuming after Checkout", () => {
  const form = (fields: Record<string, string>) => {
    const f = new FormData();
    for (const [k, v] of Object.entries(fields)) f.set(k, v);
    return f;
  };
  it("sends the task through Checkout to the billing tab, where a link goes back to it", async () => {
    await expect(startCheckoutAction("acme", form({ plan: "advocate", interval: "monthly", resume: "/w/acme/lists/l1?view=table", what: "adding 12 bills to this list" }))).rejects.toThrow("REDIRECT https://checkout.stripe.test/cs_1");
    const url = new URL(String(ctx.checkout[0]!.successUrl));
    expect(url.pathname).toBe("/w/acme/settings/billing");
    expect(url.searchParams.get("billing")).toBe("started");
    expect(url.searchParams.get("resume")).toBe("/w/acme/lists/l1?view=table");
    expect(url.searchParams.get("what")).toBe("adding 12 bills to this list");
    const billing = src("app", "w", "[ws]", "settings", "billing", "page.tsx");
    expect(billing).toContain("go back to {resume.what}");
  });
  it("drops a resume address that leaves the site, and a task with no address", async () => {
    for (const resume of [
      "https://evil.test/x",
      "//evil.test/x",
      "/.//evil.test/x",
      "/w/acme/.//evil.test/x",
      "/\\evil.test",
      "javascript:alert(1)",
      "w/acme",
      "/somewhere-else",
    ]) {
      ctx.checkout = [];
      await expect(startCheckoutAction("acme", form({ plan: "advocate", interval: "monthly", resume, what: "tracking HB 1" }))).rejects.toThrow("REDIRECT");
      expect(String(ctx.checkout[0]!.successUrl)).toBe("https://kestrel.test/w/acme/settings/billing?billing=started");
    }
    expect(safeResume("/.//example.org")).toBeNull();
    expect(safeResume("/w/acme/bills/1?intent=track")).toBe("/w/acme/bills/1?intent=track");
    expect(safeResume("/bills/wa/2027-2028/hb-1?intent=track")).toBe("/bills/wa/2027-2028/hb-1?intent=track");
    expect(safeResume(undefined)).toBeNull();
    expect(resumeQuery({ what: "", resume: "/w/a" })).toBe("");
    expect(cleanWhat("  tracking\n HB 1 ")).toBe("tracking HB 1");
  });
  it("never writes the plan: only the Stripe webhook does", () => {
    expect(src("lib", "freeLimit.ts")).not.toMatch(/update app\.workspaces|\bplan\s*=/);
  });
});
