// K-827: plain words in on-device answers, and an Ask panel that opens in place after a reload.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";
import { plainAnswer } from "@/lib/assistant/onDevice/plain";

const web = join(__dirname, "..");
const read = (path: string) => readFileSync(join(web, path), "utf8");

describe("plain words in an on-device answer", () => {
  it("says a stage by its label", () => {
    expect(plainAnswer("New York bill A 11560 enacts the responsible data center development act. It is currently in the to_executive stage."))
      .toBe("New York bill A 11560 enacts the responsible data center development act. It is currently at the “To the governor” stage.");
    expect(plainAnswer("It passed_both chambers? No: it is in_committee.")).toBe("It passed both chambers? No: it is in committee.");
    expect(plainAnswer("It went to_executive on May 1.")).toBe("It went to the governor on May 1.");
  });

  it("names Kestrel's records instead of a tool", () => {
    const tools = ["search_people", "get_bill"];
    expect(plainAnswer("The result from search_people shows Chris Corry is a Republican.", tools))
      .toBe("Kestrel's records show Chris Corry is a Republican.");
    expect(plainAnswer("According to get_bill, it passed.", tools)).toBe("According to Kestrel's records, it passed.");
  });

  it("splits any other word joined by underscores, but leaves links and code alone", () => {
    expect(plainAnswer("The last_action_on date is May 1. See [HB 1](https://x.test/a_b) or `vote_id`."))
      .toBe("The last action on date is May 1. See [HB 1](https://x.test/a_b) or `vote_id`.");
  });
});

describe("the Ask panel opens in place", () => {
  it("reads its place, size and open state before the first paint", () => {
    const anchor = read("lib/assistant/client/anchor.ts");
    expect(anchor).toContain("useState<CSSProperties>(() => (open ? placeOf(anchor) : {}))");
    expect(anchor).toContain("useIsoLayoutEffect(() => {");
    const size = read("components/assistant/ResizeHandles.tsx");
    expect(size).toContain("sizeStorage(window.localStorage, docked).read(bounds()) : null)");
    expect(size).not.toMatch(/\buseEffect\(/);
    expect(read("components/useModal.ts")).toContain("useModalLayoutEffect(() => {");
  });

  it("finishes the shell's grow animation instead of cutting it", () => {
    const css = read("app/styles/controls.css");
    expect(css).toMatch(/\.ask-drawer\[data-settled\]\[data-continue\]\[open\]:not\(\[data-closing\]\) \{\s*animation: ask-drawer-in 260ms var\(--ease\) var\(--ask-in-delay, 0ms\) both;/);
    expect(read("components/assistant/HeaderCapsule.tsx")).toContain("openedAt={openedAt.current}");
    expect(read("components/assistant/Drawer.tsx")).toContain('"--ask-in-delay": `-${growing}ms`');
  });

  it("puts More at the end of the scrolling chat list", () => {
    const list = read("components/assistant/ChatsList.tsx");
    const more = list.indexOf('<div className="ask-chats-more">');
    expect(more).toBeGreaterThan(list.indexOf('<div className="ask-chats-list"'));
    expect(more).toBeLessThan(list.indexOf('<div className="ask-chats-toast"'));
  });
});
