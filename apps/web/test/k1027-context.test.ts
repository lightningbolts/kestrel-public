// K-1027 review: what a question may carry about the page. Nothing from a workspace page goes to a
// model unless the About line for that very page is on screen when the question is sent.
import { describe, expect, it } from "vitest";
import { addressOf, isPrivatePath, NO_PAGE, sendContext, staleHeading, type HeadingMark } from "@/lib/assistant/client/pageContext";
import { chatToOpen } from "@/lib/assistant/client/dock";
import { regenerateContext } from "@/components/assistant/Drawer";

const list = { type: "list" as const, id: "4b0c2f3e-7a51-4f1f-9d61-0d2f7f0e2a11", title: "Watch" };
const bill = { type: "bill" as const, id: "wa/2025-2026/SB5815", title: "SB 5815" };
const listPage = { path: "/w/acme/lists/4b0c", address: "/w/acme/lists/4b0c", subject: list };
const billPage = { path: "/bills/wa/2025-2026/sb-5815", address: "/bills/wa/2025-2026/sb-5815?tab=votes", subject: bill };

describe("the page a question carries", () => {
  it("carries a workspace page only while its About line is on screen for that page", () => {
    expect(sendContext({ shown: listPage, removed: false, current: listPage })).toEqual({ page: listPage.address, subject: list });
    expect(sendContext({ shown: listPage, removed: true, current: listPage })).toEqual(NO_PAGE);
  });

  it("carries nothing from a workspace page with no About line, not even its address", () => {
    const home = { path: "/w/acme", address: "/w/acme", subject: null };
    expect(sendContext({ shown: home, removed: false, current: home })).toEqual(NO_PAGE);
  });

  it("keeps a public page's address when it has no subject, as before", () => {
    const search = { path: "/bills", address: "/bills?q=water", subject: null };
    expect(sendContext({ shown: search, removed: false, current: search })).toEqual({ page: "/bills?q=water", subject: null });
  });

  it("carries nothing when the line was drawn for another page than the one on screen now", () => {
    // Sent right after a navigation, before the line caught up: the line still names the bill.
    expect(sendContext({ shown: billPage, removed: false, current: listPage })).toEqual(NO_PAGE);
    expect(sendContext({ shown: listPage, removed: false, current: billPage })).toEqual(NO_PAGE);
    // The page now says something else than the line.
    expect(sendContext({ shown: listPage, removed: false, current: { ...listPage, subject: { ...list, title: "Other" } } })).toEqual(NO_PAGE);
  });

  it("never names a workspace page's query", () => {
    expect(addressOf("/w/acme/lists/4b0c", "?q=client+name")).toBe("/w/acme/lists/4b0c");
    expect(addressOf("/bills", "?q=water")).toBe("/bills?q=water");
    expect(isPrivatePath("/w")).toBe(true);
    expect(isPrivatePath("/bills/wa")).toBe(false);
  });
});

describe("a heading left over from the last page", () => {
  const h1 = {} as Element;
  const mark = (path: string, heading: Element | null, text: string | null, idValue: string | null = null): HeadingMark => ({ path, heading, text, idValue });

  it("is stale while the address moved but the heading is the same element with the same words", () => {
    expect(staleHeading(mark("/bills/a", h1, "SB 5815"), mark("/w/acme/lists/4b0c", h1, "SB 5815"))).toBe(true);
  });

  it("is the new page's once its words, element or subject id changed, or on the same address", () => {
    expect(staleHeading(mark("/bills/a", h1, "SB 5815"), mark("/w/acme/lists/4b0c", h1, "Watch"))).toBe(false);
    expect(staleHeading(mark("/bills/a", h1, "SB 5815"), mark("/w/acme/lists/4b0c", {} as Element, "SB 5815"))).toBe(false);
    expect(staleHeading(mark("/bills/a", h1, "x", "1"), mark("/bills/b", h1, "x", "2"))).toBe(false);
    expect(staleHeading(mark("/bills/a", h1, "SB 5815"), mark("/bills/a", h1, "SB 5815"))).toBe(false);
    expect(staleHeading(null, mark("/bills/a", h1, "SB 5815"))).toBe(false);
  });
});

describe("Regenerate", () => {
  const asked = { page: listPage.address, subject: list };

  it("keeps the question's own public page wherever the reader is now", () => {
    const pub = { page: billPage.address, subject: bill };
    expect(regenerateContext(pub, NO_PAGE)).toEqual(pub);
  });

  it("keeps a workspace page only while its line is on screen, and otherwise names no page", () => {
    expect(regenerateContext(asked, asked)).toEqual(asked);
    expect(regenerateContext(asked, { page: billPage.address, subject: bill })).toEqual(NO_PAGE);
    expect(regenerateContext(asked, NO_PAGE)).toEqual(NO_PAGE);
  });

  it("uses the page now for a turn that recorded none", () => {
    expect(regenerateContext(undefined, asked)).toEqual(asked);
  });
});

describe("which chat an opening shows", () => {
  it("goes to a finished answer on a plain open", () => {
    expect(chatToOpen({ returning: false, unreadId: "b", currentId: "a" })).toBe("b");
  });

  it("keeps the chat it had when it comes back after a navigation, a reload or the bar", () => {
    expect(chatToOpen({ returning: true, unreadId: "b", currentId: "a" })).toBe("a");
  });

  it("keeps the current chat for a question from the page", () => {
    expect(chatToOpen({ returning: false, question: "Who sponsored it?", unreadId: "b", currentId: "a" })).toBe("a");
  });
});
