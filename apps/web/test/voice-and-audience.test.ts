// Decision 0078 (voice and audience): the owner-approved spec changes. The vote margin counts
// ayes over the line, the bill page names its external comment link and sponsors plainly, the
// public header leads a signed-in reader back to the workspace, and home and civic list the same
// 7 days of hearings that /hearings shows.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { marginSentence } from "@/lib/votes";

const WEB = join(__dirname, "..");
const read = (path: string) => readFileSync(join(WEB, path), "utf8");

describe("marginSentence", () => {
  it("counts the ayes over the line, as in the spec example", () => {
    expect(marginSentence(57 - 50)).toBe("The motion cleared that line by 7.");
  });

  it("says a motion that lands on the line met it", () => {
    expect(marginSentence(0)).toBe("The motion met that line exactly.");
  });

  it("says how far a motion fell short", () => {
    expect(marginSentence(-3)).toBe("The motion fell short by 3.");
  });

  it("says nothing with no line", () => {
    expect(marginSentence(null)).toBe("");
  });

  it("is the only margin wording on vote pages", () => {
    // The workspace vote page draws its result box from VotePanel too (K-324).
    expect(read("app/w/[ws]/votes/[id]/page.tsx")).not.toContain("margin + 1");
    for (const path of ["components/VotePanel.tsx"]) {
      const source = read(path);
      expect(source).toContain("marginSentence(margin)");
      expect(source).not.toContain("margin + 1");
    }
  });
});

describe("approved labels", () => {
  it("names the bill page's comment link and sponsors plainly", () => {
    const bill = read("app/(public)/bills/[state]/[session]/[id]/page.tsx");
    expect(bill).toContain("Open official comment form");
    expect(bill).toContain("<h3>Sponsors</h3>");
    expect(bill).not.toContain("Send to my legislators");
    expect(bill).not.toContain("Who is behind it");
    expect(read("components/PanelViews.tsx")).not.toContain("Who is behind it");
  });

  it("shows Workspace instead of Sign in to a signed-in reader", () => {
    const layout = read("app/(public)/layout.tsx");
    // K-887 (decision 0788): one verified header identity decides Workspace vs Sign in.
    expect(layout).toContain("await headerIdentity()");
    expect(layout).toContain("const signedIn = profile !== null;");
    expect(layout).toMatch(/href="\/w"[^>]*>\s*Workspace/);
    expect(layout).toMatch(/href="\/sign-in"[^>]*>\s*Sign in/);
  });

  it("lists the same 7 days of hearings on home and civic as /hearings", () => {
    for (const path of ["app/(public)/(home)/page.tsx", "app/(public)/civic/page.tsx"]) {
      const source = read(path);
      expect(source).toContain("days: 7, wholeDays: true");
      expect(source).not.toContain("14 days");
    }
  });
});
