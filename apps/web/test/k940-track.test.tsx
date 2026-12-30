// K-940 item 4 (decision 0841): a Track button on search results and in the command search, which
// a signed-out visitor carries through sign-in with the intent kept. The bills index already had
// one (K-919); the command search's Track link is new.
import { renderToStaticMarkup } from "react-dom/server";
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { TrackButton, takeTrackIntent } from "@/components/TrackButton";
import { trackLinkHref, withTrackIntent } from "@/lib/trackIntent";

const src = (...p: string[]) => readFileSync(join(__dirname, "..", ...p), "utf8");

describe("the Track link in the command search", () => {
  it("sends a signed-out visitor to sign-in, with the bill page and the intent as the way back", () => {
    const href = trackLinkHref("/bills/wa/2027-2028/hb-1234", false);
    const url = new URL(href, "https://kestrel.test");
    expect(url.pathname).toBe("/sign-in");
    const back = url.searchParams.get("redirect_url")!;
    expect(back).toBe("/bills/wa/2027-2028/hb-1234?intent=track");
    // The bill page answers the intent once, and drops it from the address.
    expect(takeTrackIntent(`https://kestrel.test${back}`, "any-bill-id")).toBe("/bills/wa/2027-2028/hb-1234");
  });
  it("goes straight to the workspace's bill page inside a workspace, never tracking on a GET", () => {
    expect(trackLinkHref("/w/acme/bills/abc", true)).toBe("/w/acme/bills/abc?intent=track");
    expect(src("lib", "trackIntent.ts")).not.toMatch(/fetch|action/i);
  });
  it("keeps the query and the hash of the page it returns to", () => {
    expect(withTrackIntent("/bills/wa/2027-2028/hb-1?tab=text#top")).toBe("/bills/wa/2027-2028/hb-1?tab=text&intent=track#top");
  });
  it("is drawn beside bills and what can be followed, outside the listbox option", () => {
    const dialog = src("components", "SearchDialog.tsx");
    expect(dialog).toContain('item.kind !== "bills" && !item.follow');
    expect(dialog).toMatch(/className="search-act"/);
    expect(dialog).toContain("trackLinkHref(page, workspace !== null)");
  });
});

describe("the Track button on search results", () => {
  it("is on the bills index, and signed out it links to sign-in with the intent and the bill", () => {
    expect(src("app", "(public)", "bills", "(index)", "page.tsx")).toContain("<TrackButton");
    const html = renderToStaticMarkup(
      <TrackButton billId="b1" identifier="HB 1" back="/bills?q=water" workspaces={null} small />,
    );
    const href = /href="([^"]+)"/.exec(html)![1]!.replace(/&amp;/g, "&");
    const back = new URL(href, "https://kestrel.test").searchParams.get("redirect_url")!;
    expect(back).toBe("/bills?q=water&intent=track&track=b1");
    // Only the row that named the bill answers.
    expect(takeTrackIntent(`https://kestrel.test${back}`, "b1")).toBe("/bills?q=water");
    expect(takeTrackIntent(`https://kestrel.test${back}`, "b2")).toBeNull();
  });
});
