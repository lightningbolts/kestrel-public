// K-601 (decision 0623), finding W23: the workspace picker has one create control, the New
// workspace button that opens the form as a native disclosure, and the workspaces are a ruled list
// rather than bordered cards.
import { readFileSync } from "node:fs";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({
  workspaces: [] as { slug: string; name: string; role: string; plan: string; billCount: number }[],
}));

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: unknown; prefetch?: unknown; scroll?: unknown }) => (
    <a href={href} {...{ ...rest, prefetch: undefined, scroll: undefined }}>
      {children as never}
    </a>
  ),
}));
vi.mock("next/navigation", () => ({
  usePathname: () => "/w",
  useSearchParams: () => new URLSearchParams(),
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {} }),
}));
vi.mock("@/lib/auth", () => ({
  requireUserId: async () => "user_1",
  sessionAvatar: async () => null,
  verifiedAccount: async () => null,
}));
vi.mock("@/lib/data/account", () => ({ navUser: async () => null, headerIdentity: async () => null }));
vi.mock("@/lib/data/menu", () => ({
  PLAN_NAMES: { team: "Team plan" },
  ROLE_HELP: { owner: { name: "Owner" } },
  workspaceHome: (slug: string) => `/w/${slug}`,
  workspaceMenu: async () => ({ workspaces: state.workspaces, invitations: [] }),
}));
vi.mock("@/lib/data/inbox", () => ({ unreadCount: async () => 0 }));
vi.mock("@/lib/data/domains", () => ({
  DOMAIN_COPY: { pickerHeading: "", pickerNote: "", join: "" },
  domainOf: () => "",
  fill: () => "",
  joinableWorkspaces: async () => [],
}));
vi.mock("@/lib/actions/workspace", () => ({
  acceptFromMenuAction: async () => {},
  joinByDomainAction: async () => {},
  createWorkspaceAction: async () => ({}),
}));
vi.mock("@/lib/data/newWorkspace", () => ({ slugFromName: (name: string) => name.toLowerCase() }));
vi.mock("@/lib/page", () => ({ one: (v: string | string[] | undefined) => (Array.isArray(v) ? v[0] : v) }));
vi.mock("@/components/Toast", () => ({ Toast: () => null }));
vi.mock("@/components/Keyboard", () => ({ KeyboardShortcuts: () => null }));
vi.mock("@/components/SiteFooter", () => ({ SiteFooter: () => null }));
vi.mock("@/components/AccountBar", () => ({
  AccountBar: ({ children }: { children: unknown }) => <nav>{children as never}</nav>,
}));
vi.mock("@/app/w/CreateWorkspaceForm", () => ({
  CreateWorkspaceForm: () => (
    <form>
      <button type="submit">Create workspace</button>
    </form>
  ),
}));

const { default: Picker } = await import("@/app/w/page");

async function render() {
  return renderToStaticMarkup(await Picker({ searchParams: Promise.resolve({}) }));
}

describe("the workspace picker", () => {
  it("shows a workspace as a ruled row and one closed create control", async () => {
    state.workspaces = [{ slug: "acme", name: "Acme", role: "owner", plan: "team", billCount: 12 }];
    const html = await render();
    expect(html).toContain('<ul class="ws-list">');
    expect(html).toContain('<span class="ws-row-name">Acme</span>');
    expect(html).toContain("Owner, Team plan");
    expect(html).toContain("12 bills tracked");
    expect(html).toContain('<span class="ws-row-path">/w/acme</span>');
    expect(html).not.toContain("ws-card");
    // One create control: the summary, with its form closed.
    expect(html.match(/<summary class="btn primary">New workspace<\/summary>/g)).toHaveLength(1);
    expect(html).toContain('<details class="new-workspace">');
    expect(html).not.toContain('href="#new-workspace"');
    expect(html.match(/<form/g)).toHaveLength(1);
  });

  it("starts the one create control open for a reader with no workspace yet", async () => {
    state.workspaces = [];
    const html = await render();
    expect(html).toContain("You are not in a workspace yet.");
    expect(html).toMatch(/<details class="new-workspace" open(?:="")?>/);
    expect(html.match(/<summary class="btn primary">New workspace<\/summary>/g)).toHaveLength(1);
    expect(html.match(/<form/g)).toHaveLength(1);
  });

  it("sizes the columns once for the whole list, so every row lines up (K-1240)", () => {
    const css = readFileSync(new URL("../app/styles/controls.css", import.meta.url), "utf8");
    expect(css).toMatch(/\.ws-list \{[^}]*display: grid;[^}]*grid-template-columns: minmax/);
    expect(css).toMatch(/\.ws-list > li, \.ws-row \{[^}]*grid-template-columns: subgrid/);
    // A row with columns of its own is what let them drift.
    expect(css).not.toMatch(/\.ws-row \{[^}]*grid-template-columns: (?!subgrid)/);
  });
});
