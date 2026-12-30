import { expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { EmptyWorkspaceOnboarding } from "@/components/EmptyWorkspaceOnboarding";
import { hintFor, hintKey } from "@/components/WorkspaceHint";

vi.mock("next/navigation", () => ({ useRouter: () => ({}), usePathname: () => "/w/acme/insights" }));

it("uses the bulk form and names the destination before the first paste", () => {
  const html = renderToStaticMarkup(<EmptyWorkspaceOnboarding slug="acme" workspace="Acme" lists={[]}
    jurisdictions={[{ id: "wa", name: "Washington", abbr: "wa" }]} />);
  expect(html).toContain("Watchlist");
  expect(html).toContain('name="bills"');
  expect(html).toContain('name="jurisdiction"');
  expect(html).toContain("Add bills");
});

it("offers only the next step and scopes each dismissal to one user, workspace and version", () => {
  expect(hintFor(2, false, false)).toBeNull();
  expect(hintFor(3, false, false)).toBe("alerts");
  expect(hintFor(3, false, true)).toBe("alerts");
  expect(hintFor(3, true, false)).toBe("positions");
  expect(hintFor(4, true, true)).toBeNull();
  expect(hintKey("a", "w", "alerts")).toBe("a:w:alerts:v1");
  expect(hintKey("b", "x", "positions")).toBe("b:x:positions:v1");
});

const context = vi.hoisted(() => ({
  ws: { slug: "acme", name: "Acme", role: "editor", id: "ws", userId: "me", plan: "team", canEdit: true },
  query: vi.fn(async (sql: string) => {
    if (sql.includes("from app.watchlist_items")) return { rows: [{ tracked: 0 }] };
    if (sql.includes("from app.watchlists")) return { rows: [] };
    if (sql.includes("from core.jurisdictions")) return { rows: [{ id: "wa", name: "Washington", abbr: "wa" }] };
    throw new Error(sql);
  }),
}));
vi.mock("@/lib/page", async original => ({
  ...await original<typeof import("@/lib/page")>(),
  loadWorkspace: (_slug: string, _back: string, load: (tx: unknown) => unknown) =>
    load({ ws: context.ws, client: { query: context.query } }),
}));

it.each(["team", "firm", "public", "advocate"])("respects the %s plan on Insights", async plan => {
  const { default: Insights } = await import("@/app/w/[ws]/insights/page");
  context.ws.plan = plan;
  context.query.mockClear();
  const page = await Insights({ params: Promise.resolve({ ws: "acme" }), searchParams: Promise.resolve({}) });
  const html = renderToStaticMarkup(page);
  const paid = plan === "team" || plan === "firm";
  expect(html.includes('name="bills"')).toBe(paid);
  expect(html.includes("Workspace dashboards require")).toBe(!paid);
  expect(context.query).toHaveBeenCalledTimes(paid ? 3 : 0);
});

it("requires a choice between client lists and never silently picks the first", () => {
  const lists = [{ id: "l1", name: "Housing", holder: "Acme" }, { id: "l2", name: "Housing", holder: "Schools" }];
  const html = renderToStaticMarkup(<EmptyWorkspaceOnboarding slug="acme" workspace="Acme" lists={lists}
    jurisdictions={[{ id: "wa", name: "Washington", abbr: "wa" }]} />);
  expect(html).toContain("/w/acme/insights?list=l2");
  expect(html).toContain("Housing (Acme)");
  expect(html).toContain("Housing (Schools)");
  expect(html).not.toContain('name="bills"');
});

it("keeps the bulk form out of an empty viewer dashboard", async () => {
  const { default: Insights } = await import("@/app/w/[ws]/insights/page");
  const members = await import("@/lib/data/members");
  const loadPanels = vi.spyOn(members, "clients").mockRejectedValueOnce(new Error("normal dashboard"));
  Object.assign(context.ws, { plan: "firm", role: "viewer", canEdit: false });
  try {
    await expect(Insights({ params: Promise.resolve({ ws: "acme" }), searchParams: Promise.resolve({}) }))
      .rejects.toThrow("normal dashboard");
  } finally {
    loadPanels.mockRestore();
  }
});
