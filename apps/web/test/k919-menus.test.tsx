// K-919 (decision 0820): what a public Track or Follow menu says before and after its reader opens
// it, and what the saved-bills drawer says when the browser refuses a removal.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { elements, harness, render, settle, text } from "./k435-hooks";
import type { SavedBill } from "@/lib/localShortlist";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));
const names = vi.hoisted(() => ({ calls: 0, fail: false }));
vi.mock("@/lib/actions/track", () => ({
  menuNamesAction: async () => {
    names.calls++;
    if (names.fail) throw new Error("offline");
    return { workspaces: { a: "Zebra Quartz LLP", b: "Yellow Onyx PAC" }, lists: { l1: "Falcon Merger", l2: "Heron Appeal" } };
  },
}));
vi.mock("@/lib/actions/follow", () => ({
  followPanelAction: async () => {
    names.calls++;
    const place = (slug: string, name: string, following: boolean) => ({ slug, name, following, canEdit: true, alert: null });
    return { places: [place("a", "Zebra Quartz LLP", false), place("b", "Yellow Onyx PAC", true)], note: null };
  },
}));
const shelf = vi.hoisted(() => ({ bills: [] as SavedBill[], allow: true }));
vi.mock("@/lib/localShortlist", async (orig) => ({
  ...(await orig<object>()),
  readShortlist: () => shelf.bills,
  removeBills: () => shelf.allow,
}));

const { PickButton } = await import("@/components/PickButton");
const { TrackButton } = await import("@/components/TrackButton");
const { FollowButton } = await import("@/components/FollowButton");
const { LocalShortlist } = await import("@/components/LocalShortlist");
const { Toast } = await import("@/components/Toast");

const PRIVATE = /Zebra Quartz|Yellow Onyx|Falcon Merger|Heron Appeal/;
type Slots = typeof harness.slots;

/** Draws a button and the PickButton inside it, each with its own state, as React keeps them. */
function mount<P>(component: (props: P) => ReactNode, props: P) {
  let outer: Slots = [];
  let inner: Slots = [];
  const pick = () => {
    harness.slots = outer;
    const p = elements(render(component, props)).find((e) => e.type === PickButton)!.props as Parameters<typeof PickButton>[0];
    outer = harness.slots;
    harness.slots = inner;
    render(PickButton, p); // A render that set state runs again before it shows.
    const tree = render(PickButton, p);
    inner = harness.slots;
    return tree;
  };
  return { tree: pick, press: () => (elements(pick()).find((e) => e.type === "button")!.props.onClick as () => void)() };
}

const base = { plan: "firm" as const, role: "owner" as const, canEdit: true };
const track = () =>
  mount(TrackButton, {
    billId: "bill-1", identifier: "HB 1", back: "/bills",
    workspaces: [{ ...base, slug: "a", lists: [{ id: "l1", tracked: false }] }, { ...base, slug: "b", lists: [{ id: "l2", tracked: true }] }],
  });
const follow = () =>
  mount(FollowButton, { kind: "person", target: "p1", name: "Rep. Ada", back: "/reps", places: [{ slug: "a", canEdit: true, following: false }, { slug: "b", canEdit: true, following: true }] });

beforeEach(() => {
  harness.reset();
  names.calls = 0;
  names.fail = false;
  shelf.allow = true;
});

describe("a public menu's names", () => {
  it("are asked for only when the reader opens the menu, then shown in it", async () => {
    for (const [menu, shown, loading] of [
      [track(), ["Zebra Quartz LLP", "Falcon Merger", "Yellow Onyx PAC", "Heron Appeal"], "Loading your lists"],
      [follow(), ["Zebra Quartz LLP", "Yellow Onyx PAC"], "Loading your workspaces"],
    ] as const) {
      names.calls = 0;
      expect(text(menu.tree())).not.toMatch(PRIVATE);
      expect(names.calls).toBe(0);
      menu.press();
      expect(text(menu.tree())).toContain(loading);
      expect(text(menu.tree())).not.toMatch(PRIVATE);
      expect(elements(menu.tree()).some((e) => e.props.role === "menuitemcheckbox")).toBe(false);
      await settle();
      for (const name of shown) expect(text(menu.tree())).toContain(name);
      const checks = elements(menu.tree()).filter((e) => e.props.role === "menuitemcheckbox").map((e) => e.props["aria-checked"]);
      expect(checks).toEqual([false, true]);
      // Closing and opening again asks no more.
      menu.press();
      menu.press();
      expect(names.calls).toBe(1);
    }
  });

  it("can be asked for again after a failure", async () => {
    const menu = track();
    names.fail = true;
    menu.press();
    await settle();
    expect(text(menu.tree())).toContain("Your lists did not load");
    names.fail = false;
    menu.press();
    menu.press();
    await settle();
    expect(text(menu.tree())).toContain("Falcon Merger");
  });
});

describe("a removal the browser refuses", () => {
  const bill: SavedBill = { billId: "00000000-0000-4000-8000-000000000001", identifier: "HB 1", title: "Bill", href: "/bills/wa/2027-2028/hb-1" };
  const draw = (props: Parameters<typeof LocalShortlist>[0]) => elements(render(LocalShortlist, props));
  const said = (props: Parameters<typeof LocalShortlist>[0]) => draw(props).find((e) => e.type === Toast)?.props.message;
  const click = (props: Parameters<typeof LocalShortlist>[0], label: string) =>
    (draw(props).find((e) => e.type === "button" && text(e).startsWith(label))!.props.onClick as () => void)();

  beforeEach(() => {
    shelf.bills = [bill];
  });

  it("is never reported as done, from the drawer's Remove (K-946: the saved bill has one control)", () => {
    const props = { signedIn: false, bill };
    shelf.allow = false;
    harness.reset();
    click(props, "Remove");
    expect(said(props)).toBe("This browser did not allow the change, so HB 1 is still saved.");
  });

  it("is added to what a move says", async () => {
    const props = { signedIn: true, move: async () => ({ ok: true, message: "Moved 1 bill into your Watchlist.", done: [bill.billId] }) };
    shelf.allow = false;
    click(props, "Move to Watchlist");
    await settle();
    expect(said(props)).toBe("Moved 1 bill into your Watchlist. This browser did not allow the change, so they are still saved here too.");
  });
});
