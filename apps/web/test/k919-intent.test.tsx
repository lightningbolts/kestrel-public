// K-919 (decision 0820): ?intent=track survives sign-in and never tracks anything by itself.
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const spy = vi.hoisted(() => ({ effects: [] as (() => unknown)[], act: 0, focus: 0, click: 0 }));
// The server renderer runs no effects and fills no refs, so the test collects the effects, runs
// them itself, and gives every ref a mark whose next element holds a button it can watch.
vi.mock("react", async (orig) => ({
  ...(await orig<object>()),
  useEffect: (fn: () => unknown) => void spy.effects.push(fn),
  useRef: () => ({ current: { nextElementSibling: { querySelector: () => ({ focus: () => spy.focus++, click: () => spy.click++ }) } } }),
}));
vi.mock("@/lib/actions/track", () => {
  const act = async () => {
    spy.act++;
    return { ok: true, message: "" };
  };
  return { trackBillAction: act, trackFirstAction: act, untrackBillAction: act, menuNamesAction: act };
});
vi.mock("next/navigation", () => ({ useRouter: () => ({ refresh: () => {}, push: () => {} }) }));

import { takeTrackIntent, TrackButton, withTrackIntent } from "@/components/TrackButton";
import { stageMeaning } from "@/components/StageBar";
import type { Stage } from "@/lib/stages";

const BILL = "00000000-0000-4000-8000-000000000001";
const OTHER = "00000000-0000-4000-8000-000000000002";
const HERE = "/bills/wa/2027-2028/hb-1";
const button = (workspaces: Parameters<typeof TrackButton>[0]["workspaces"], small = false) =>
  renderToStaticMarkup(<TrackButton billId={BILL} identifier="HB 1" back={HERE} workspaces={workspaces} small={small} />);

/** Open `path` with the button on it, run the page's effects, and give what the address became. */
function visit(path: string, workspaces: Parameters<typeof button>[0] = []): string[] {
  const replaced: string[] = [];
  const location = { href: `https://kestrel.test${path}` };
  vi.stubGlobal("window", {
    location,
    history: {
      replaceState: (_s: unknown, _t: string, to: string) => {
        replaced.push(to);
        location.href = `https://kestrel.test${to}`;
      },
    },
    addEventListener: () => {}, removeEventListener: () => {}, matchMedia: () => ({ matches: false }),
  });
  spy.effects.length = 0;
  button(workspaces);
  // The intent's own effect is the first: TrackIntent is drawn before the button.
  spy.effects[0]!();
  vi.runAllTimers();
  return replaced;
}

beforeEach(() => {
  vi.useFakeTimers();
  spy.act = spy.focus = spy.click = 0;
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

describe("the way through sign-in", () => {
  it("carries the intent in the return address", () => {
    const html = button(null);
    expect(html).toContain(`/sign-in?redirect_url=${encodeURIComponent(`${HERE}?intent=track`)}`);
    // A list row names its bill, so only that row answers.
    expect(button(null, true)).toContain(encodeURIComponent(`${HERE}?intent=track&track=${BILL}`));
  });

  it("keeps the address's own filters and place", () => {
    expect(withTrackIntent("/bills?state=wa#top")).toBe("/bills?state=wa&intent=track#top");
    expect(takeTrackIntent("https://kestrel.test/bills?state=wa&intent=track#top", BILL)).toBe("/bills?state=wa#top");
  });

  it("answers only its own bill, and only this intent", () => {
    expect(takeTrackIntent(`https://kestrel.test${HERE}`, BILL)).toBeNull();
    expect(takeTrackIntent(`https://kestrel.test${HERE}?intent=delete`, BILL)).toBeNull();
    expect(takeTrackIntent(`https://kestrel.test/bills?intent=track&track=${OTHER}`, BILL)).toBeNull();
  });
});

describe("arriving with the intent", () => {
  it("takes it out of the address and runs no action", () => {
    expect(visit(`${HERE}?intent=track`)).toEqual([HERE]);
    expect(spy.act).toBe(0);
  });

  it("leaves any other address alone", () => {
    expect(visit(HERE)).toEqual([]);
    expect(visit(`/bills?intent=track&track=${OTHER}`)).toEqual([]);
    expect(spy.act).toBe(0);
  });

  it("focuses the button and never clicks it, whether a click would track or open a menu", () => {
    const space = (slug: string) => ({ slug, plan: "firm" as const, role: "owner" as const, canEdit: true, lists: [{ id: `${slug}-1`, tracked: false }] });
    for (const workspaces of [[], [space("one")], [space("one"), space("two")]]) {
      spy.focus = 0;
      expect(visit(`${HERE}?intent=track`, workspaces)).toEqual([HERE]);
      expect(spy.focus).toBe(1);
    }
    // No click means no menu, so no name is asked for or shown.
    expect(spy.click).toBe(0);
    expect(spy.act).toBe(0);
  });
});

describe("a stage in plain words", () => {
  const stages: Stage[] = ["introduced", "in_committee", "passed_committee", "passed_origin", "in_second_chamber", "passed_both", "to_executive", "enacted", "vetoed", "dead"];
  it("has one sentence or two for every stage", () => {
    for (const s of stages) expect(stageMeaning(s), s).toMatch(/^[A-Z].+\.$/);
  });
  it("names the right executive and a one-chamber legislature", () => {
    expect(stageMeaning("to_executive", "us")).toContain("The President");
    expect(stageMeaning("to_executive", "dc")).toContain("The Mayor");
    expect(stageMeaning("to_executive", "wa")).toContain("The governor");
    expect(stageMeaning("passed_both", "ne", "Legislature")).not.toContain("Both chambers");
    expect(stageMeaning("passed_origin", "wa", null, true)).toContain("goes no further");
  });
});
