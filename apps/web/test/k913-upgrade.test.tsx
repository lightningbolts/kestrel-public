// K-913 (decision 0814): billing returns land on the Plan and billing tab, and the upgrade offer at
// each point of friction. Pure renders and mocked actions, no database.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { isValidElement, type ReactElement, type ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

const hooks = vi.hoisted(() => ({
  fake: false,
  state: null as unknown,
  set: (v: unknown) => void v,
  // The state useActionState hands back: the action's result, as the page renders it after a post.
  action: undefined as unknown,
}));
vi.mock("react", async (orig) => {
  const real = await orig<typeof import("react")>();
  return {
    ...real,
    useState: ((init: unknown) => (hooks.fake ? [hooks.state, hooks.set] : real.useState(init))) as typeof real.useState,
    useMemo: ((fn: () => unknown, deps: unknown[]) => (hooks.fake ? fn() : real.useMemo(fn, deps))) as typeof real.useMemo,
    useRef: ((init: unknown) => (hooks.fake ? { current: init } : real.useRef(init))) as typeof real.useRef,
    useActionState: (() => [hooks.action, () => undefined, false]) as unknown as typeof real.useActionState,
  };
});
vi.mock("next/cache", () => ({ revalidatePath: () => undefined }));
vi.mock("@/lib/live/notify", () => ({
  live: () => ({ bind: <T,>(fn: T) => fn, send: async () => undefined }),
}));
vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));

// The redirect target is the thrown error's message, as Next's redirect throws.
const nav = vi.hoisted(() => ({ redirect: (to: string): never => { throw new Error(`REDIRECT ${to}`); } }));
vi.mock("next/navigation", () => ({ redirect: (to: string) => nav.redirect(to) }));

const ctx = vi.hoisted(() => ({
  role: "owner",
  billing: null as null | { customerId: string; status: string },
  /** Answers the workspace's queries by their SQL; null answers every one with the owner's email. */
  sql: null as null | ((sql: string) => unknown[]),
  stripeFails: false,
  checkout: [] as Record<string, unknown>[],
  portal: [] as Record<string, unknown>[],
  signIn: [] as string[],
}));
vi.mock("@/lib/auth", () => ({
  requireUserId: async (back: string) => {
    ctx.signIn.push(back);
    return "user-1";
  },
}));
vi.mock("@/lib/db", () => {
  class NotFound extends Error {}
  return {
    NotFound,
    inWorkspace: async (_user: string, slug: string, fn: (tx: unknown) => unknown) =>
      fn({
        ws: { id: "ws-1", slug, name: "Acme", plan: "public", role: ctx.role, canEdit: ctx.role !== "viewer", userId: "user-1" },
        client: { query: async (sql: string) => ({ rows: ctx.sql ? ctx.sql(sql) : [{ email: "owner@example.test" }] }) },
        audit: async () => undefined,
      }),
  };
});
vi.mock("@/lib/data/billing", async (orig) => ({
  ...(await orig<object>()),
  billingFor: async () => ctx.billing,
}));
vi.mock("@/lib/billing/env", () => ({
  appUrl: () => "https://kestrel.test",
  stripeFromEnv: () => ({
    priceByLookupKey: async (key: string) => {
      if (ctx.stripeFails) throw new Error("down");
      return { id: `price_${key}` };
    },
    createCheckoutSession: async (args: Record<string, unknown>) => {
      ctx.checkout.push(args);
      return { url: "https://checkout.stripe.test/cs_1" };
    },
    createPortalSession: async (args: Record<string, unknown>) => {
      if (ctx.stripeFails) throw new Error("down");
      ctx.portal.push(args);
      return { url: "https://billing.stripe.test/p_1" };
    },
  }),
}));
vi.mock("@/lib/actions/workspace", () => ({ createListAction: async () => ({ ok: true, message: "" }) }));

import { openPortalAction, startCheckoutAction } from "@/lib/actions/billing";
import { DashboardPlanNote } from "@/components/DashboardPlanNote";
import { LimitUpgrade, LimitUpgradeForm, UpgradePrompt } from "@/components/UpgradePrompt";
import { freeLimitPlan } from "@/lib/billing/plans";
import { AddBills } from "@/app/w/[ws]/lists/[id]/AddBills";
import { TrackButton } from "@/components/TrackButton";
import { PickButton } from "@/components/PickButton";
import { trackBillAction, type TrackResult } from "@/lib/actions/track";
import { addBills } from "@/lib/data/lists";
import { ActionForm } from "@/components/ActionForm";
import { checkBillLimit, checkListLimit, LimitReached } from "@/lib/data/limits";
import type { Billing } from "@/lib/data/billing";

const root = join(__dirname, "..");
const source = (path: string) => readFileSync(join(root, path), "utf8");

async function landing(run: () => Promise<unknown>): Promise<string> {
  try {
    await run();
  } catch (error) {
    const m = /^REDIRECT (.*)$/.exec((error as Error).message);
    if (m) return m[1]!;
    throw error;
  }
  throw new Error("no redirect");
}

const form = (plan?: string, interval = "yearly") => {
  const f = new FormData();
  if (plan) f.set("plan", plan);
  f.set("interval", interval);
  return f;
};

beforeEach(() => {
  hooks.fake = false;
  hooks.action = undefined;
  ctx.sql = null;
  ctx.role = "owner";
  ctx.billing = null;
  ctx.stripeFails = false;
  ctx.checkout = [];
  ctx.portal = [];
  ctx.signIn = [];
});

describe("billing returns", () => {
  it("sends Checkout's success and cancel back to the Plan and billing tab", async () => {
    expect(await landing(() => startCheckoutAction("acme", form("team")))).toBe("https://checkout.stripe.test/cs_1");
    expect(ctx.checkout[0]).toMatchObject({
      successUrl: "https://kestrel.test/w/acme/settings/billing?billing=started",
      cancelUrl: "https://kestrel.test/w/acme/settings/billing?billing=canceled",
      priceId: "price_kestrel_team_yearly",
    });
    expect(ctx.signIn).toEqual(["/w/acme/settings/billing"]);
  });

  it("starts Checkout on the price for the chosen interval (decision 0856)", async () => {
    await landing(() => startCheckoutAction("acme", form("firm", "monthly")));
    expect(ctx.checkout[0]).toMatchObject({ priceId: "price_kestrel_firm_monthly" });
  });

  it("lands every refusal and error on the Plan and billing tab", async () => {
    expect(await landing(() => startCheckoutAction("acme", form("gold")))).toBe("/w/acme/settings/billing?billing=bad-plan");
    expect(await landing(() => startCheckoutAction("acme", form("team", "weekly")))).toBe("/w/acme/settings/billing?billing=bad-interval");
    expect(ctx.checkout).toEqual([]);
    ctx.billing = { customerId: "cus_1", status: "active" };
    expect(await landing(() => startCheckoutAction("acme", form("team")))).toBe("/w/acme/settings/billing?billing=already");
    ctx.billing = null;
    ctx.stripeFails = true;
    expect(await landing(() => startCheckoutAction("acme", form("team")))).toBe("/w/acme/settings/billing?billing=error");
    ctx.stripeFails = false;
    ctx.role = "admin";
    expect(await landing(() => startCheckoutAction("acme", form("team")))).toBe("/w/acme/settings/billing?billing=owner");
    expect(await landing(() => openPortalAction("acme"))).toBe("/w/acme/settings/billing?billing=owner");
  });

  it("returns from the Stripe portal to the Plan and billing tab", async () => {
    expect(await landing(() => openPortalAction("acme"))).toBe("/w/acme/settings/billing?billing=none");
    ctx.billing = { customerId: "cus_1", status: "active" };
    expect(await landing(() => openPortalAction("acme"))).toBe("https://billing.stripe.test/p_1");
    expect(ctx.portal[0]).toEqual({ customerId: "cus_1", returnUrl: "https://kestrel.test/w/acme/settings/billing" });
    ctx.stripeFails = true;
    expect(await landing(() => openPortalAction("acme"))).toBe("/w/acme/settings/billing?billing=error");
  });

  it("keeps fixed destinations: no form field names the return, and no settings path is left", () => {
    const src = source("lib/actions/billing.ts");
    expect(src).not.toMatch(/returnTo|form\.get\("(?:return|next|back)/);
    expect(src).not.toMatch(/\/settings[?`"#]/);
    // The plan is never written here: only the Stripe webhook writes it (AGENTS.md rule 20).
    expect(src).not.toMatch(/update\s+app\.workspaces|set\s+plan/i);
  });
});

const billing = (status: Billing["status"]): Billing => ({
  customerId: "cus_1",
  subscriptionId: "sub_1",
  status,
  seats: null,
  currentPeriodEnd: null,
  updatedAt: new Date(0),
});

/** Every element in a tree a component returned, without rendering child components. */
function elements(node: ReactNode): ReactElement<Record<string, unknown>>[] {
  if (Array.isArray(node)) return node.flatMap(elements);
  if (!isValidElement(node)) return [];
  const el = node as ReactElement<Record<string, unknown>>;
  return [el, ...elements(el.props.children as ReactNode)];
}

const prompt = (viewer: Parameters<typeof UpgradePrompt>[0]["viewer"], extra: Partial<Parameters<typeof UpgradePrompt>[0]> = {}) =>
  UpgradePrompt({ slug: "acme", targetPlan: "team", reason: "Workspace dashboards require a Team or Firm plan.", viewer, ...extra });

describe("UpgradePrompt", () => {
  it("offers an owner with no subscription a Checkout POST for the plan and a quiet compare link", () => {
    const tree = elements(prompt({ owner: true, billing: null }));
    const forms = tree.filter((e) => e.type === "form");
    expect(forms).toHaveLength(1);
    // The action is the real server action bound to the workspace, so the form posts without scripts.
    expect((forms[0]!.props.action as { name: string }).name).toBe("bound startCheckoutAction");
    const html = renderToStaticMarkup(prompt({ owner: true, billing: null }));
    expect(html).toContain('<input type="hidden" name="plan" value="team"/>');
    expect(html).toContain('type="submit"');
    expect(html).toContain("Upgrade to Team</button>");
    expect(html).toContain('href="/w/acme/settings/billing">Compare plans</a>');
    expect(html).toContain("$100 a month or $1,000 a year, up to 10 seats.");
    expect(html).toContain('class="band pad"');
    expect(html).not.toMatch(/gradient|class="hl/);
  });

  it("counts a canceled or incomplete subscription as none", () => {
    for (const s of ["canceled", "incomplete"] as const) {
      expect(renderToStaticMarkup(prompt({ owner: true, billing: billing(s) }))).toContain("Upgrade to Team");
    }
  });

  it("sends an owner with a running subscription to the portal instead of a second Checkout", () => {
    for (const s of ["active", "trialing", "past_due", "invoiced"] as const) {
      const tree = elements(prompt({ owner: true, billing: billing(s) }));
      const forms = tree.filter((e) => e.type === "form");
      expect(forms).toHaveLength(1);
      expect((forms[0]!.props.action as { name: string }).name).toBe("bound openPortalAction");
      const html = renderToStaticMarkup(prompt({ owner: true, billing: billing(s) }));
      expect(html).toContain("Change plan in billing</button>");
      expect(html).not.toContain('name="plan"');
    }
  });

  it("asks anyone else to have an owner upgrade, with no form", () => {
    const html = renderToStaticMarkup(prompt({ owner: false, billing: null }));
    expect(html).toContain("Ask an owner to upgrade.");
    expect(html).not.toContain("<form");
    expect(html).not.toContain("href=");
  });

  it("links an unidentified reader to Plan and billing, with no form", () => {
    const html = renderToStaticMarkup(prompt(null));
    expect(html).toContain('href="/w/acme/settings/billing"');
    expect(html).not.toContain("<form");
  });

  it("links its figure to the bills behind it", () => {
    const html = renderToStaticMarkup(
      prompt({ owner: false, billing: null }, { evidence: "25 of 25 bills tracked", evidenceHref: "/w/acme?view=table" }),
    );
    expect(html).toContain('<a href="/w/acme?view=table">25 of 25 bills tracked</a>');
  });
});

describe("the dashboard plan note", () => {
  it("links to the Plan and billing tab, not the old #billing anchor", () => {
    const html = renderToStaticMarkup(<DashboardPlanNote owner base="/w/acme" />);
    expect(html).toContain('href="/w/acme/settings/billing"');
    expect(html).not.toContain("#billing");
    expect(html).toContain("Workspace dashboards require a Team or Firm plan.");
    expect(source("components/DashboardPlanNote.tsx")).not.toContain("settings#billing");
  });

  it("offers the Team plan to an owner whose billing the page read", () => {
    const html = renderToStaticMarkup(<DashboardPlanNote owner base="/w/acme" billing={null} />);
    expect(html).toContain('value="team"');
    expect(html).toContain("Upgrade to Team");
  });
});

/** A transaction stub for the limit checks: the lock, then the count row. */
function limitTx(row: Record<string, unknown>) {
  return {
    ws: { id: "ws-1", name: "Acme", plan: "public" },
    client: { query: async (sql: string) => ({ rows: /advisory/.test(sql) ? [] : [row] }) },
  } as unknown as Parameters<typeof checkListLimit>[0];
}

async function refusal(run: () => Promise<unknown>): Promise<string> {
  try {
    await run();
  } catch (error) {
    if (error instanceof LimitReached) return error.message;
    throw error;
  }
  throw new Error("no refusal");
}

describe("Free-plan limits", () => {
  it("recognizes the list and bill limit refusals limits.ts writes, and nothing else", async () => {
    const list = await refusal(() => checkListLimit(limitTx({ count: 1, name: "Watchlist" })));
    const bills = await refusal(() => checkBillLimit(limitTx({ count: 25, present: [] }), ["b-1"]));
    expect(freeLimitPlan(list)).toBe("advocate");
    expect(freeLimitPlan(bills)).toBe("advocate");
    expect(freeLimitPlan("Enter a name for the list")).toBeNull();
    expect(freeLimitPlan(undefined)).toBeNull();
  });

  it("shows the Advocate offer under a no-script ?error= refusal", () => {
    const message = "The Free plan has one list, and Acme has one, Watchlist. Add bills there, or upgrade the workspace to make more lists.";
    const html = renderToStaticMarkup(<LimitUpgrade slug="acme" message={message} viewer={{ owner: true, billing: null }} />);
    expect(html).toContain('<input type="hidden" name="plan" value="advocate"/>');
    expect(html).toContain("Upgrade to Advocate");
    expect(renderToStaticMarkup(<LimitUpgrade slug="acme" message="Enter a name for the list" viewer={null} />)).toBe("");
  });

  it("shows one offer, with the count, once the workspace holds 25 bills", () => {
    const html = renderToStaticMarkup(
      <LimitUpgrade
        slug="acme"
        message={undefined}
        viewer={{ owner: false, billing: null }}
        atLimit={{ evidence: "25 of 25 bills tracked", evidenceHref: "/w/acme?view=table" }}
      />,
    );
    expect(html.match(/data-upgrade=/g)).toHaveLength(1);
    expect(html).toContain('<a href="/w/acme?view=table">25 of 25 bills tracked</a>');
    expect(html).toContain("Ask an owner to upgrade.");
  });

  it("shows the offer under the form after an in-place refusal, outside the form", () => {
    hooks.fake = true;
    hooks.state = null;
    hooks.set = (v) => {
      hooks.state = v;
    };
    const action = async () => ({ ok: false, message: "" });
    const draw = () =>
      LimitUpgradeForm({ action, slug: "acme", viewer: { owner: true, billing: null }, children: <input name="name" /> });
    const first = elements(draw());
    const actionForm = first.find((e) => e.type === ActionForm)!;
    expect(first.some((e) => e.type === LimitUpgrade)).toBe(false);
    const onSettled = actionForm.props.onSettled as (r: { ok: boolean; message: string }) => void;
    onSettled({ ok: false, message: "Enter a name for the list" });
    expect(elements(draw()).some((e) => e.type === LimitUpgrade)).toBe(false);
    onSettled({ ok: false, message: "The Free plan has one list, and Acme has one, Watchlist. Add bills there, or upgrade the workspace to make more lists." });
    const after = elements(draw());
    // A sibling of the form, not inside it: forms do not nest.
    expect(after.find((e) => e.type === ActionForm)!.props.children).not.toContainEqual(expect.objectContaining({ type: LimitUpgrade }));
    expect(after.some((e) => e.type === LimitUpgrade)).toBe(true);
    onSettled({ ok: true, message: "" });
    expect(elements(draw()).some((e) => e.type === LimitUpgrade)).toBe(false);
  });

  it("wires the offer into the New list form and the tracked bills page", () => {
    expect(source("components/NewListForm.tsx")).toContain("<LimitUpgradeForm");
    const home = source("app/w/[ws]/(home)/page.tsx");
    expect(home).toContain("<LimitUpgrade");
    expect(home).toContain("message={one(query.error)}");
    // K-916 (plan T11): the page counts tracked bills in one light query instead of reading every row.
    expect(home).toContain("facets.total >= PUBLIC_BILL_LIMIT");
  });
});

const LIST = "11111111-1111-4111-8111-111111111111";
const BILL = "22222222-2222-4222-8222-222222222222";

/** A Free workspace that already tracks 25 bills, answering the track and bulk-add queries. */
function fullWorkspace(sql: string): unknown[] {
  if (/advisory/.test(sql)) return [];
  if (/count\(distinct bill_id\)/.test(sql)) return [{ count: 25, present: [] }];
  if (/from app\.watchlists l/.test(sql)) return [{ id: LIST, name: "Watchlist", clientId: null, clientName: null }];
  if (/from core\.jurisdictions/.test(sql)) return [{ abbr: "wa" }];
  if (/select b\.id, b\.identifier from core\.bills/.test(sql)) return [{ id: BILL, identifier: "HB 1427" }];
  if (/select identifier from core\.bills/.test(sql)) return [{ identifier: "HB 1427" }];
  if (/insert into/.test(sql)) throw new Error("a refused bill was inserted");
  return [];
}

/** The section the offer renders, or null; and whether it sits inside a form. */
function offerIn(html: string): { band: string | null; nested: boolean } {
  const at = html.indexOf("<section");
  if (at < 0) return { band: null, nested: false };
  const before = html.slice(0, at);
  const open = (before.match(/<form/g) ?? []).length - (before.match(/<\/form>/g) ?? []).length;
  return { band: html.slice(at, html.indexOf("</section>", at) + 10), nested: open > 0 };
}

describe("the bulk add's refusal at the bill limit", () => {
  const draw = (viewer: Parameters<typeof AddBills>[0]["viewer"]) =>
    renderToStaticMarkup(
      <AddBills
        action={async () => ({ added: [], already: [], unresolved: [], overLimit: [] })}
        slug="acme"
        viewer={viewer}
        jurisdictions={[{ id: "j-wa", name: "Washington" }]}
      />,
    );

  it("offers Advocate under the form with the action's own result, as the page renders it after a no-script post", async () => {
    ctx.sql = fullWorkspace;
    const result = await addBills(
      { ws: { id: "ws-1", name: "Acme", plan: "public", userId: "user-1" }, client: { query: async (q: string) => ({ rows: fullWorkspace(q) }) }, audit: async () => undefined } as unknown as Parameters<typeof addBills>[0],
      LIST,
      "j-wa",
      "HB 1427",
    );
    expect(result.overLimit).toEqual(["HB 1427"]);
    hooks.action = result;
    const html = draw({ owner: true, billing: null });
    expect(html).toContain("Not added, because the Free plan tracks up to 25 bills: HB 1427.");
    const { band, nested } = offerIn(html);
    expect(band).toContain('data-upgrade="advocate"');
    expect(band).toContain('<input type="hidden" name="plan" value="advocate"/>');
    expect(band).toContain("Upgrade to Advocate</button>");
    // A sibling of the add form, not inside it: forms do not nest.
    expect(nested).toBe(false);
  });

  it("follows the reader's role, and shows nothing before a refusal or after one without a limit", () => {
    hooks.action = { added: [], already: [], unresolved: [], overLimit: ["HB 1427"] };
    expect(draw({ owner: false, billing: null })).toContain("Ask an owner to upgrade.");
    expect(draw({ owner: true, billing: billing("active") })).toContain("Change plan in billing</button>");
    hooks.action = undefined;
    expect(draw({ owner: true, billing: null })).not.toContain("data-upgrade");
    hooks.action = { added: [], already: [], unresolved: ["HB 9"], overLimit: [] };
    expect(draw({ owner: true, billing: null })).not.toContain("data-upgrade");
  });

  it("is wired from the list page with the reader and the owner's billing row", () => {
    const page = source("app/w/[ws]/lists/[id]/page.tsx");
    expect(page).toMatch(/<AddBills[\s\S]*?slug=\{ws\.slug\}[\s\S]*?viewer=\{\{ owner: ws\.role === "owner", billing: data\.billing \}\}/);
    expect(page).toMatch(/role === "owner"[^\n]*billingFor\(tx\)/);
  });
});

describe("the public Track button's refusal at the bill limit", () => {
  const workspaces = [{ slug: "acme", name: "Acme", plan: "public" as const, role: "owner" as const, canEdit: true, lists: [{ id: LIST, name: "Watchlist", tracked: false }] }];

  it("carries the offer's reader back from the track action, read afresh after the rollback", async () => {
    ctx.sql = fullWorkspace;
    const result = await trackBillAction("acme", LIST, BILL, "/bills");
    expect(result.ok).toBe(false);
    expect(freeLimitPlan(result.message)).toBe("advocate");
    expect(result.upgrade).toEqual({ slug: "acme", viewer: { owner: true, billing: null } });
    ctx.role = "editor";
    expect((await trackBillAction("acme", LIST, BILL, "/bills")).upgrade).toEqual({ slug: "acme", viewer: { owner: false, billing: null } });
    // Any other refusal brings no offer.
    ctx.role = "viewer";
    const other = await trackBillAction("acme", LIST, BILL, "/bills");
    expect(other.ok).toBe(false);
    expect(other.upgrade).toBeUndefined();
  });

  it("shows the Advocate offer under the button after the real refusal, and clears it on success", async () => {
    ctx.sql = fullWorkspace;
    hooks.fake = true;
    hooks.state = null;
    hooks.set = (v) => {
      hooks.state = v;
    };
    const draw = () => elements(TrackButton({ billId: BILL, identifier: "HB 1427", back: "/bills", workspaces }));
    const first = draw();
    expect(first.some((e) => e.type === LimitUpgrade)).toBe(false);
    const onToggle = first.find((e) => e.type === PickButton)!.props.onToggle as (k: string, c: boolean) => Promise<TrackResult>;
    const result = await onToggle(`acme/${LIST}`, true);
    expect(result.ok).toBe(false);
    const offer = draw().find((e) => e.type === LimitUpgrade);
    expect(offer).toBeDefined();
    hooks.fake = false;
    const html = renderToStaticMarkup(offer!);
    expect(html).toContain('<input type="hidden" name="plan" value="advocate"/>');
    expect(html).toContain("Upgrade to Advocate</button>");
    hooks.fake = true;
    // A later success takes the offer away.
    ctx.sql = (q) => (/count\(distinct bill_id\)/.test(q) ? [{ count: 3, present: [] }] : /insert into/.test(q) ? [{ id: "item-1" }] : fullWorkspace(q));
    expect((await onToggle(`acme/${LIST}`, true)).ok).toBe(true);
    expect(draw().some((e) => e.type === LimitUpgrade)).toBe(false);
  });
});

describe("New list forms know their reader", () => {
  it("passes the role and the owner's billing row from the folder tree and a client's empty folder", () => {
    for (const path of ["app/w/[ws]/layout.tsx", "app/w/[ws]/clients/[id]/page.tsx"]) {
      const src = source(path);
      expect(src, path).toMatch(/<NewListForm[\s\S]*?viewer=\{\{ owner: ws\.role === "owner", billing(?:: data\.billing)? \}\}/);
      expect(src, path).toMatch(/tx\.ws\.plan === "public" && tx\.ws\.role === "owner" \? (?:await )?billingFor\(tx\)/);
    }
  });
});

describe("gated pages", () => {
  it("offers Team on the Free and Advocate dashboard and on scheduled reports", () => {
    const insights = source("app/w/[ws]/insights/page.tsx");
    expect(insights).toMatch(/<UpgradePrompt[\s\S]*?targetPlan="team"/);
    expect(insights).not.toContain("settings#billing");
    const reports = source("app/w/[ws]/reports/(index)/page.tsx");
    expect(reports).toMatch(/<UpgradePrompt[\s\S]*?targetPlan="team"/);
    // Outside the Save a report form, which would otherwise nest a form.
    expect(reports.indexOf("<UpgradePrompt")).toBeLessThan(reports.indexOf('<Section id="save-report"'));
    // The offer names the plans; the When field's help does not repeat it (design spec section 10).
    expect(reports).toContain('scheduled ? undefined : "On demand only."');
    expect(reports).not.toContain("Scheduled reports are available on the Team and Firm plans");
  });

  it("reads billing only for an owner, one row, and no new count on a gated page", () => {
    for (const path of ["app/w/[ws]/insights/page.tsx", "app/w/[ws]/reports/(index)/page.tsx", "app/w/[ws]/(home)/page.tsx"]) {
      const src = source(path);
      expect(src, path).toMatch(/role === "owner"[^\n]*billingFor\(tx\)|offered \? await billingFor\(tx\)/);
    }
  });
});
