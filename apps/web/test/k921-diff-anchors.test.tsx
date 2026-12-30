// K-921: each changed hunk keeps its shareable #change-N anchor and gains a quiet one-click
// "Copy link" control. The copied address pins the from and to version ids so a later version
// cannot change which comparison it opens, and other query parameters are preserved.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { DiffView, changeAnchorUrl } from "@/components/DiffView";
import type { Hunk } from "@/lib/data/versions";

const hunks: Hunk[] = [
  { segments: [["=", "The board shall "], ["-", "consider"], ["+", "adopt"], ["=", " rules."]], old_at: [2, 30], new_at: [2, 31] },
  { segments: [["=", "Within "], ["+", "ninety days"], ["=", " of filing."]], old_at: null, new_at: null },
  { segments: [["=", "Sec. 4. "], ["-", "This act expires June 30, 2027."], ["=", " End."]], old_at: [4, 1], new_at: [4, 2] },
];

describe("per-change anchors", () => {
  it("builds the shareable address with explicit from and to ids, keeping other query parameters", () => {
    expect(
      changeAnchorUrl(3, "v1", "v2", {
        origin: "https://kestrel.test",
        pathname: "/bills/wa/2025-2026/hb-1427",
        search: "?tab=diff&from=old&to=older&keep=1",
      }),
    ).toBe("https://kestrel.test/bills/wa/2025-2026/hb-1427?tab=diff&from=v1&to=v2&keep=1#change-3");
    expect(
      changeAnchorUrl(1, "v1", "v2", { origin: "https://kestrel.test", pathname: "/w/acme/versions", search: "" }),
    ).toBe("https://kestrel.test/w/acme/versions?from=v1&to=v2#change-1");
  });

  it("keeps an id anchor on every changed hunk and gives each one a quiet Copy link button", () => {
    const html = renderToStaticMarkup(
      <DiffView
        from={{ id: "a", label: "Original Bill" }}
        to={{ id: "b", label: "Substitute Bill" }}
        hunks={hunks}
        wordsAdded={3}
        wordsRemoved={7}
      />,
    );
    for (let n = 1; n <= hunks.length; n++) {
      expect(html).toContain(`id="change-${n}"`);
      expect(html).toContain(`aria-label="Copy link to change ${n}"`);
    }
    expect(html.match(/class="btn link small hunk-copy js-only"/g)).toHaveLength(hunks.length);
    expect(html.match(/>Copy link<\/button>/g)).toHaveLength(hunks.length);
    // The existing toolbar and folding are untouched.
    expect(html).toContain('role="toolbar" aria-label="Comparison controls"');
    expect(html).toContain("Change 1 of 3");
    expect(html).not.toContain("Add note");
  });

  it("copies through the shared clipboard helper and confirms in the toast", () => {
    const src = readFileSync(join(__dirname, "..", "components", "DiffView.tsx"), "utf8");
    expect(src).toContain("copyToClipboard(changeAnchorUrl(n, from.id, to.id))");
    expect(src).toContain("showToast(copied ? `Link to change ${n} copied` : \"Could not copy link\")");
  });
});
