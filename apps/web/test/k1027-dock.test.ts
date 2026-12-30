// K-1027: the docked dialog's per-tab state, and the lines that say which page a question used.
import { describe, expect, it } from "vitest";
import { DOCK_KEY, readDock, writeDock } from "@/lib/assistant/client/dock";
import { pageMoved, turnPageLine, type TurnView } from "@/components/assistant/DrawerView";
import { clampSize, MIN_WIDTH } from "@/lib/assistant/client/resize";

function memory() {
  const map = new Map<string, string>();
  return {
    map,
    getItem: (k: string) => map.get(k) ?? null,
    setItem: (k: string, v: string) => void map.set(k, v),
    removeItem: (k: string) => void map.delete(k),
  };
}

describe("the dock's state", () => {
  it("comes back in the same tab", () => {
    const storage = memory();
    const win = { name: "" };
    writeDock(storage, win, { open: true, chat: "c1", scroll: 120, side: false });
    expect(win.name).toMatch(/^kestrel-ask:/);
    expect(readDock(storage, win)).toEqual({ open: true, minimized: false, chat: "c1", scroll: 120, side: false, model: null, editing: false, restore: "" });
    writeDock(storage, win, { scroll: 40 });
    expect(readDock(storage, win)?.scroll).toBe(40);
  });

  it("never opens in a tab that only copied the storage", () => {
    const storage = memory();
    writeDock(storage, { name: "" }, { open: true });
    expect(readDock(storage, { name: "" })).toBeNull();
    expect(readDock(storage, { name: "kestrel-ask:other" })).toBeNull();
  });

  it("forgets everything once closed, and leaves a window name it did not set", () => {
    const storage = memory();
    const win = { name: "" };
    writeDock(storage, win, { open: true });
    writeDock(storage, win, { open: false, minimized: false });
    expect(storage.map.has(DOCK_KEY)).toBe(false);
    const named = { name: "report-window" };
    writeDock(storage, named, { open: true });
    expect(named.name).toBe("report-window");
    expect(storage.map.has(DOCK_KEY)).toBe(false);
  });

  it("reads a broken entry as nothing", () => {
    const storage = memory();
    const win = { name: "kestrel-ask:abc" };
    storage.setItem(DOCK_KEY, "{not json");
    expect(readDock(storage, win)).toBeNull();
  });
});

describe("which page a question used", () => {
  const turn = (about: string | null | undefined): TurnView => ({
    id: Math.random().toString(), question: "q", steps: [], draft: "", answer: "a", checks: null,
    running: false, stopped: false, error: null, model: "m", asOf: null, about,
  });

  it("names the page on the first question and again only when it changes", () => {
    const turns = [turn("SB 5815"), turn("SB 5815"), turn("Watch"), turn(null)];
    expect(turns.map((_, i) => turnPageLine(turns, i))).toEqual(["Asked about SB 5815", null, "Asked about Watch", "Asked without a page"]);
  });

  it("says nothing for older turns that never recorded a page", () => {
    const turns = [turn(undefined), turn(undefined)];
    expect(turns.map((_, i) => turnPageLine(turns, i))).toEqual([null, null]);
  });

  it("tells the composer line when the page moved since the last question", () => {
    expect(pageMoved([turn("SB 5815")], "SB 5815")).toBe(false);
    expect(pageMoved([turn("SB 5815")], "Watch")).toBe(true);
    expect(pageMoved([], "Watch")).toBe(false);
  });
});

describe("the narrowest dialog", () => {
  it("goes to 360 px, so the page reads beside it", () => {
    expect(MIN_WIDTH).toBe(360);
    expect(clampSize({ width: 300, height: 600 }, { width: 1440, height: 900, top: 72, right: 24 }).width).toBe(360);
  });
});
