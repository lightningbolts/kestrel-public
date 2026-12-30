// K-333 (decision 0405): workspace errors stay on screen, draft links are checked, and every
// workspace item page is titled after its item.
// - The draft page never puts a stored non-http(s) version address in an href (decision 0392).
// - A refused report or draft action comes back as ?error=, and the page shows a FormAlert.
// - The workspace bill, client, draft, and list pages name the item in the tab title.
// - The reports form shows the guest-share box only once a client is picked.
// - A draft save that throws ends as "Not saved", never a "Saving" that stays.
// Pure renders and mocked actions, no database.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
  useLinkStatus: () => ({ pending: false }),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
  redirect: (url: string) => {
    throw new Error(`redirect:${url}`);
  },
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
  usePathname: () => "/",
  useSearchParams: () => null,
}));
vi.mock("next/cache", () => ({ revalidatePath: () => {}, revalidateTag: () => {} }));

const fixture = vi.hoisted(() => ({ data: null as unknown, refuse: null as Error | null }));
vi.mock("@/lib/page", () => ({
  loadWorkspace: async () => fixture.data,
  one: (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v),
}));
// The bill page's title and body share one load (K-945); its own test runs the real one.
vi.mock("@/app/w/[ws]/bills/[id]/load", async (orig) => ({
  ...(await orig<object>()),
  loadWorkspaceBill: async () => (fixture.data ? { bill: fixture.data } : null),
}));
vi.mock("@/lib/auth", async (orig) => ({
  ...(await orig<object>()),
  requireUserId: async () => "0190a1b2-c3d4-7e5f-8a9b-0000000000a1",
}));
vi.mock("@/lib/db", async (orig) => ({
  ...(await orig<object>()),
  inWorkspace: async () => {
    if (fixture.refuse) throw fixture.refuse;
    return undefined;
  },
}));

import DraftPage, { generateMetadata as draftTitle } from "@/app/w/[ws]/drafts/[id]/page";
import ReportsPage from "@/app/w/[ws]/reports/(index)/page";
import { generateMetadata as billTitle } from "@/app/w/[ws]/bills/[id]/page";
import { generateMetadata as clientTitle } from "@/app/w/[ws]/clients/[id]/page";
import { generateMetadata as listTitle } from "@/app/w/[ws]/lists/[id]/page";
import { ClientShareFields } from "@/app/w/[ws]/reports/(index)/ClientShareFields";
import { createReportAction, exportDraftAction, runReportAction } from "@/lib/actions/reports";
import { addCommentAction, rebaseAction, saveTitleAction } from "@/lib/actions/drafts";
import { ReportError } from "@/lib/data/reports";
import { DraftError } from "@/lib/data/drafts";
import { SAVE_FAILED, settle } from "@/components/DraftEditor";
import { PositionView } from "@/components/PositionEditor";
import type { BillPosition } from "@/lib/data/positions";

const WS = { id: "0190a1b2-c3d4-7e5f-8a9b-0000000000w1", slug: "acme", name: "Acme", role: "owner", canEdit: true, plan: "firm" };
const DRAFT_ID = "0190a1b2-c3d4-7e5f-8a9b-0000000000d1";
const BILL_ID = "0190a1b2-c3d4-7e5f-8a9b-0000000000b1";
const ID = "0190a1b2-c3d4-7e5f-8a9b-0000000000c1";

const root = join(__dirname, "..");
const source = (path: string) => readFileSync(join(root, path), "utf8");

function draftData(versionUrl: string | null) {
  return {
    ws: WS,
    draft: {
      id: DRAFT_ID,
      title: "Strike section 3",
      status: "drafting",
      clientId: null,
      clientName: null,
      effect: null,
      sections: {},
      lastEditorName: "Pat Lee",
      updatedAt: new Date("2026-11-30T20:00:00Z"),
      versionId: "0190a1b2-c3d4-7e5f-8a9b-0000000000v1",
      versionLabel: "Original bill",
      versionUrl,
      billId: BILL_ID,
      identifier: "HB 1000",
      billTitle: "Concerning water",
    },
    base: { sections: [], lines: [] },
    newer: { id: "0190a1b2-c3d4-7e5f-8a9b-0000000000v2", label: "Substitute bill" },
    offerers: [],
    comments: [],
    clients: [],
    exports: [],
    editable: true,
  };
}

async function renderDraft(versionUrl: string | null, query: Record<string, string> = {}) {
  fixture.data = draftData(versionUrl);
  const el = await DraftPage({
    params: Promise.resolve({ ws: WS.slug, id: DRAFT_ID }),
    searchParams: Promise.resolve(query),
  });
  return renderToStaticMarkup(el);
}

/** Every href on the page that is not a path, a fragment, or an http(s) address. */
function unsafeHrefs(html: string): string[] {
  return [...html.matchAll(/href="([^"]*)"/g)].map((m) => m[1]!).filter((h) => !/^(\/|#|https?:\/\/)/i.test(h));
}

async function redirectOf(run: () => Promise<unknown>): Promise<string> {
  try {
    await run();
  } catch (error) {
    const m = /^redirect:(.*)$/.exec((error as Error).message);
    if (m) return m[1]!;
    throw error;
  }
  throw new Error("no redirect");
}

beforeEach(() => {
  fixture.data = null;
  fixture.refuse = null;
});

describe("draft page links (U-N3)", () => {
  it("draws no href for a stored javascript: address", async () => {
    const html = await renderDraft("javascript:alert(document.cookie)");
    // (React's own form placeholder, action="javascript:throw ...", is not an href.)
    expect(html).not.toContain("alert(document.cookie)");
    expect(unsafeHrefs(html)).toEqual([]);
    // The version's name stays, as plain text.
    expect(html).toContain("Original bill");
  });

  it("draws a whole https address as a link", async () => {
    const html = await renderDraft("https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House Bills/1000.pdf");
    expect(html).toContain('href="https://lawfilesext.leg.wa.gov/biennium/2025-26/Pdf/Bills/House%20Bills/1000.pdf"');
  });

  it("asks before moving the draft onto a newer version (U-S7c)", async () => {
    const html = await renderDraft(null);
    // The first button only opens the question; it does not submit the form.
    expect(html).toMatch(/<button[^>]*type="button"[^>]*>Move to the Substitute bill<\/button>/);
    expect(html).not.toMatch(/<button[^>]*type="submit"[^>]*>Move to the Substitute bill/);
  });

  it("shows a refusal from ?error= in a FormAlert", async () => {
    const html = await renderDraft(null, { error: "Your role does not allow this change." });
    expect(html).toContain('role="alert"');
    expect(html).toContain("data-form-error");
    expect(html).toContain("Your role does not allow this change.");
  });
});

describe("refusals come back as ?error= (U-S7b)", () => {
  it("a refused report action", async () => {
    fixture.refuse = new ReportError("Scheduled reports are part of the Team and Firm plans.");
    const form = new FormData();
    form.set("name", "Weekly");
    const to = await redirectOf(() => createReportAction(WS.slug, form));
    expect(to).toMatch(/^\/w\/acme\/reports\?error=/);
    expect(decodeURIComponent(to)).toContain("Scheduled reports are part of the Team and Firm plans.");
    expect(await redirectOf(() => runReportAction(WS.slug, ID))).toMatch(/\?error=/);
    expect(await redirectOf(() => exportDraftAction(WS.slug, DRAFT_ID))).toMatch(/^\/w\/acme\/drafts\/[^?]+\?error=/);
  });

  it("a report action that succeeds is still a toast", async () => {
    expect(await redirectOf(() => runReportAction(WS.slug, ID))).toMatch(/\?done=/);
  });

  it("refused draft actions", async () => {
    fixture.refuse = new DraftError("That draft is gone or you do not have access.");
    const title = new FormData();
    title.set("title", "New title");
    expect(await redirectOf(() => saveTitleAction(WS.slug, DRAFT_ID, title))).toMatch(/\?error=/);
    const comment = new FormData();
    comment.set("body", "A note");
    expect(await redirectOf(() => addCommentAction(WS.slug, DRAFT_ID, comment))).toMatch(/\?error=[^#]*$/);
    const rebase = new FormData();
    rebase.set("versionId", "0190a1b2-c3d4-7e5f-8a9b-0000000000v2");
    expect(await redirectOf(() => rebaseAction(WS.slug, DRAFT_ID, rebase))).toMatch(/\?error=/);
  });

  it("the reports page renders a FormAlert for ?error=", async () => {
    fixture.data = { ws: WS, reports: [], runs: [], lists: [], clients: [] };
    const el = await ReportsPage({
      params: Promise.resolve({ ws: WS.slug }),
      searchParams: Promise.resolve({ error: "Pick a template from the list." }),
    });
    const html = renderToStaticMarkup(el);
    expect(html).toMatch(/<p class="error" role="alert" data-form-error="">Pick a template from the list\.<\/p>/);
  });

  it("list and domain-join refusals use ?error=, and both pages show it", () => {
    const actions = source("lib/actions/workspace.ts");
    expect(actions).not.toMatch(/redirect\(`\/w\/\$\{slug\}\?done=/);
    expect(actions).not.toMatch(/redirect\(`\/w\?done=/);
    expect(source("app/w/page.tsx")).toContain("<FormAlert message={one(query.error)} />");
    expect(source("app/w/[ws]/(home)/page.tsx")).toContain("<FormAlert message={one(query.error)} />");
  });
});

describe("tab titles name the item (U-S13)", () => {
  const params = (id: string) => ({ params: Promise.resolve({ ws: WS.slug, id }) });

  it("bill", async () => {
    fixture.data = { identifier: "HB 1000", title: "AN ACT relating to water", shortTitle: "Water rights" };
    expect((await billTitle(params(BILL_ID))).title).toBe("HB 1000, Water rights");
  });

  it("client", async () => {
    fixture.data = { id: ID, name: "Riverside Growers" };
    expect((await clientTitle(params(ID))).title).toBe("Riverside Growers");
  });

  it("draft", async () => {
    fixture.data = draftData(null).draft;
    expect((await draftTitle(params(DRAFT_ID))).title).toBe("Strike section 3");
  });

  it("list", async () => {
    fixture.data = { id: ID, name: "Session priorities", clientId: null, clientName: null };
    expect((await listTitle(params(ID))).title).toBe("Session priorities");
  });

  it("a missing item is not found", async () => {
    fixture.data = null;
    await expect(listTitle(params(ID))).rejects.toThrow("notFound");
    await expect(billTitle(params(BILL_ID))).rejects.toThrow("notFound");
    await expect(clientTitle(params("not-a-uuid"))).rejects.toThrow("notFound");
  });
});

describe("report form (U-S7d)", () => {
  const clients = [{ id: ID, name: "Riverside Growers" }];

  it("has no guest-share box with no client chosen", () => {
    const html = renderToStaticMarkup(<ClientShareFields clients={clients} />);
    expect(html).toContain("No client");
    expect(html).not.toContain('name="shared"');
  });

  it("shows the box once a client is chosen", () => {
    const html = renderToStaticMarkup(<ClientShareFields clients={clients} initial={ID} />);
    expect(html).toContain('name="shared"');
  });
});

describe("draft saves that throw (U-S6b)", () => {
  it("settle turns a thrown save into a refusal", async () => {
    await expect(settle(Promise.reject(new TypeError("Failed to fetch")))).resolves.toEqual({ ok: false, error: SAVE_FAILED });
    await expect(settle(Promise.resolve({ ok: true }))).resolves.toEqual({ ok: true });
  });

  it("the effect statement's save goes through settle", () => {
    expect(source("components/DraftEditor.tsx")).toContain("await settle(saveEffect(effectText))");
  });
});

describe("positions (U-S9e)", () => {
  const p = {
    clientId: null,
    clientName: null,
    grade: "support",
    reason: null,
    condition: null,
    draftId: DRAFT_ID,
    tags: [],
    notes: null,
    setAt: "2026-12-01 05:10:00.123+00",
    setByName: "Pat Lee",
    reviewDue: false,
    lists: [],
  } as unknown as BillPosition;

  it("says the day it was set in the legislature's zone, and links the draft", () => {
    const html = renderToStaticMarkup(
      <PositionView p={p} drafts={[{ id: DRAFT_ID, title: "Strike section 3" }]} slug={WS.slug} timeZone="America/Los_Angeles" />,
    );
    expect(html).toContain("Set Nov 30, 2026 by Pat Lee");
    expect(html).not.toContain("2026-12-01");
    expect(html).toContain(`<a href="/w/acme/drafts/${DRAFT_ID}">Strike section 3</a>`);
  });
});

describe("tables and links (L-N5a, L-N6b, T-P6d)", () => {
  it("row buttons are small", () => {
    expect(source("app/w/page.tsx")).not.toMatch(/<button className="btn primary" type="submit">/);
    // K-912 put Acknowledge behind a confirm (decision 0813); its first button stays small and
    // keeps its accessible label, which names the bill.
    const conflicts = source("app/w/[ws]/conflicts/page.tsx");
    const ack = conflicts.match(/<ConfirmButton\s+action="Acknowledge"[\s\S]*?\/>/)?.[0] ?? "";
    expect(ack).toContain('className="btn small"');
    expect(ack).toContain("label={`Acknowledge the conflict on ${f.a.identifier}`}");
    expect(source("app/w/[ws]/reports/(index)/page.tsx")).toMatch(/<SubmitButton className="btn small">\s*Run now/);
  });

  it("conflict bill numbers are bill numbers", () => {
    expect(source("app/w/[ws]/conflicts/page.tsx")).toContain('<Link className="bill-no" href={`/w/${slug}/bills/${s.billId}`}>');
  });

  it("timeline dates are not right-aligned under left-aligned headers", () => {
    expect(source("components/FolderTimeline.tsx")).not.toMatch(/<td className="num">\{(range|t\?\.)/);
  });

  it("a #new-list link opens the drawer on the field the layout draws", () => {
    expect(source("components/WorkspaceFrame.tsx")).toContain('export const NEW_LIST_ID = "new-list"');
    // The layout draws NewListForm with its default field id (K-387 moved the form there).
    expect(source("components/NewListForm.tsx")).toContain('inputId = "new-list"');
    expect(source("components/NewListForm.tsx")).toContain("<input id={inputId}");
    expect(source("app/w/[ws]/layout.tsx")).toMatch(/<NewListForm (?![^>]*inputId)[^>]*\/>/);
  });
});
