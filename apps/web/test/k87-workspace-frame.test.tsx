// K-87 workspace frame (F-32, F-40, N-13): the folder tree lists the Dashboard and Amendment
// drafts on every plan, the workspace picker has the account bar and a way back, and the phone
// folder drawer is a dialog with a Close button.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import { siteCss } from "./k377-css";

vi.mock("next/navigation", () => ({ usePathname: () => "/w/x" }));
const { WorkspaceFrame, FoldersButton, DRAWER_MEDIA } = await import("@/components/WorkspaceFrame");
const { MODAL_OPEN } = await import("@/components/Keyboard");
const { AccountBar } = await import("@/components/AccountBar");

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

describe("folder tree (design spec section 7)", () => {
  it("lists the Dashboard and Amendment drafts whatever the plan", () => {
    const src = read("app/w/[ws]/layout.tsx");
    expect(src).not.toMatch(/ws\.plan === "firm" \|\| tree\.draftCount/);
    expect(src).not.toMatch(/ws\.plan === "team" \|\| ws\.plan === "firm"/);
    expect(src).toContain('href={`${base}/insights`}');
    expect(src).toContain('href={`${base}/drafts`}');
  });
});

describe("account bar and workspace picker (F-40)", () => {
  it("has search, the public site, and Sign out", () => {
    const html = renderToStaticMarkup(<AccountBar />);
    expect(html).toContain('href="/"');
    expect(html).toContain('action="/auth/sign-out"');
    expect(html).toContain("Sign out");
  });

  it("frames the picker with the account bar and breadcrumbs back to Kestrel", () => {
    const src = read("app/w/page.tsx");
    // The bar carries the alert bell's unread count (decision 0132).
    // The picker's bar also names the site on its left (K-198), so it has a child.
    // K-434 (decision 0492): the bar also passes the user, the key of the bell's client cache.
    expect(src).toContain("<AccountBar unread={unread} user={userId} profile={profile}>");
    expect(src).toContain('className="ws-bar-brand"');
    expect(src).toContain('crumbs="Kestrel / Your workspaces"');
    expect(read("app/w/[ws]/layout.tsx")).toContain("<AccountBar unread={unread} user={userId} profile={profile}");
  });
});

describe("phone folder drawer (N-13)", () => {
  it("has a Close button and is no dialog while closed", () => {
    const html = renderToStaticMarkup(
      <WorkspaceFrame tree={<button type="button">Inbox</button>}>
        <FoldersButton label="Workspace" />
      </WorkspaceFrame>,
    );
    expect(html).toContain("Close folders");
    expect(html).not.toContain('role="dialog"');
  });

  it("becomes a modal dialog when open, and the Close button is shown only in the drawer", () => {
    const src = read("components/WorkspaceFrame.tsx");
    expect(src).toContain('role={open ? "dialog" : undefined}');
    expect(src).toContain("aria-modal={open ? true : undefined}");
    const css = siteCss();
    expect(css).toMatch(/\.tree-open, \.tree-scrim, \.tree-close \{ display: none; \}/);
    expect(css).toMatch(/\(scripting: enabled\) \{\s*\.tree-open[^}]*\}\s*\.tree-close \{ display: flex;/);
  });
});

describe("drawer review fixes", () => {
  it("makes the shortcuts stand down while the drawer is a modal dialog", () => {
    expect(MODAL_OPEN).toBe('dialog[open], [aria-modal="true"]');
    // K-448: the listener asks modalOpen, which counts a match only while it is shown; the open
    // drawer is shown, so the shortcuts still stand down for it.
    expect(read("components/Keyboard.tsx")).toContain("if (modalOpen(document)) return;");
  });

  it("closes the drawer when the page widens past the drawer width", () => {
    // K-434 (decision 0492): the tree is a sheet at 900 px and below, so the bar stays on top at 768 px.
    expect(DRAWER_MEDIA).toBe("(max-width: 900px)");
    // The same breakpoint as the drawer rules, so the modal state ends where the drawer does.
    expect(siteCss()).toContain(`@media ${DRAWER_MEDIA} and (scripting: enabled)`);
    const src = read("components/WorkspaceFrame.tsx");
    expect(src).toContain("window.matchMedia(DRAWER_MEDIA)");
    expect(src).toMatch(/if \(!e\.matches\) setOpen\(false\)/);
  });

  it("shows only the plan note on a dashboard the worker does not compute", () => {
    const src = read("app/w/[ws]/insights/page.tsx");
    // The note returns before any count is read, so no false zero shows.
    const early = src.indexOf("if (!paid) {");
    expect(early).toBeGreaterThan(0);
    expect(src.indexOf("tracked bill")).toBeGreaterThan(early);
    expect(src.slice(early, src.indexOf("tracked bill"))).toContain("Workspace dashboards require a Team or Firm plan.");
  });
});
