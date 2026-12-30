// K-912 (plan T2, decision 0813): deliberate friction that still works without scripts.
// - ConfirmButton renders a <noscript> confirm: a required "Yes, ..." box and a real submit, so a
//   reader without scripts confirms on purpose and is never stuck on a type="button".
// - Client conflicts: Acknowledge asks first, naming both clients and the bill, keeps its
//   accessible name, and says the acknowledgment is recorded in the audit log.
// - A list's no-script Remove shows and sends the exact count of positions it deletes.
// - Client guest visibility on positions and drafts, for no guests yet and for some.
// - Domain joining names the domain and the role people join with (viewer).
// - Mark filed names the report and its period.
// - A refused position edit shows who changed it and the way on.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

vi.mock("next/link", () => ({
  default: ({ href, children, ...rest }: { href: string; children: ReactNode }) => (
    <a href={href} {...rest}>
      {children}
    </a>
  ),
}));
vi.mock("@/lib/actions/workspace", () => ({ setPositionAction: async () => ({ ok: true }), removalImpactAction: async () => ({}) }));

import { ConfirmButton, noScriptLine } from "@/components/ConfirmButton";
import { BillTable } from "@/components/BillTable";
import { guestVisibility, PositionEditor } from "@/components/PositionEditor";
import { PositionConflict } from "@/components/PositionSelect";
import { draftShareLine } from "@/components/DraftEditor";
import { MarkFiledForm } from "@/app/w/[ws]/lobbying/MarkFiledForm";
import type { BillPosition } from "@/lib/data/positions";

const root = join(__dirname, "..");
const source = (path: string) => readFileSync(join(root, path), "utf8");
/** The markup with its <noscript> confirm taken out: what a reader with scripts gets. */
const scripted = (html: string) => html.replace(/<noscript>[\s\S]*?<\/noscript>/g, "");
const noscript = (html: string) => html.match(/<noscript>[\s\S]*?<\/noscript>/)?.[0] ?? "";

describe("the no-script confirm", () => {
  const html = renderToStaticMarkup(
    <form>
      <ConfirmButton action="Remove" thing="Pat Lee" detail="They lose access at once." />
    </form>,
  );

  it("keeps the first button a plain question opener for readers with scripts", () => {
    expect(scripted(html)).toBe(
      '<form><button type="button" class="btn small danger" aria-haspopup="dialog">Remove</button></form>',
    );
  });

  it("gives readers without scripts a required yes box and a real submit, and hides the dead button", () => {
    const fallback = noscript(html);
    expect(fallback).toContain('<input type="checkbox" required="" name="_confirmed" value="1"/> Yes, remove Pat Lee');
    expect(fallback).toContain("They lose access at once.");
    expect(fallback).toMatch(/<button type="submit" class="btn small danger">Remove<\/button>/);
    // The first button, which needs scripts, is hidden only where scripts are off.
    expect(fallback).toContain("<style>button:has(+noscript [data-confirm-noscript]){display:none}</style>");
    expect(fallback).toContain('data-confirm-noscript=""');
  });

  it("words the box as the reader's yes", () => {
    expect(noScriptLine("Turn off", "#leg-alerts")).toBe("Yes, turn off #leg-alerts");
  });

  it("gives a plain action a plain look, never the danger color", () => {
    const plain = renderToStaticMarkup(<ConfirmButton action="Acknowledge" thing="it" tone="plain" />);
    expect(plain).toContain('<button type="button" class="btn" aria-haspopup="dialog">Acknowledge</button>');
    expect(plain).toContain('<button type="submit" class="btn small primary">Acknowledge</button>');
    expect(plain).not.toContain("danger");
  });

  it("shows and sends a list's Remove the exact count without scripts, never \"all\"", () => {
    const render = (removalPositions: number) =>
      renderToStaticMarkup(
        <BillTable
          ws={{ slug: "acme", canEdit: false } as never}
          rows={[{ itemId: "i1", billId: "b1", identifier: "HB 1427", title: "A bill", position: "monitor", removalPositions } as never]}
          removeAction={(async () => undefined) as never}
        />,
      );
    const fallback = noscript(render(3));
    expect(fallback).toContain("Yes, remove HB 1427 from this list");
    expect(fallback).toContain('<input type="hidden" name="dropPositions" value="3"/>');
    expect(fallback).toContain("This is its last list and will delete 3 positions.");
    expect(fallback).not.toContain('value="all"');
    expect(fallback).not.toContain('type="checkbox" name="dropPositions"');
    // Not the last list, or no positions: the count sent is 0 and no line shows.
    const none = noscript(render(0));
    expect(none).toContain('<input type="hidden" name="dropPositions" value="0"/>');
    expect(none).not.toContain("will delete");
    expect(noscript(render(1))).toContain("This is its last list and will delete 1 position.");
    // With scripts the row's count goes with the question (K-1076), which reads nothing as it opens;
    // the field joins the form only while the question is open.
    expect(scripted(render(3))).not.toContain("dropPositions");
    expect(source("components/BillTable.tsx")).toContain("fields={{ dropPositions: String(Math.max(r.removalPositions, 0)) }}");
    expect(source("components/BillTable.tsx")).toContain("detail={removalLine(r.removalPositions) ?? NOTHING_LOST}");
    expect(source("components/ConfirmDialog.tsx")).not.toMatch(/checking|className="sk/);
    expect(source("lib/data/lists.ts")).not.toContain('"all"');
  });

  it("sends the row's position stamp with the inline menu", () => {
    expect(source("components/BillTable.tsx")).toMatch(/<PositionSelect\s+value=\{r\.position\}\s+stamp=\{r\.positionSetAt\}/);
  });
});

describe("client conflicts", () => {
  const page = source("app/w/[ws]/conflicts/page.tsx");

  it("keeps Acknowledge's accessible name on its first button", () => {
    const html = renderToStaticMarkup(
      <ConfirmButton action="Acknowledge" thing="it" className="btn small" tone="plain" label="Acknowledge the conflict on HB 1427" />,
    );
    expect(scripted(html)).toBe(
      '<button type="button" class="btn small" aria-label="Acknowledge the conflict on HB 1427" aria-haspopup="dialog">Acknowledge</button>',
    );
  });

  it("asks before Acknowledge, naming both clients and the bill", () => {
    expect(page).toMatch(/<ConfirmButton\s+action="Acknowledge"\s+thing=\{ackThing\(f\.a, f\.b\)\}/);
    expect(page).toContain("return `the conflict between ${clients} on ${bills}`;");
    expect(page).toContain("`${a.clientName} and ${b.clientName}`");
    expect(page).toContain("`${a.identifier} and ${b.identifier}`");
    expect(page).not.toContain("<SubmitButton");
  });

  it("says the acknowledgment is recorded in the audit log, before and after", () => {
    expect(page).toContain('detail="Recorded in audit log."');
    expect(page).toContain('<div className="note">Recorded in audit log.</div>');
    const html = renderToStaticMarkup(
      <ConfirmButton
        action="Acknowledge"
        thing="the conflict between Acme Health and Beta Insurance on HB 1427"
        className="btn small"
        tone="plain"
        detail="Recorded in audit log."
      />,
    );
    expect(noscript(html)).toContain("Yes, acknowledge the conflict between Acme Health and Beta Insurance on HB 1427");
    expect(noscript(html)).toContain("Recorded in audit log.");
  });
});

const position = (over: Partial<BillPosition> = {}): BillPosition => ({
  clientId: "c1",
  clientName: "Acme Health",
  lists: ["Acme bills"],
  grade: "support",
  reason: null,
  condition: null,
  draftId: null,
  tags: [],
  notes: null,
  setAt: "2027-02-01 10:00:00.123456+00",
  setByName: "Pat",
  reviewDue: true,
  guestCount: 0,
  ...over,
});

describe("client guest visibility", () => {
  it("names the client even with no guests yet, and says later guests will see it", () => {
    expect(guestVisibility("Acme Health", 0)).toBe(
      "Shared with Acme Health client guests (none yet; guests added later will see this).",
    );
    expect(guestVisibility("Acme Health", 2)).toBe(
      "Shared with Acme Health client guests (currently 2 guests; future guests will also see this).",
    );
    expect(guestVisibility("Acme Health", 1)).toContain("(currently 1 guest;");
    expect(guestVisibility(null, 3)).toBeNull();
  });

  it("shows the line on a client's position editor and not on the workspace's own", () => {
    const edit = (p: BillPosition) =>
      renderToStaticMarkup(<PositionEditor p={p} label="Position" drafts={[]} save={async () => null} markReviewed={async () => {}} />);
    expect(edit(position())).toContain("Shared with Acme Health client guests (none yet; guests added later will see this).");
    expect(edit(position({ guestCount: 2 }))).toContain("(currently 2 guests; future guests will also see this)");
    expect(edit(position({ clientId: null, clientName: null }))).not.toContain("data-guest-visibility");
  });

  it("gives the draft page's share confirm the draft's client and that client's guest count", () => {
    const page = source("app/w/[ws]/drafts/[id]/page.tsx");
    expect(page).toContain("canDraft(tx.ws) && draft.clientId ? await clientGuestCount(tx, draft.clientId) : undefined");
    expect(page).toMatch(/<DraftStatusSelect[\s\S]*?clientName=\{draft\.clientName\}\s+guestCount=\{guestCount\}\s+\/>/);
  });

  it("names the client's guests for a shared draft", () => {
    expect(draftShareLine("Acme Health", 0)).toBe("Shared with Acme Health client guests (none yet; guests added later will see this).");
    expect(draftShareLine("Acme Health", 3)).toBe(
      "Shared with Acme Health client guests (currently 3 guests; future guests will also see this).",
    );
    expect(draftShareLine(null)).toBe("Shared with the client's guests, including guests added later.");
    // Choosing "Shared with the client" asks before anything is sent.
    expect(source("components/DraftEditor.tsx")).toMatch(/if \(next === SHARED && saved !== SHARED\) \{\s+setError\(null\);\s+setAsking\(true\);\s+return;/);
  });
});

describe("position conflicts", () => {
  it("sends the stamp of the position shown with Mark reviewed, and of the one the form opened on with a save", () => {
    const html = renderToStaticMarkup(
      <PositionEditor p={position()} label="Position" drafts={[]} save={async () => null} markReviewed={async () => {}} />,
    );
    const stamps = html.match(/<input type="hidden" name="expectedUpdatedAt" value="2027-02-01 10:00:00.123456\+00"\/>/g);
    // One in the Mark reviewed form, one in the edit form.
    expect(stamps).toHaveLength(2);
  });

  it("shows who changed it, with Reload, in a calm line", () => {
    const html = renderToStaticMarkup(<PositionConflict message="Pat updated this position Dec 21, 2026, 9:10 AM PST. Reload to see their change, or save again to replace it." />);
    expect(html).toBe(
      '<p class="note pos-conflict" role="alert" data-position-conflict="">Pat updated this position Dec 21, 2026, 9:10 AM PST. Reload to see their change, or save again to replace it. <a href="" class="link">Reload</a></p>',
    );
  });
});

describe("domain joining", () => {
  it("asks before turning on, naming the domain and the viewer role it joins with", () => {
    const settings = source("app/w/[ws]/settings/page.tsx");
    expect(settings).toMatch(/<ConfirmButton\s+action="Allow"\s+thing=\{`anyone with a verified @\$\{shownDomain\} email to join as a viewer`\}/);
    // The role named is the one the data layer writes.
    expect(source("lib/data/domains.ts")).toContain("values ($1, $2, 'viewer', now())");
    const html = renderToStaticMarkup(
      <form>
        <input type="hidden" name="on" value="on" />
        <ConfirmButton action="Allow" thing="anyone with a verified @acme.org email to join as a viewer" tone="plain" />
      </form>,
    );
    expect(noscript(html)).toContain("Yes, allow anyone with a verified @acme.org email to join as a viewer");
    expect(scripted(html)).toContain('<button type="button" class="btn" aria-haspopup="dialog">Allow</button>');
  });
});

describe("Mark filed", () => {
  it("asks first, naming the report and its period", () => {
    const html = renderToStaticMarkup(
      <MarkFiledForm action={async () => undefined} today="2027-03-10" who="Dana Ortiz's February 2027 report" />,
    );
    expect(scripted(html)).toContain('<button type="button" class="btn" aria-haspopup="dialog">Mark filed</button>');
    expect(scripted(html)).not.toContain('type="submit"');
    expect(noscript(html)).toContain("Yes, record Dana Ortiz&#x27;s February 2027 report as filed");
    expect(noscript(html)).toContain('<button type="submit" class="btn small primary">Record</button>');
  });
});
