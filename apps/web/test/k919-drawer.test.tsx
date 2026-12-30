// K-919 (decision 0820): what the saved-bills drawer says, signed out and signed in.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { SavedBill } from "@/lib/localShortlist";

const held = vi.hoisted(() => ({ bills: [] as SavedBill[] }));
// The server draws no saved bills; here the server snapshot stands in for the browser's.
vi.mock("@/lib/localShortlist", async (orig) => ({ ...(await orig<object>()), serverShortlist: () => held.bills }));

import { LocalShortlist } from "@/components/LocalShortlist";

const bill = (n: number): SavedBill => ({
  billId: `00000000-0000-4000-8000-00000000000${n}`, identifier: `HB ${n}`, title: `Bill ${n}`, href: `/bills/wa/2027-2028/hb-${n}`,
});
const draw = (bills: SavedBill[], props: Parameters<typeof LocalShortlist>[0]) => {
  held.bills = bills;
  return renderToStaticMarkup(<LocalShortlist {...props} />);
};
const text = (html: string) => html.replace(/<[^>]+>/g, "");
const move = async () => ({ ok: true, message: "", done: [] });

describe("the saved-bills drawer", () => {
  it("draws only Save before anything is saved, and nothing on a list page", () => {
    expect(text(draw([], { signedIn: false, bill: bill(1) }))).toBe("Save in this browser: HB 1");
    expect(draw([], { signedIn: false })).toBe("");
    expect(draw([], { signedIn: true, move })).toBe("");
  });

  it("counts one saved bill without an invitation, as one Saved (1) control (K-946)", () => {
    const html = draw([bill(1)], { signedIn: false, bill: bill(1) });
    expect(text(html)).toContain("Saved (1)");
    // K-946: no second "Saved" button beside the Saved (1) disclosure.
    expect(html).not.toContain('aria-pressed="true"');
    expect(html).not.toContain(">Saved<");
    expect(html).not.toContain("/sign-up");
  });

  it("invites a free sign-up once, from two bills", () => {
    const html = draw([bill(1), bill(2)], { signedIn: false });
    expect(text(html)).toContain("Saved in this browser only. Sign up free to sync across devices and get alerts.");
    expect(html.match(/\/sign-up\?redirect_url=%2Fbills/g)).toHaveLength(1);
    expect(html).toContain('href="/bills/wa/2027-2028/hb-2"');
    expect(html).not.toContain("hl");
  });

  it("asks a signed-in reader to move them, with one button and no invitation", () => {
    const html = draw([bill(1), bill(2)], { signedIn: true, move });
    expect(text(html)).toContain("Move your 2 browser-saved bills into your Watchlist?");
    expect(text(html)).toContain("Move to Watchlist");
    expect(html).not.toContain("/sign-up");
    expect(text(draw([bill(1)], { signedIn: true, move }))).toContain("Move your 1 browser-saved bill into your Watchlist?");
  });

  it("links to the bill list where the page has no move of its own, and offers no Save", () => {
    const html = draw([bill(1)], { signedIn: true, bill: bill(1) });
    expect(html).toContain('href="/bills"');
    expect(html).not.toContain("aria-pressed");
  });
});
