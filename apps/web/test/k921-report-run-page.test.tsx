// K-921: Firm workspace report pages wire server-authorized role, plan, sharing flag, and client
// name into the client-guest preview, so each visibility state is described accurately in production.
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("next/navigation", () => ({
  notFound: () => {
    throw new Error("notFound");
  },
}));

const fixture = vi.hoisted(() => ({
  ws: null as Record<string, unknown> | null,
  file: null as Record<string, unknown> | null,
  seen: null as { slug: string; back: string } | null,
}));

vi.mock("@/lib/page", () => ({
  loadWorkspace: async (slug: string, back: string, fn: (tx: { ws: unknown }) => Promise<unknown>) => {
    fixture.seen = { slug, back };
    return fn({ ws: fixture.ws });
  },
  one: (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v),
}));
vi.mock("@/lib/data/reports", () => ({
  runFile: async () => fixture.file,
}));

import ReportRunPage from "@/app/w/[ws]/reports/runs/[id]/page";

const RUN = "11111111-2222-3333-4444-555555555555";
const AT = new Date("2026-12-02T21:58:00Z");

function workspace(role: string, plan: string) {
  return {
    id: "0190a1b2-c3d4-7e5f-8a9b-0000000000w1",
    slug: "acme",
    name: "Acme Advocacy",
    role,
    plan,
    clientId: null,
    userId: "0190a1b2-c3d4-7e5f-8a9b-0000000000u1",
    canEdit: role !== "guest" && role !== "viewer",
    canManage: role === "owner" || role === "admin",
  };
}

function runFile(sharedWithClient: boolean, clientName: string | null) {
  return {
    key: `reports/0190a1b2-c3d4-7e5f-8a9b-0000000000w1/${RUN}.pdf`,
    format: "pdf",
    filename: "Tenants-weekly-2026-12-02.pdf",
    name: "Tenants weekly",
    at: AT,
    sharedWithClient,
    clientName,
  };
}

async function renderPage(ws: ReturnType<typeof workspace>, file: ReturnType<typeof runFile>) {
  fixture.ws = ws;
  fixture.file = file;
  const page = await ReportRunPage({ params: Promise.resolve({ ws: ws.slug, id: RUN }) });
  return renderToStaticMarkup(page);
}

beforeEach(() => {
  fixture.ws = null;
  fixture.file = null;
  fixture.seen = null;
});

describe("the production report run page", () => {
  it("loads through the authorized workspace page and passes role, plan, and sharing metadata", async () => {
    const html = await renderPage(workspace("owner", "firm"), runFile(true, "Washington Nurses"));
    expect(fixture.seen).toEqual({ slug: "acme", back: `/w/acme/reports/runs/${RUN}` });
    expect(html).toContain("Tenants weekly");
    expect(html).toContain("What client guests can see");
    expect(html).toContain('data-guest-visibility="shared"');
    expect(html).toContain(
      "This report is shared with Washington Nurses client guests. They see this PDF and its place in the Reports list for Washington Nurses.",
    );
  });

  it("describes a client report that is not shared with that client's guests", async () => {
    const html = await renderPage(workspace("editor", "firm"), runFile(false, "Washington Nurses"));
    expect(html).toContain("What client guests can see");
    expect(html).toContain('data-guest-visibility="unshared"');
    expect(html).toContain("This report is not shared with Washington Nurses client guests, so they cannot see it.");
    expect(html).not.toContain("They see this PDF");
  });

  it("describes a workspace-only report as unseen by any client guest", async () => {
    const html = await renderPage(workspace("admin", "firm"), runFile(false, null));
    expect(html).toContain("What client guests can see");
    expect(html).toContain('data-guest-visibility="workspace-only"');
    expect(html).toContain("This report is workspace-only: it has no client, so no client guest can see it.");
    expect(html).not.toContain("They see this PDF");
  });

  it("keeps the preview unavailable to non-Firm plans and client guests", async () => {
    const team = await renderPage(workspace("owner", "team"), runFile(true, "Washington Nurses"));
    expect(team).not.toContain("What client guests can see");
    expect(team).not.toContain("pdf-guest-preview");
    const guest = await renderPage(workspace("guest", "firm"), runFile(true, "Washington Nurses"));
    expect(guest).not.toContain("What client guests can see");
    expect(guest).not.toContain("pdf-guest-preview");
  });
});
