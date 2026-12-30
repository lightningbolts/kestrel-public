// K-1225 (decision 0993): the one Track and Follow control. What its menu holds with one workspace
// and with several, how the alert rows save, and which names a lobbying search lists.
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { elements, harness, render, settle, text } from "./k435-hooks";
import type { AlertSetting, PanelPlace } from "@/lib/follow/panel";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));
const sent = vi.hoisted(() => ({ saves: [] as { slug: string; setting: AlertSetting; answer: (r: { ok: boolean; message: string }) => void }[] }));
vi.mock("@/lib/actions/follow", () => ({
  followPanelAction: async () => ({ places: [], note: null }),
  setFollowAction: async () => ({ ok: true, message: "" }),
  saveAlertAction: (slug: string, _k: string, _t: string, setting: AlertSetting) =>
    new Promise((answer) => sent.saves.push({ slug, setting, answer })),
}));
vi.mock("@/lib/actions/track", () => ({}));

const { AlertRows } = await import("@/components/AlertRows");
const { PickButton } = await import("@/components/PickButton");
const { TrackButton } = await import("@/components/TrackButton");
const { FollowButton } = await import("@/components/FollowButton");
const { targetPanel } = await import("@/lib/follow/panel");
const { lobbyNames } = await import("@/lib/data/lobbyingPublic");

type Pick = Parameters<typeof PickButton>[0];
const pickOf = <P,>(component: (p: P) => ReactNode, props: P) =>
  elements(render(component, props)).find((e) => e.type === PickButton)!.props as unknown as Pick;

beforeEach(() => {
  harness.reset();
  sent.saves = [];
});

const base = { plan: "firm" as const, role: "owner" as const, canEdit: true };
const track = (over: Partial<Parameters<typeof TrackButton>[0]> = {}) =>
  pickOf(TrackButton, {
    billId: "bill-1",
    identifier: "HB 1",
    back: "/bills",
    workspaces: [
      { ...base, slug: "a", name: "Alpha", lists: [{ id: "l1", name: "Main", tracked: true }] },
      { ...base, slug: "b", name: "Beta", lists: [{ id: "l2", name: "Watch", tracked: true }] },
      { ...base, slug: "c", name: "Gamma", canEdit: false, role: "viewer" as never, lists: [{ id: "l3", name: "Read only", tracked: true }] },
    ],
    ...over,
  });

describe("tracking in several workspaces", () => {
  it("names each workspace's page in the menu, and leaves out the one already open", () => {
    const p = track();
    expect(p.links!(["a/l1", "b/l2"])).toEqual([
      { href: "/w/a/bills/bill-1", label: "Open in Alpha" },
      { href: "/w/b/bills/bill-1", label: "Open in Beta" },
    ]);
    expect(p.links!(["a/l1"])).toEqual([{ href: "/w/a/bills/bill-1", label: "Open in workspace" }]);
    harness.reset();
    expect(track({ here: "a" }).links!(["a/l1", "b/l2"])).toEqual([{ href: "/w/b/bills/bill-1", label: "Open in workspace" }]);
  });

  it("shows a list the reader cannot change as checked and fixed", () => {
    const gamma = track().groups.find((g) => g.heading.includes("Gamma"))!;
    expect(gamma.items).toEqual([{ key: "c/l3", label: "Read only", checked: true, fixed: true }]);
  });
});

describe("the button itself", () => {
  const props = (checked: boolean, over: Partial<Pick> = {}): Pick => ({
    idle: "Follow",
    active: "Following",
    stop: "Unfollow",
    what: "Acme",
    groups: [{ heading: "Follow in", items: [{ key: "a", label: "Alpha", checked }] }],
    onToggle: vi.fn(async () => ({ ok: true, message: "" })),
    ...over,
  });
  const html = (p: Pick) => {
    harness.reset();
    return renderToStaticMarkup(<>{render(PickButton, p)}</>);
  };

  it("holds both words in one cell and draws nothing else, on or off, so nothing beside it moves", () => {
    for (const on of [false, true]) {
      const out = html(props(on));
      expect(out).toContain('<span class="swap">');
      expect(out).toContain("Follow</span>");
      expect(out).toContain("✓ Following</span>");
      expect(out.match(/<button/g)).toHaveLength(1);
      expect(out).not.toMatch(/<a |pick-menu/);
    }
  });

  it("sends nothing for a check the reader's role cannot change", () => {
    const p = props(true, { groups: [{ heading: "Follow in", items: [{ key: "a", label: "Alpha", checked: true, fixed: true }] }] });
    const all = () => elements(render(PickButton, p));
    (all().find((e) => e.type === "button")!.props.onClick as () => void)();
    const row = all().find((e) => e.props.role === "menuitemcheckbox")!;
    expect(row.props["aria-disabled"]).toBe(true);
    (row.props.onClick as () => void)();
    expect(p.onToggle).not.toHaveBeenCalled();
    expect(all().some((e) => e.props.role === "menuitem" && text(e) === "Unfollow")).toBe(false);
  });

  it("keeps a check the reader changed when only the names arrive", async () => {
    const nameless = props(false, { groups: [{ heading: "Follow in", items: [{ key: "a", label: "Workspace", checked: false }] }] });
    (elements(render(PickButton, nameless)).find((e) => e.type === "button")!.props.onClick as () => void)();
    await settle();
    const named = props(false);
    render(PickButton, named);
    expect(elements(render(PickButton, named)).find((e) => e.type === "button")!.props["aria-label"]).toBe("Following: Acme");
  });
});

// K-1228 (decision 0996): the button never waits for the server.
describe("presses while a change is on its way", () => {
  type Answer = Awaited<ReturnType<Pick["onToggle"]>>;
  function mount(keys: Record<string, boolean>) {
    const calls: { key: string; checked: boolean; answer: (r: Answer) => void }[] = [];
    const p: Pick = {
      idle: "Follow", active: "Following", stop: "Unfollow", what: "Acme",
      groups: [{ heading: "Follow in", items: Object.entries(keys).map(([key, checked]) => ({ key, label: key, checked })) }],
      onToggle: (key, checked) => new Promise((answer) => calls.push({ key, checked, answer })),
    };
    const all = () => elements(render(PickButton, p));
    const main = () => all().find((e) => e.type === "button")!;
    const click = (e: ReturnType<typeof main>, event?: object) => (e.props.onClick as (e?: object) => void)(event);
    return {
      calls,
      main: (event?: object) => click(main(), event),
      row: (label: string) => click(all().find((e) => String(e.props.role).startsWith("menuitem") && text(e) === label)!),
      open: () => all().some((e) => e.props.role === "menu"),
      says: () => main().props["aria-label"],
      busy: () => all().some((e) => e.props["aria-disabled"]),
      checks: () => all().filter((e) => e.props.role === "menuitemcheckbox").map((e) => e.props["aria-checked"]),
      toast: () => all().find((e) => typeof e.props.message === "string")?.props.message,
    };
  }

  it("stays live, and sends the last press after the first is answered", async () => {
    const b = mount({ a: false });
    b.main();
    expect([b.says(), b.busy()]).toEqual(["Following: Acme", false]);
    b.main();
    b.row("Unfollow");
    expect(b.says()).toBe("Follow: Acme");
    expect(b.calls).toHaveLength(1);
    // The made workspace has a new key: the waiting press goes to it, and only the last word is said.
    b.calls[0]!.answer({ ok: true, message: "Following Acme", key: "made" });
    await settle();
    expect([b.calls.length, b.calls[1]!.key, b.calls[1]!.checked, b.toast()]).toEqual([2, "made", false, undefined]);
    b.calls[1]!.answer({ ok: true, message: "Stopped following" });
    await settle();
    expect([b.says(), b.toast()]).toEqual(["Follow: Acme", "Stopped following"]);
  });

  it("sends nothing more when the reader ends where the sent change does", async () => {
    const b = mount({ a: false, b: false });
    b.main();
    b.row("a");
    b.row("a");
    b.row("a");
    // The other row is pressed and pressed back before it was sent.
    b.row("b");
    expect(b.checks()).toEqual([true, true]);
    b.row("b");
    b.calls[0]!.answer({ ok: true, message: "Following Acme" });
    await settle();
    expect(b.calls).toHaveLength(1);
    expect(b.checks()).toEqual([true, false]);
  });

  it("puts back only the refused change, and sends the others", async () => {
    const b = mount({ a: false, b: false });
    b.main();
    b.row("a");
    b.row("b");
    b.calls[0]!.answer({ ok: false, message: "No" });
    await settle();
    expect([b.checks(), b.toast()]).toEqual([[false, true], "No"]);
    b.calls[1]!.answer({ ok: true, message: "Yes" });
    await settle();
    expect(b.checks()).toEqual([false, true]);
  });

  it("takes a double click as one press, so the menu does not open over what it turned on", () => {
    const b = mount({ a: false });
    b.main({ detail: 1 });
    b.main({ detail: 2 });
    expect([b.says(), b.open(), b.calls.length]).toEqual(["Following: Acme", false, 1]);
  });
});

describe("the Follow button", () => {
  const follow = (places: Parameters<typeof FollowButton>[0]["places"]) =>
    pickOf(FollowButton, { kind: "org", target: "o1", name: "Acme", back: "/lobbying/orgs/o1", places });

  it("offers a first workspace to a reader with none, and says so to one who can edit none", () => {
    expect(follow([]).groups[0]!.items).toHaveLength(1);
    harness.reset();
    const viewer = follow([{ slug: "a", canEdit: false, following: false }]);
    expect(viewer.groups[0]).toMatchObject({ items: [], note: "Your role in your workspaces cannot follow anything." });
  });

  it("carries no workspace name before the reader opens it", () => {
    const p = follow([{ slug: "a", canEdit: true, following: true }, { slug: "b", canEdit: true, following: false }]);
    expect(p.groups[0]!.items.map((i) => [i.label, i.checked])).toEqual([["Workspace", true], ["Workspace", false]]);
    expect(p.waiting).toBeDefined();
  });
});

describe("the alert rows", () => {
  const alert = (over: Partial<AlertSetting> = {}) =>
    targetPanel(
      "org",
      { on: true, events: ["org.filing", "org.bill"], channels: ["in_app"], cadence: "instant", ...over } as never,
      { paid: true, slack: null, namesBills: true },
    );
  const place = (slug: string, over: Partial<AlertSetting> = {}): PanelPlace => ({ slug, name: slug.toUpperCase(), canEdit: true, following: true, alert: alert(over) });
  function mount(p: PanelPlace, fold = false) {
    let now = p.alert!;
    const props = () => ({ kind: "org" as const, target: "o1", back: "/", slug: p.slug, name: p.name, alert: now, fold, note: null, onChange: (_: string, a: typeof now) => void (now = a) });
    /** Every row, with the choices, which are a part of their own, drawn in place. */
    const rows = () => {
      const top = elements(render(AlertRows, props()));
      const parts = top.filter((e) => typeof e.type === "function" && "change" in e.props);
      return [...top, ...parts.flatMap((e) => elements((e.type as (p: unknown) => ReactNode)(e.props)))].filter((e) => e.type === "button");
    };
    const press = (label: string) => (rows().find((e) => text(e).startsWith(label))!.props.onClick as () => void)();
    return { rows, press, alert: () => now };
  }

  it("changes at once, sends quick presses in order, and ends on the last", async () => {
    const m = mount(place("a"));
    m.press("Newly named bill");
    m.press("By email");
    expect(m.alert()).toMatchObject({ events: ["org.filing"], channels: ["in_app", "email"] });
    // One save at a time: the second waits for the first, and carries both changes.
    expect(sent.saves).toHaveLength(1);
    sent.saves[0]!.answer({ ok: true, message: "Alert saved" });
    await settle();
    expect(sent.saves).toHaveLength(2);
    expect(sent.saves[1]!.setting).toEqual({ on: true, events: ["org.filing"], channels: ["in_app", "email"], cadence: "instant" });
  });

  it("puts back what the server has when a save is refused", async () => {
    const m = mount(place("a"));
    m.press("Alert me");
    expect(m.alert().on).toBe(false);
    sent.saves[0]!.answer({ ok: false, message: "No" });
    await settle();
    expect(m.alert().on).toBe(true);
  });

  it("turns the alert off when its last subject goes, and starts it with everything when it had none", () => {
    const m = mount(place("a", { events: ["org.filing"] }));
    m.press("New lobbying filing");
    expect(m.alert()).toMatchObject({ on: false, events: ["org.filing"] });
    harness.reset();
    const empty = mount(place("a", { on: false, events: [], channels: [] }));
    empty.press("Alert me");
    expect(empty.alert()).toMatchObject({ on: true, events: ["org.filing", "org.bill"], channels: ["in_app"] });
  });

  it("shows one workspace's choices, and one short line for one of several", () => {
    expect(mount(place("a")).rows().every((e) => e.props.role === "menuitemcheckbox")).toBe(true);
    for (const [on, says] of [[true, "Alerts on"], [false, "Alerts off"]] as const) {
      harness.reset();
      const line = mount(place("a", { on }), true).rows()[0]!;
      expect([text(line), line.props["aria-expanded"], line.props["aria-label"]]).toEqual([says, false, `${says} in A`]);
    }
  });

  it("offers one message a day only where email or Slack can be sent", () => {
    const free = place("a");
    free.alert = targetPanel("org", { on: true, events: ["org.filing"], channels: ["in_app"], cadence: "instant" }, { paid: false, slack: null, namesBills: true });
    expect(mount(free).rows().map((e) => text(e)).join()).not.toContain("once a day");
    harness.reset();
    expect(mount(place("a")).rows().map((e) => text(e)).join()).toContain("Email once a day");
  });
});

describe("the names a lobbying search lists", () => {
  const org = (id: string, name: string, places = 10) => ({ kind: "org", id, name, places: Array.from({ length: places }), exact: true, score: 1, clients: null, solely: null });
  const filer = (id: string, name: string, clients: number | null, solely: string | null = null) => ({ kind: "filer", id, name, places: [1], exact: true, score: 1, clients, solely });
  const ids = (rows: ReturnType<typeof org | typeof filer>[], q: string) => lobbyNames(rows as ReturnType<typeof org>[], q).map((r) => r.id);

  it("lists an organization once, not once for each legislature it files in", () => {
    const own = ["tx", "wa", "or", "ca", "us"].map((s) => filer(s, s === "us" ? "ACME CORPORATION" : "Acme Corp.", 1, "acme"));
    expect(ids([...own, org("acme", "Acme Corporation")], "acme")).toEqual(["acme"]);
  });

  it("keeps a firm with other clients, and a firm hired by the organization", () => {
    expect(ids([org("v", "Venable LLP", 1), filer("us-v", "Venable LLP", 140), filer("hired", "Acme Strategies", 1, "other"), org("other", "Zed Health")], "venable")).toEqual(
      expect.arrayContaining(["v", "us-v", "hired"]),
    );
  });

  it("puts a repeated filer name after the names not yet shown, and drops neither", () => {
    expect(ids([filer("1", "John Smith", 9), filer("2", "John Smith", 5), filer("3", "John Smithers", 1)], "john")).toEqual(["1", "3", "2"]);
  });
});
