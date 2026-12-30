// K-921: Firm workspace members and admins can preview a report as a client guest before sharing,
// and the preview uses server-authorized report metadata to distinguish workspace-only, unshared,
// and client-shared reports. The production report run page supplies that context in its own test.
import { renderToStaticMarkup } from "react-dom/server";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactElement } from "react";
import { elements, harness, render, text as words } from "./k435-hooks";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));

const { ReportViewer, canPreviewAsClientGuest, guestPreviewScope } = await import("@/components/ReportViewer");
const at = new Date("2026-12-02T21:58:00Z");
const RUN = "11111111-2222-3333-4444-555555555555";
type Props = Parameters<typeof ReportViewer>[0];
const base: Props = { slug: "acme", runId: RUN, name: "Tenants weekly", at };
const member: Props = {
  ...base,
  readerRole: "admin",
  workspacePlan: "firm",
  sharedWithClient: true,
  clientName: "Washington Nurses",
};

beforeEach(() => harness.reset());

describe("who may preview as a client guest", () => {
  it("allows Firm workspace members and admins, never guests or other plans", () => {
    for (const role of ["owner", "admin", "editor", "viewer"]) {
      expect(canPreviewAsClientGuest("firm", role), role).toBe(true);
    }
    expect(canPreviewAsClientGuest("firm", "guest")).toBe(false);
    expect(canPreviewAsClientGuest("firm", null)).toBe(false);
    expect(canPreviewAsClientGuest("team", "admin")).toBe(false);
    expect(canPreviewAsClientGuest("public", "owner")).toBe(false);
    expect(canPreviewAsClientGuest(null, "admin")).toBe(false);
  });

  it("reads readerRole and workspacePlan from the server-authorized context", () => {
    const html = renderToStaticMarkup(<ReportViewer {...base} readerRole="admin" workspacePlan="firm" />);
    expect(html).toContain("What client guests can see");
  });
});

describe("what the guest preview says the guest can see", () => {
  it("distinguishes workspace-only, unshared, and client-shared reports", () => {
    expect(guestPreviewScope(false, null).scope).toBe("workspace-only");
    expect(guestPreviewScope(false, null).summary).toContain("workspace-only");
    expect(guestPreviewScope(false, null).summary).toContain("no client guest can see it");

    expect(guestPreviewScope(false, "Washington Nurses").scope).toBe("unshared");
    expect(guestPreviewScope(false, "Washington Nurses").summary).toContain(
      "not shared with Washington Nurses client guests",
    );
    expect(guestPreviewScope(false, "Washington Nurses").summary).not.toContain("They see this PDF");

    expect(guestPreviewScope(true, "Washington Nurses").scope).toBe("shared");
    expect(guestPreviewScope(true, "Washington Nurses").summary).toContain(
      "shared with Washington Nurses client guests",
    );
    expect(guestPreviewScope(true, "Washington Nurses").summary).toContain(
      "They see this PDF and its place in the Reports list for Washington Nurses.",
    );
  });

  it("draws each visibility state from the server metadata", () => {
    const scoped = (sharedWithClient: boolean, clientName: string | null) =>
      renderToStaticMarkup(
        <ReportViewer {...base} readerRole="admin" workspacePlan="firm" sharedWithClient={sharedWithClient} clientName={clientName} />,
      );

    const workspace = scoped(false, null);
    expect(workspace).toContain('data-guest-visibility="workspace-only"');
    expect(workspace).toContain("This report is workspace-only: it has no client, so no client guest can see it.");
    expect(workspace).not.toContain("They see this PDF");

    const unshared = scoped(false, "Washington Nurses");
    expect(unshared).toContain('data-guest-visibility="unshared"');
    expect(unshared).toContain("This report is not shared with Washington Nurses client guests, so they cannot see it.");
    expect(unshared).not.toContain("They see this PDF");

    const shared = scoped(true, "Washington Nurses");
    expect(shared).toContain('data-guest-visibility="shared"');
    expect(shared).toContain(
      "This report is shared with Washington Nurses client guests. They see this PDF and its place in the Reports list for Washington Nurses.",
    );
  });
});

describe("the client guest preview toggle", () => {
  it("is absent without a Firm member or admin context", () => {
    const plain = renderToStaticMarkup(<ReportViewer {...base} />);
    expect(plain).not.toContain("What client guests can see");
    expect(plain).not.toContain("pdf-guest-preview");
    const guest = renderToStaticMarkup(<ReportViewer {...base} readerRole="guest" workspacePlan="firm" />);
    expect(guest).not.toContain("What client guests can see");
    const team = renderToStaticMarkup(<ReportViewer {...base} readerRole="admin" workspacePlan="team" />);
    expect(team).not.toContain("What client guests can see");
  });

  it("shows the toggle and spells out excluded content before sharing", () => {
    const html = renderToStaticMarkup(<ReportViewer {...member} />);
    expect(html).toContain(
      '<button type="button" class="btn small js-only pdf-guest-toggle" aria-pressed="false" aria-controls="pdf-guest-preview">What client guests can see</button>',
    );
    expect(html).toContain('id="pdf-guest-preview"');
    expect(html).toContain('hidden=""');
    // K-927: the panel states the facts without claiming to be a preview.
    expect(html).not.toContain("Previewing as a client guest");
    expect(html).toContain('aria-label="What client guests can see"');
    expect(html).toContain("Internal notes");
    expect(html).toContain("other clients");
    expect(html).toContain("reports not shared with their client are not shown");
    // The existing viewer actions stay in place.
    expect(html).toContain(`href="/w/acme/reports/runs/${RUN}/inline"`);
    expect(html).toContain(`href="/w/acme/reports/runs/${RUN}/file" download=""`);
  });

  it("toggles the preview notice and pressed state on click", () => {
    const props = member;
    const find = (tree: unknown, pred: (el: ReactElement<Record<string, unknown>>) => boolean) =>
      elements(tree as never).find(pred);
    const button = (tree: unknown) => find(tree, (e) => e.type === "button" && words(e) === "What client guests can see")!;
    const panel = (tree: unknown) => find(tree, (e) => e.props.id === "pdf-guest-preview")!;

    const first = render(ReportViewer, props);
    expect(button(first).props["aria-pressed"]).toBe(false);
    expect(panel(first).props.hidden).toBe(true);
    (button(first).props.onClick as () => void)();
    const after = render(ReportViewer, props);
    expect(button(after).props["aria-pressed"]).toBe(true);
    expect(panel(after).props.hidden).toBe(false);
    (button(after).props.onClick as () => void)();
    const off = render(ReportViewer, props);
    expect(button(off).props["aria-pressed"]).toBe(false);
    expect(panel(off).props.hidden).toBe(true);
  });
});
