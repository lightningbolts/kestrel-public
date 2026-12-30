// K-474 (decision 0526): clicks made while a page is still on its way are queued by slot and
// replayed on the new page's link in that slot, so three quick clicks on Next move three pages,
// and the row of links still never moves.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const hold = await import("@/lib/pagerHold");

type Link = Element & { click: ReturnType<typeof vi.fn> };

// One pager whose row holds the given links; the row sits at `top` on screen.
function page(top: { value: number }, labels: string[]) {
  const links: Link[] = [];
  const row = {
    getBoundingClientRect: () => ({ top: top.value }),
    closest: () => nav,
    querySelectorAll: () => links,
  } as unknown as Element;
  const nav = { getAttribute: () => "Pages", querySelector: () => row } as unknown as Element;
  for (const label of labels) {
    links.push({ closest: () => nav, getAttribute: () => null, textContent: label, click: vi.fn() } as unknown as Link);
  }
  vi.stubGlobal("document", {
    querySelectorAll: () => [nav],
    scrollingElement: { scrollHeight: 4000 },
    body: { style: { minHeight: "" } },
  });
  vi.stubGlobal("window", { scrollBy: vi.fn((o: { top: number }) => (top.value -= o.top)) });
  return { row, links };
}

describe("quick clicks while a page is on its way", () => {
  beforeEach(() => vi.useFakeTimers());
  afterEach(() => {
    vi.runOnlyPendingTimers();
    vi.useRealTimers();
    hold.releasePager();
    vi.unstubAllGlobals();
  });

  it("queues each extra click instead of letting the router drop it", () => {
    const top = { value: 500 };
    const first = page(top, ["Newest", "Older"]);
    const older = first.links[1]!;
    hold.holdPager(older, { preventDefault: vi.fn() });
    const second = { preventDefault: vi.fn() };
    const third = { preventDefault: vi.fn() };
    hold.holdPager(older, second);
    hold.holdPager(older, third);
    expect(second.preventDefault).toHaveBeenCalled();
    expect(third.preventDefault).toHaveBeenCalled();

    // The next page arrives: the row goes back, then the queued click follows on its Older link.
    const next = page(top, ["Newest", "Older"]);
    top.value = 760;
    hold.restorePager(next.row);
    expect(top.value).toBe(500);
    vi.runOnlyPendingTimers();
    expect(next.links[1]!.click).toHaveBeenCalledTimes(1);
    expect(next.links[0]!.click).not.toHaveBeenCalled();

    // That replayed click carries the rest of the queue to the page after.
    hold.holdPager(next.links[1]!, { preventDefault: vi.fn() });
    const after = page(top, ["Newest", "Older"]);
    hold.restorePager(after.row);
    vi.runOnlyPendingTimers();
    expect(after.links[1]!.click).toHaveBeenCalledTimes(1);

    // And the queue is then empty.
    hold.holdPager(after.links[1]!, { preventDefault: vi.fn() });
    const last = page(top, ["Newest", "Older"]);
    hold.restorePager(last.row);
    vi.runOnlyPendingTimers();
    expect(last.links[1]!.click).not.toHaveBeenCalled();
  });

  it("ends the queue when the slot has no link on the new page (the last page)", () => {
    const top = { value: 500 };
    const first = page(top, ["Newest", "Older"]);
    hold.holdPager(first.links[1]!, { preventDefault: vi.fn() });
    hold.holdPager(first.links[1]!, { preventDefault: vi.fn() });
    const end = page(top, ["Newest"]);
    hold.restorePager(end.row);
    vi.runOnlyPendingTimers();
    expect(end.links[0]!.click).not.toHaveBeenCalled();
  });

  it("lets a click through on its own once the last page has been on its way too long", () => {
    const top = { value: 500 };
    const first = page(top, ["Newest", "Older"]);
    hold.holdPager(first.links[1]!, { preventDefault: vi.fn() });
    vi.advanceTimersByTime(4_500);
    vi.setSystemTime(Date.now() + 4_500);
    const late = { preventDefault: vi.fn() };
    hold.holdPager(first.links[1]!, late);
    expect(late.preventDefault).not.toHaveBeenCalled();
  });
});
