// K-438 (decision 0496): two clients, one change. Client A performs each mutation in decision 0493's
// list through the real server action (its data layer stubbed, as in test/k435-in-place.test.tsx).
// The action's notice goes through the real Durable Object class to the open tabs' sockets, and
// each tab's LiveClient refreshes its page. The test checks, for every mutation:
// - client B's page shows the change within 2 s, with no navigation, and its scroll position and
//   half-typed input unchanged (the refresh re-reads; it never touches either);
// - A's own tab does not refresh again (its action already showed the change, decision 0493);
// - a client guest gets no notice about something outside their client's scope;
// - a change to the user's own things (their alerts, seen marks, bell) reaches only their other tabs;
// - every message a tab receives is the notice shape, with no row data.
// A last case drops B's socket, makes a change while B is offline, and finds that the reconnect
// refreshes once and shows it.
//
// What the browser does with router.refresh (keeping scroll, focus and typed input while new server
// components arrive) is Next's and React's behavior and is not run here: the repo has no browser in
// its tests. The page model below stands for it: a refresh re-reads the server's version, nothing
// else.
import { afterAll, afterEach, beforeAll, beforeEach, describe, expect, it, vi } from "vitest";
import { COALESCE_MS, LiveClient } from "@/lib/live/client";
import { parseNotice } from "@/lib/live/notice";
import { browserSocket, End, flush, newHub, type FakeState } from "./k438-fakes";

const WS = "bbbbbbbb-0000-4000-8000-00000000000a";
const USER_A = "aaaaaaaa-0000-4000-8000-000000000001";
const USER_B = "aaaaaaaa-0000-4000-8000-000000000002";
const GUEST_1 = "aaaaaaaa-0000-4000-8000-000000000003";
const GUEST_2 = "aaaaaaaa-0000-4000-8000-000000000004";
const CLIENT_1 = "cccccccc-0000-4000-8000-000000000001";
const CLIENT_2 = "cccccccc-0000-4000-8000-000000000002";
const LIST = "11111111-2222-4333-8444-555555555555";
const DRAFT = "22222222-3333-4444-8555-666666666666";
const BILL = "33333333-4444-4555-8666-777777777777";
const PERSON = "44444444-5555-4666-8777-888888888888";
const ITEM = "55555555-6666-4777-8888-999999999999";
const SECTION = "66666666-7777-4888-8999-aaaaaaaaaaaa";
const VERSION = "77777777-8888-4999-8aaa-bbbbbbbbbbbb";
const REPORT = "88888888-9999-4aaa-8bbb-cccccccccccc";
const LOBBYIST = "99999999-aaaa-4bbb-8ccc-dddddddddddd";
const CONNECTION = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee";
const TAB_A = "tab-a-0000000001";

const s = vi.hoisted(() => ({
  /** The server's data version: every stubbed write moves it, as a commit would. */
  version: 0,
  redirects: [] as string[],
  /** While true, every write refuses as row-level security does. */
  fail: false,
  write<T>(value: T) {
    return async (): Promise<T> => {
      if (s.fail) throw new Error("permission denied for table positions");
      s.version += 1;
      return value;
    };
  },
}));

vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    s.redirects.push(url);
    throw Object.assign(new Error("NEXT_REDIRECT"), { digest: `NEXT_REDIRECT;replace;${url};307;` });
  },
}));
vi.mock("next/cache", () => ({ revalidatePath: () => undefined, revalidateTag: () => undefined }));
// A's tab sends its id with every server action request (lib/live/client.ts installTabHeader).
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "localhost:3000", "x-kestrel-tab": "tab-a-0000000001" }) }));
vi.mock("@/lib/auth", () => ({
  requireUserId: async () => "aaaaaaaa-0000-4000-8000-000000000001",
  requireSyncedUserId: async () => "aaaaaaaa-0000-4000-8000-000000000001",
  currentUserId: async () => "aaaaaaaa-0000-4000-8000-000000000001",
  verifiedAccount: async () => ({ userId: "aaaaaaaa-0000-4000-8000-000000000001", verifiedEmail: "pat@acme.org" }),
}));
vi.mock("@/lib/db", async (orig) => {
  const ws = {
    id: "bbbbbbbb-0000-4000-8000-00000000000a",
    slug: "acme",
    name: "Acme",
    plan: "firm",
    role: "owner",
    clientId: null,
    userId: "aaaaaaaa-0000-4000-8000-000000000001",
    canEdit: true,
    canManage: true,
  };
  const tx = { ws, client: { query: async () => ({ rows: [{ id: ws.id, slug: "acme", plan: "firm" }], rowCount: 1 }) } };
  return {
    ...(await orig<object>()),
    inWorkspace: async (_user: string, _slug: string, fn: (t: typeof tx) => unknown) => fn(tx),
    // sendToSelf reads the user's workspaces; acceptFromMenuAction reads the one it joined.
    asUser: async (_user: string, fn: (db: unknown, client: typeof tx.client) => unknown) => fn({}, tx.client),
  };
});
vi.mock("@/lib/data/track", async (orig) => ({ ...(await orig<object>()), trackBill: s.write("HB 1000"), untrackBill: s.write("HB 1000") }));
vi.mock("@/lib/data/lists", async (orig) => ({
  ...(await orig<object>()),
  removeItem: s.write(true),
  currentClientId: async () => null,
  createList: s.write("6f1c1a52-6d55-4a8e-9a50-2d7cf0a0c0aa"),
  addBills: s.write({ added: ["HB 1000"], already: [], unresolved: [], overLimit: [] }),
}));
vi.mock("@/lib/data/limits", async (orig) => ({
  ...(await orig<object>()),
  checkListLimit: async () => {},
  checkResendLimit: async () => {},
  checkClientsAllowed: () => {},
  checkInviteLimit: async () => {},
}));
vi.mock("@/lib/data/members", async (orig) => ({
  ...(await orig<object>()),
  invite: s.write({ sent: ["lee@acme.org"], failed: [] }),
  resendInvitation: s.write(undefined),
  revokeInvitation: s.write(undefined),
  changeRole: s.write(undefined),
  removeMember: s.write(undefined),
  addClient: s.write(undefined),
}));
vi.mock("@/lib/data/domains", async (orig) => ({ ...(await orig<object>()), enableDomainJoining: s.write("acme.org"), disableDomainJoining: s.write(undefined) }));
vi.mock("@/lib/data/follows", async (orig) => ({ ...(await orig<object>()), followPerson: s.write("Sen. Pat Lee"), unfollowPerson: s.write("Sen. Pat Lee") }));
vi.mock("@/lib/data/followAlerts", async (orig) => ({
  ...(await orig<object>()),
  followAlert: async () => ({ on: false, events: [], channels: [] }),
  saveFollowAlert: s.write({ on: false, events: [], channels: [] }),
}));
vi.mock("@/lib/data/billAlerts", async (orig) => ({ ...(await orig<object>()), saveBillAlert: s.write({ on: false, types: [], channels: [] }) }));
vi.mock("@/lib/data/seen", async (orig) => ({ ...(await orig<object>()), markSeen: s.write(undefined) }));
vi.mock("@/lib/data/positions", async (orig) => ({
  ...(await orig<object>()),
  setGrade: s.write("saved"),
  setPosition: s.write("saved"),
  markReviewed: s.write(undefined),
}));
vi.mock("@/lib/data/annotations", async (orig) => ({ ...(await orig<object>()), addAnnotation: s.write(undefined), deleteAnnotation: s.write(undefined) }));
vi.mock("@/lib/data/drafts", async (orig) => ({
  ...(await orig<object>()),
  saveSection: s.write({ ok: true, updatedAt: "2026-12-03T12:00:00Z" }),
  setStatus: s.write("review"),
  setDetails: s.write(undefined),
  addComment: s.write(undefined),
  rebaseDraft: s.write({ applied: 2, unresolved: [] }),
}));
vi.mock("@/lib/data/reports", async (orig) => ({
  ...(await orig<object>()),
  createReport: s.write("r1"),
  queueRun: s.write("run1"),
  deleteReport: s.write(undefined),
  exportDraft: s.write("run2"),
}));
vi.mock("@/lib/data/lobbying", async (orig) => ({ ...(await orig<object>()), addEntry: s.write(undefined), carryForward: s.write(2), removeEntry: s.write(undefined) }));
vi.mock("@/lib/data/lobbyFirm", async (orig) => ({ ...(await orig<object>()), markFiled: s.write(undefined), unmarkFiled: s.write(undefined) }));
vi.mock("@/lib/data/conflicts", async (orig) => ({ ...(await orig<object>()), acknowledgeConflict: s.write("acknowledged") }));
vi.mock("@/lib/data/views", async (orig) => ({ ...(await orig<object>()), clearViews: s.write(1) }));
vi.mock("@/lib/data/slack", async (orig) => ({
  ...(await orig<object>()),
  connectSlack: s.write(undefined),
  disableSlack: s.write(undefined),
  createSlackRule: s.write(undefined),
}));
vi.mock("@/lib/data/inbox", async (orig) => ({
  ...(await orig<object>()),
  markReadAndCount: s.write({ unread: 0, workspaceIds: ["bbbbbbbb-0000-4000-8000-00000000000a"] }),
  markAllReadWithWorkspaces: s.write({ unread: 0, workspaceIds: ["bbbbbbbb-0000-4000-8000-00000000000a"] }),
}));

const { setLiveSender } = await import("@/lib/live/notify");
const { IN_PLACE } = await import("@/lib/inPlace");
const ws = await import("@/lib/actions/workspace");
const track = await import("@/lib/actions/track");
const follow = await import("@/lib/actions/follow");
const alerts = await import("@/lib/actions/alerts");
const notes = await import("@/lib/actions/annotations");
const drafts = await import("@/lib/actions/drafts");
const reports = await import("@/lib/actions/reports");
const lobbying = await import("@/lib/actions/lobbying");
const { acknowledgeConflictAction } = await import("@/lib/actions/conflicts");
const { clearViewsAction } = await import("@/lib/actions/views");
const slack = await import("@/lib/actions/slack");
const inbox = await import("@/lib/actions/inbox");

/** A form submitted in place (ActionForm after hydration), with these fields. */
function form(fields: Record<string, string | string[]> = {}): FormData {
  const f = new FormData();
  f.set(IN_PLACE, "1");
  for (const [k, v] of Object.entries(fields)) for (const one of [v].flat()) f.append(k, one);
  return f;
}

type Who = "members" | "self" | "client";

/** Every mutation in decision 0493's table, as client A performs it, and who should hear of it. */
const MUTATIONS: { name: string; who: Who; run: () => Promise<unknown> }[] = [
  { name: "Track a bill", who: "members", run: () => track.trackBillAction("acme", LIST, BILL, "/bills") },
  { name: "Add a bill to a list", who: "members", run: () => track.trackBillAction("acme", ITEM, BILL, "/bills") },
  { name: "Take a bill off a list", who: "members", run: () => track.untrackBillAction("acme", LIST, BILL, "/bills") },
  { name: "Track with no list to pick", who: "members", run: () => track.trackFirstAction("acme", BILL, "/bills") },
  { name: "Follow a legislator", who: "members", run: () => follow.setFollowAction("acme", "person", PERSON, true, "/legislators") },
  { name: "Unfollow a legislator", who: "members", run: () => follow.setFollowAction("acme", "person", PERSON, false, "/legislators") },
  { name: "Unfollow from Followed legislators", who: "members", run: () => track.unfollowFormAction("acme", form({ personId: PERSON })) },
  { name: "Remove a bill from a list", who: "members", run: () => ws.removeItemAction("acme", LIST, {}, form({ itemId: ITEM })) },
  { name: "Add bills to a list", who: "members", run: () => ws.addBillsAction("acme", LIST, undefined, form({ jurisdiction: "wa", bills: "HB 1000" })) },
  { name: "Mark all as seen", who: "self", run: () => track.markSeenAction("acme", form({ kind: "list", targetId: LIST })) },
  { name: "Create a list", who: "members", run: () => ws.createListAction("acme", form({ name: "Energy" })) },
  { name: "Set a position (grade)", who: "members", run: () => ws.setPositionAction("acme", ITEM, "support") },
  {
    name: "Save a position with a note, for a client",
    who: "client",
    run: () => ws.savePositionAction("acme", BILL, null, form({ clientId: CLIENT_1, grade: "support", reason: "Helps members" })),
  },
  { name: "Mark a position reviewed", who: "client", run: () => ws.markReviewedAction("acme", BILL, CLIENT_1) },
  { name: "Bill alert settings", who: "self", run: () => alerts.saveBillAlertAction("acme", "list", LIST, form({ on: "on", event: "status" })) },
  { name: "Follow alert settings", who: "self", run: () => track.saveFollowAlertAction("acme", PERSON, form({ back: "/legislators" })) },
  {
    name: "Add a note on bill text",
    who: "members",
    run: () => notes.addAnnotationAction("acme", BILL, undefined, form({ body: "Check the fiscal note", versionId: VERSION })),
  },
  { name: "Delete a note on bill text", who: "members", run: () => notes.deleteAnnotationAction("acme", BILL, form({ id: ITEM })) },
  { name: "Edit a draft's section", who: "members", run: () => drafts.saveSectionAction("acme", DRAFT, SECTION, "new text", "old text") },
  { name: "Edit a draft's effect", who: "members", run: () => drafts.saveEffectAction("acme", DRAFT, "Raises the cap") },
  { name: "Set a draft's status", who: "members", run: () => drafts.setStatusAction("acme", DRAFT, "review") },
  { name: "Rename a draft", who: "members", run: () => drafts.saveTitleAction("acme", DRAFT, form({ title: "Cap fix" })) },
  { name: "Set a draft's client", who: "members", run: () => drafts.saveClientAction("acme", DRAFT, form({ clientId: CLIENT_1 })) },
  { name: "Comment on a draft", who: "members", run: () => drafts.addCommentAction("acme", DRAFT, form({ body: "Looks right" })) },
  { name: "Move a draft to a new version", who: "members", run: () => drafts.rebaseAction("acme", DRAFT, form({ versionId: VERSION })) },
  { name: "Export a draft to Word", who: "members", run: () => reports.exportDraftAction("acme", DRAFT, form()) },
  { name: "Save a report", who: "members", run: () => reports.createReportAction("acme", form({ name: "Weekly", kind: "weekly_activity" })) },
  { name: "Run a report", who: "members", run: () => reports.runReportAction("acme", REPORT, form()) },
  { name: "Delete a report", who: "members", run: () => reports.deleteReportAction("acme", REPORT, form()) },
  {
    name: "Log a lobbying contact",
    who: "members",
    run: () => lobbying.addEntryAction("acme", undefined, form({ lobbyistId: LOBBYIST, amount: "12.50", activityOn: "2026-12-01" })),
  },
  { name: "Carry forward", who: "members", run: () => lobbying.carryForwardAction("acme", "2026-12", LOBBYIST, undefined) },
  { name: "Mark filed", who: "members", run: () => lobbying.markFiledAction("acme", "2026-11", LOBBYIST, undefined, form({ filedOn: "2026-12-02" })) },
  { name: "Remove a lobbying entry", who: "members", run: () => lobbying.removeEntryAction("acme", ITEM) },
  { name: "Clear a filed mark", who: "members", run: () => lobbying.unmarkFiledAction("acme", "2026-11", LOBBYIST) },
  { name: "Acknowledge a conflict", who: "members", run: () => acknowledgeConflictAction("acme", 1, form({ key: "k1" })) },
  { name: "Remove a bill from history", who: "members", run: () => clearViewsAction("acme", form({ billId: BILL, identifier: "HB 1000" })) },
  { name: "Clear history", who: "members", run: () => clearViewsAction("acme", form()) },
  { name: "Invite members", who: "members", run: () => ws.inviteAction("acme", undefined, form({ addresses: "lee@acme.org", role: "editor" })) },
  { name: "Resend an invitation", who: "members", run: () => ws.resendAction("acme", form({ id: ITEM })) },
  { name: "Revoke an invitation", who: "members", run: () => ws.revokeAction("acme", form({ id: ITEM })) },
  { name: "Change a member's role", who: "members", run: () => ws.changeRoleAction("acme", form({ userId: USER_B, role: "viewer" })) },
  { name: "Remove a member", who: "members", run: () => ws.removeMemberAction("acme", form({ userId: USER_B })) },
  { name: "Add a client", who: "members", run: () => ws.addClientAction("acme", form({ name: "Northwind" })) },
  { name: "Turn domain joining on", who: "members", run: () => ws.domainJoinAction("acme", form({ on: "on" })) },
  { name: "Connect a Slack channel", who: "members", run: () => slack.connectSlackAction("acme", form({ channel: "#bills", url: "https://hooks.slack.com/x" })) },
  { name: "Turn off a Slack channel", who: "members", run: () => slack.disableSlackAction("acme", CONNECTION, form()) },
  { name: "Save a Slack alert", who: "members", run: () => slack.createSlackRuleAction("acme", form({ connectionId: CONNECTION })) },
  { name: "Mark one alert read", who: "self", run: () => inbox.markReadAction(ITEM) },
  { name: "Mark all alerts read", who: "self", run: () => inbox.markAllReadAction() },
];

/** One open workspace page: what it shows, where it is scrolled, what is half typed. */
type Page = { shown: number; scrollY: number; typed: string; navigations: string[]; refreshes: number; messages: string[] };

let hubState: FakeState;
let hub: ReturnType<typeof newHub>["hub"];

function openTab(user: string, client: string | null, tabId: string) {
  const { Socket, net } = browserSocket(() => hub, { user, client });
  const page: Page = { shown: s.version, scrollY: 840, typed: "Amend section 3 to", navigations: [], refreshes: 0, messages: [] };
  const live = new LiveClient({
    url: "wss://kestrel.test/w/acme/live",
    tabId,
    // router.refresh: re-read through the page's own authorized paths. It does not move the page.
    refresh: () => {
      page.refreshes += 1;
      page.shown = s.version;
    },
    WebSocket: Socket,
    random: () => 1,
  });
  live.start();
  return { page, live, net };
}

let tabs: Record<"A" | "A2" | "B" | "G1" | "G2", ReturnType<typeof openTab>>;

beforeAll(() => {
  // The action's sender: the object for its workspace, as notify.ts's Durable Object sender does.
  setLiveSender(async (workspaceId, envelope) => {
    expect(workspaceId).toBe(WS);
    await hub.fetch(new Request("https://live/notify", { method: "POST", body: JSON.stringify(envelope) }));
  });
});
afterAll(() => setLiveSender(null));

beforeEach(async () => {
  vi.useFakeTimers();
  ({ hub, state: hubState } = newHub());
  tabs = {
    A: openTab(USER_A, null, TAB_A),
    A2: openTab(USER_A, null, "tab-a-0000000002"),
    B: openTab(USER_B, null, "tab-b-0000000001"),
    G1: openTab(GUEST_1, CLIENT_1, "tab-g-0000000001"),
    G2: openTab(GUEST_2, CLIENT_2, "tab-g-0000000002"),
  };
  await flush();
  // Record every message each tab's socket receives, to check its shape.
  for (const t of Object.values(tabs)) {
    const sock = t.net.sockets.at(-1)!;
    const prev = sock.onmessage;
    sock.onmessage = (ev) => {
      t.page.messages.push(String(ev.data));
      prev?.(ev);
    };
  }
  s.redirects = [];
  s.fail = false;
});
afterEach(() => {
  for (const t of Object.values(tabs)) t.live.stop();
  vi.useRealTimers();
});

describe("two clients", () => {
  it("covers every mutation in decision 0493 that a workspace page shows", () => {
    expect(MUTATIONS.length).toBeGreaterThanOrEqual(45);
    expect(hubState.sockets).toHaveLength(5);
  });

  it.each(MUTATIONS)("$name shows on the other client within 2 s", async ({ run, who }) => {
    const before = s.version;
    await run();
    expect(s.version).toBeGreaterThan(before);
    await flush();
    vi.advanceTimersByTime(COALESCE_MS);
    // Within 2 s, with room to spare: one coalesced refresh.
    const watcher = who === "self" ? tabs.A2 : tabs.B;
    expect(watcher.page.refreshes).toBe(1);
    expect(watcher.page.shown).toBe(s.version);
    expect(watcher.page.scrollY).toBe(840);
    expect(watcher.page.typed).toBe("Amend section 3 to");
    expect(watcher.page.navigations).toEqual([]);
    vi.advanceTimersByTime(2000);
    expect(watcher.page.refreshes).toBe(1);

    // A's own tab already showed it (decision 0493): no second refresh.
    expect(tabs.A.page.refreshes).toBe(0);
    // In place: no redirect for any of them.
    expect(s.redirects).toEqual([]);
    // Another user's tabs never hear of this user's own things.
    if (who === "self") expect(tabs.B.page.refreshes).toBe(0);
    // A client guest hears only of their own client's objects.
    expect(tabs.G1.page.refreshes).toBe(who === "client" ? 1 : 0);
    expect(tabs.G2.page.refreshes).toBe(0);

    // Every message is the notice shape: a kind, row ids, a tab id. Nothing else.
    for (const t of Object.values(tabs)) {
      for (const m of t.page.messages) {
        const parsed = JSON.parse(m);
        expect(Object.keys(parsed).sort()).toEqual(["actorTab", "ids", "kind"]);
        expect(parseNotice(m)).toEqual(parsed);
        for (const id of parsed.ids) expect(id).toMatch(/^[0-9a-f-]{36}$/);
      }
    }
  });

  it("sends nothing when the change is refused", async () => {
    s.fail = true;
    try {
      expect((await ws.setPositionAction("acme", ITEM, "support")).ok).toBe(false);
      expect((await track.trackBillAction("acme", LIST, BILL, "/bills")).ok).toBe(false);
    } finally {
      s.fail = false;
    }
    await flush();
    vi.advanceTimersByTime(2000);
    expect(tabs.B.page.refreshes).toBe(0);
    expect(tabs.B.page.messages).toEqual([]);
  });

  it("names A's tab in the notice, so A's other tab still refreshes", async () => {
    await track.trackBillAction("acme", LIST, BILL, "/bills");
    await flush();
    vi.advanceTimersByTime(COALESCE_MS);
    expect(JSON.parse(tabs.B.page.messages[0]!).actorTab).toBe(TAB_A);
    expect(tabs.A2.page.refreshes).toBe(1);
    expect(tabs.A.page.refreshes).toBe(0);
  });

  it("after a dropped socket, the reconnect refreshes once and shows the change made offline", async () => {
    const b = tabs.B;
    b.net.down = true;
    b.net.sockets.at(-1)!.drop();
    await ws.createListAction("acme", form({ name: "Offline list" }));
    await flush();
    vi.advanceTimersByTime(COALESCE_MS);
    // B missed the notice while offline.
    expect(b.page.refreshes).toBe(0);
    expect(b.page.shown).toBeLessThan(s.version);
    b.net.down = false;
    vi.advanceTimersByTime(1000);
    await flush();
    vi.advanceTimersByTime(COALESCE_MS);
    expect(b.page.refreshes).toBe(1);
    expect(b.page.shown).toBe(s.version);
    expect(b.page.scrollY).toBe(840);
    expect(b.page.typed).toBe("Amend section 3 to");
    vi.advanceTimersByTime(10_000);
    expect(b.page.refreshes).toBe(1);
  });

  it("keeps the guest's socket out of member notices at the object", () => {
    const guest = hubState.sockets.find((x) => x.tags.includes(`c:${CLIENT_2}`))!;
    expect(guest.tags).not.toContain("m");
    expect(guest.ws).toBeInstanceOf(End);
  });
});
