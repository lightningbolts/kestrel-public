// K-1231: opening a legislature's panel moves the page once, and only for the click that opened it.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const HREF = "/dashboards/topics?q=ev&state=tx#state";
let reveal: typeof import("@/lib/topics/reveal");
let panel: HTMLElement;
let scroll: ReturnType<typeof vi.fn>;
let location: URL;
let lessMotion = false;
const push = (to: string) => void (location = new URL(to, "https://k.test"));

beforeEach(async () => {
  vi.resetModules();
  reveal = await import("@/lib/topics/reveal");
  lessMotion = false;
  push("/dashboards/topics?q=ev");
  scroll = vi.fn();
  panel = { scrollIntoView: scroll, focus: vi.fn() } as unknown as HTMLElement;
  vi.stubGlobal("window", { get location() { return location; }, matchMedia: () => ({ matches: lessMotion }) });
  vi.stubGlobal("document", { body: {}, activeElement: null, getElementById: (id: string) => (id === "state" ? panel : null) });
});

afterEach(() => vi.unstubAllGlobals());

describe("opening a state panel", () => {
  it("knows only this page's panel links", () => {
    const at = { origin: "https://k.test", pathname: "/dashboards/topics" };
    expect(reveal.revealHref(HREF, at)).toBe(HREF);
    expect(reveal.revealHref("/dashboards/topics?q=ev#bills", at)).toBeNull();
    expect(reveal.revealHref("/dashboards/topics?q=ev&state=tx", at)).toBeNull();
    expect(reveal.revealHref("/law/tx#state", at)).toBeNull();
  });

  it("glides to the skeleton, and the panel that replaces it does not move the page again", () => {
    reveal.openReveal(HREF, push);
    expect(scroll).not.toHaveBeenCalled();
    reveal.revealPanel(panel, "state");
    reveal.revealPanel(panel, "state");
    expect(scroll.mock.calls).toEqual([[{ block: "start", behavior: "smooth" }]]);
  });

  it("stays put on Back to an address with a panel", () => {
    reveal.openReveal(HREF, push);
    reveal.revealPanel(panel, "state");
    push("/dashboards/topics?q=ev&state=mt#state");
    reveal.revealPanel(panel, "state");
    expect(scroll).toHaveBeenCalledTimes(1);
  });

  it("jumps without a glide on a shared link, and for a reader who wants less motion", () => {
    push(HREF);
    reveal.revealPanel(panel, "state");
    expect(scroll).toHaveBeenLastCalledWith({ block: "start", behavior: "instant" });
    lessMotion = true;
    reveal.openReveal("/dashboards/topics?q=ev&state=mt#state", push);
    reveal.revealPanel(panel, "state");
    expect(scroll).toHaveBeenLastCalledWith({ block: "start", behavior: "instant" });
  });

  it("returns to an open panel when its state is chosen again", () => {
    push(HREF);
    const again = vi.fn();
    reveal.openReveal(HREF, again);
    expect(again).not.toHaveBeenCalled();
    expect(scroll).toHaveBeenCalledTimes(1);
  });
});
