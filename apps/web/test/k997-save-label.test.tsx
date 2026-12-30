// K-997: the Save control says what it does to everyone, keeps the bill number for screen readers,
// and repeats "in this browser" no more than once.
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";
import type { SavedBill } from "@/lib/localShortlist";

const held = vi.hoisted(() => ({ bills: [] as SavedBill[] }));
vi.mock("@/lib/localShortlist", async (orig) => ({ ...(await orig<object>()), serverShortlist: () => held.bills }));

import { LocalShortlist } from "@/components/LocalShortlist";
import { COPY } from "@/lib/alertEventCopy";

const bill: SavedBill = {
  billId: "00000000-0000-4000-8000-000000000001",
  identifier: "HB 1001",
  title: "Concerning housing",
  href: "/bills/wa/2027-2028/hb-1001",
};

describe("the Save label (K-997)", () => {
  it("shows Save in this browser, and names the bill to screen readers without saying it twice", () => {
    held.bills = [];
    const html = renderToStaticMarkup(<LocalShortlist signedIn={false} bill={bill} />);
    const text = html.replace(/<[^>]+>/g, "");
    expect(COPY.saveButton).toBe("Save in this browser");
    expect(text).toBe("Save in this browser: HB 1001");
    expect(text.match(/in this browser/gi)).toHaveLength(1);
    // Track stays the only filled button; Save stays the plain pill.
    expect(html).toContain('class="btn js-only"');
    expect(html).not.toContain("primary");
  });
});
