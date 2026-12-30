// K-337 (decision 0409): the second website review's small fixes. Search and error pages give a
// way on, the sign-in crumb and sponsor names link, the health page reads in days, the bell's
// phone dialog keeps focus, titles stop repeating the brand, and two guessed addresses lead
// somewhere.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

const nav = vi.hoisted(() => ({ pathname: "/" }));
vi.mock("next/navigation", () => ({
  usePathname: () => nav.pathname,
  useRouter: () => ({ push: () => undefined }),
  useSearchParams: () => new URLSearchParams(),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, prefetch: _p, ...rest }: { href: string; children: ReactNode; prefetch?: boolean }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/actions/workspace", () => ({ setPositionAction: async () => ({ ok: true }) }));
vi.mock("@/lib/actions/views", () => ({ recentBillsAction: async () => [] }));
vi.mock("@/lib/inboxClient", () => ({
  fetchInbox: async () => ({ items: [], unread: 0 }),
  postMarkRead: async () => 0,
  postMarkAllRead: async () => 0,
}));

const WEB = join(__dirname, "..");
const source = (path: string) => readFileSync(join(WEB, path), "utf8");
const item = (kind: "bills" | "legislators", id: string) => ({ kind, id, href: `/${kind}/${id}`, title: id, context: "" });

describe("search: See all (U-N8)", () => {
  it("links every legislator match to the people directory, and every bill match to the bill list", async () => {
    const { SeeAll } = await import("@/components/SearchDialog");
    const both = renderToStaticMarkup(
      <SeeAll
        state={{ q: "ann lee" }}
        groups={[
          { kind: "bills", label: "Bills", items: [item("bills", "b1")] },
          { kind: "legislators", label: "Legislators", items: [item("legislators", "p1")] },
        ]}
        onClose={() => undefined}
      />,
    );
    expect(both).toContain('<a href="/people?q=ann%20lee">See all legislator results</a>');
    expect(both).toContain('<a href="/bills?q=ann%20lee">See all bill results</a>');

    const people = renderToStaticMarkup(
      <SeeAll
        state={{ q: "lee" }}
        groups={[{ kind: "legislators", label: "Legislators", items: [item("legislators", "p1")] }]}
        onClose={() => undefined}
      />,
    );
    expect(people).toContain('href="/people?q=lee"');
    expect(people).not.toContain("/bills?q=");
    expect(renderToStaticMarkup(<SeeAll state={{ q: "x" }} groups={[]} onClose={() => undefined} />)).toBe("");
    // The people directory reads the same q.
    expect(source("app/(public)/people/(index)/page.tsx")).toContain("q: f.q || undefined");
  });
});

describe("error page (U-S8d)", () => {
  it("inside a workspace links to the workspace as well as home", async () => {
    const { ErrorView } = await import("@/components/ErrorView");
    nav.pathname = "/w/acme/bills/123";
    const inside = renderToStaticMarkup(<ErrorView error={new Error("x")} reset={() => undefined} />);
    expect(inside).toContain('<a href="/w/acme">Go to workspace home</a>');
    expect(inside).toContain('<a href="/">Go to Kestrel home</a>');
    nav.pathname = "/bills";
    const outside = renderToStaticMarkup(<ErrorView error={new Error("x")} reset={() => undefined} />);
    expect(outside).not.toContain("workspace");
    expect(outside).toContain('<a href="/">Go to Kestrel home</a>');
  });
});

describe("sign-in (U-S5b, L-N7d)", () => {
  it("links the Kestrel crumb home and announces the error", async () => {
    const { AccountPage } = await import("@/components/AccountPage");
    const html = renderToStaticMarkup(<AccountPage heading="Sign in" query={{ error: "exchange_failed" }} />);
    expect(html).toContain('<p class="crumbs"><a href="/">Kestrel</a>, from Click Platforms</p>');
    expect(html).toContain('<p class="error" role="alert">Sign-in did not finish. Try again.</p>');
  });
});

describe("sponsors (U-S9b)", () => {
  it("links the sponsor's name to the profile, and leaves a name without a person plain", async () => {
    const { BillTable } = await import("@/components/BillTable");
    const base = { billId: "b1", identifier: "HB 1234", title: "A bill", position: "monitor", sponsorParty: "Democratic", sponsorDistrict: "15" };
    const html = renderToStaticMarkup(
      <BillTable
        ws={{ slug: "acme", canEdit: false } as never}
        rows={[
          { ...base, itemId: "i1", sponsor: "Ann Lee", sponsorId: "p-1" } as never,
          { ...base, itemId: "i2", sponsor: "Bo Ray", sponsorId: null } as never,
        ]}
      />,
    );
    // The name and its party suffix are one link (K-599, audit W3).
    expect(html).toContain('<a href="/people/p-1" class="person-link">Ann Lee<span class="dem party-suffix"> D-15</span></a>');
    expect(html).not.toContain('href="/people/null"');
    expect(html).toContain("Bo Ray");
    // The row's query reads the sponsor's person id from the same lateral row (one plan).
    expect(source("lib/data/bills.ts")).toContain('sp.person_id as "sponsorId"');
  });
});

describe("small components (L-N7a, L-N7e)", () => {
  it("writes a note's byline as author and date, with no stray separator", async () => {
    const { noteByline } = await import("@/components/DiffView");
    expect(noteByline("Ann Lee", "2026-11-03")).toBe("Ann Lee, Nov 3, 2026");
    expect(noteByline(null, "2026-11-03")).toBe("Nov 3, 2026");
    expect(source("components/DiffView.tsx")).not.toContain("· ${formatDate");
  });

  it("keeps Tab inside the bell's phone dialog with the side panel's trap", () => {
    const bell = source("components/AlertBell.tsx");
    expect(bell).toContain('import { FOCUSABLE, trapFocus } from "@/lib/panel"');
    expect(bell).toMatch(/onKeyDown=\{phone \? trapTab : undefined\}/);
    expect(bell).toContain("trapFocus(items.length, items.indexOf(document.activeElement as HTMLElement), e.shiftKey)");
  });
});

describe("health page (T-P7a, T-P6b, T-N9b, T-N9e)", () => {
  it("reads a long lag in days, with the shared count format", async () => {
    const { duration } = await import("@/app/health/HealthTable");
    expect(duration(3480 * 3600)).toBe("145 days");
    expect(duration(30000 * 3600)).toBe("1,250 days");
    expect(duration(47 * 3600)).toBe("47 h");
    expect(duration(90 * 60)).toBe("90 min");
    expect(duration(null)).toBe("—");
  });

  it("crumbs with the heading's words", async () => {
    const { HealthTable } = await import("@/app/health/HealthTable");
    const html = renderToStaticMarkup(<HealthTable report={{ asOf: null, adapters: [] }} />);
    const text = html.replace(/<[^>]+>/g, " ");
    expect(text).toMatch(/Kestrel\s*\/ Ingestion health/);
    expect(text).not.toContain("Data health");
  });

  it("writes the MCP day in the date style", async () => {
    const { McpUsageTable } = await import("@/app/health/McpUsageTable");
    const zero = Object.fromEntries(["public", "advocate", "team", "firm"].map((t) => [t, 0]));
    const html = renderToStaticMarkup(
      <McpUsageTable usage={{ day: "2026-11-27", byTier: zero, byTool: {}, freeCalls: 0, freeFromCache: 0 } as never} />,
    );
    expect(html).toContain("Day Nov 27, 2026 (UTC)");
    expect(html).not.toContain("2026-11-27");
  });
});

describe("titles (T-P10a, T-P10b)", () => {
  it("names the brand once", async () => {
    const org = await import("@/app/(public)/for-organizations/page");
    const bot = await import("@/app/(public)/bot/page");
    expect(org.metadata.title).toEqual({ absolute: "Kestrel for organizations" });
    expect(bot.metadata.title).toEqual({ absolute: "The Kestrel crawler" });
  });
});

describe("guessed addresses (U-S8g)", () => {
  const call = async (path: "bills" | "clients", params: Record<string, string>) => {
    const mod = path === "bills" ? await import("@/app/(public)/bills/[state]/route") : await import("@/app/w/[ws]/clients/route");
    return (mod.GET as (r: Request, c: { params: Promise<Record<string, string>> }) => Promise<Response>)(
      new Request("https://kestrel.test/"),
      { params: Promise.resolve(params) },
    );
  };

  it("sends /bills/<state> to the filtered bill list, and a made-up state to a 404", async () => {
    const wa = await call("bills", { state: "wa" });
    expect(wa.status).toBe(308);
    expect(wa.headers.get("location")).toBe("/bills?state=wa");
    const upper = await call("bills", { state: "WA" });
    expect(upper.headers.get("location")).toBe("/bills?state=wa");
    const us = await call("bills", { state: "us" });
    expect(us.headers.get("location")).toBe("/bills?state=us");
    for (const bad of ["zz", "constructor", "washington", "w"]) {
      expect((await call("bills", { state: bad })).status, bad).toBe(404);
    }
    const { isPublic, PUBLIC_ROUTES } = await import("@/lib/route");
    expect(isPublic((await import("@/app/(public)/bills/[state]/route")).GET)).toBe(true);
    expect(PUBLIC_ROUTES).toContain("/bills/[state]");
  });

  it("sends /w/<ws>/clients to the settings section that lists clients, behind sign-in", async () => {
    const res = await call("clients", { ws: "acme" });
    expect(res.status).toBe(307);
    expect(res.headers.get("location")).toBe("/w/acme/settings/clients");
    const { isPublic, isPublicPath } = await import("@/lib/route");
    expect(isPublic((await import("@/app/w/[ws]/clients/route")).GET)).toBe(false);
    expect(isPublicPath("/w/acme/clients")).toBe(false);
  });
});
