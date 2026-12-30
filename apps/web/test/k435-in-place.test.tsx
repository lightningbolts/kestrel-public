// K-435 (decision 0493): every change a user makes shows at once, with no reload. For each mutation
// in the decision, the real server action (its data layer stubbed) runs through ActionForm the way
// React runs a form action after hydration, and the test checks what the reader sees:
// - the address stays (no redirect, no router navigation) and the toast shows the action's words;
// - the action revalidates the data that changed, the workspace layout included where the folder
//   tree shows a count, so those panels refresh in place;
// - a removal hides its row while the action runs;
// - a refusal shows its words under the form and the row comes back;
// - with scripts off (no IN_PLACE field) the same action redirects to the same page with the toast.
import { AppRouterContext } from "next/dist/shared/lib/app-router-context.shared-runtime";
import type { ReactElement } from "react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { elements, harness, render, text, transition } from "./k435-hooks";

vi.mock("react", async (orig) => (await import("./k435-hooks")).mockReact(await orig<Record<string, unknown>>()));

const s = vi.hoisted(() => ({
  fail: false,
  redirects: [] as string[],
  refreshed: [] as string[],
  /** A stub that refuses as row-level security does while `s.fail`, else answers `value`. */
  stub<T>(value: T) {
    return async (): Promise<T> => {
      if (s.fail) throw new Error("permission denied for table lists");
      return value;
    };
  },
}));

vi.mock("next/navigation", () => ({
  redirect: (url: string) => {
    s.redirects.push(url);
    throw Object.assign(new Error("NEXT_REDIRECT"), { digest: `NEXT_REDIRECT;replace;${url};307;` });
  },
  useRouter: () => ({ push: () => undefined, refresh: () => undefined }),
  usePathname: () => "/w/acme",
}));
vi.mock("next/cache", () => ({
  revalidatePath: (path: string, type?: string) => void s.refreshed.push(type ? `${path} ${type}` : path),
  revalidateTag: () => undefined,
}));
vi.mock("next/headers", () => ({ headers: async () => new Headers({ host: "localhost:3000" }) }));
vi.mock("@/lib/auth", () => ({
  requireUserId: async () => "user-1",
  requireSyncedUserId: async () => "user-1",
  currentUserId: async () => "user-1",
  verifiedAccount: async () => ({ userId: "user-1", verifiedEmail: "pat@acme.org" }),
}));
vi.mock("@/lib/db", async (orig) => {
  const tx = { ws: { id: "ws-1", slug: "acme", canEdit: true, canManage: true, role: "owner" }, client: { query: async () => ({ rows: [], rowCount: 1 }) } };
  return {
    ...(await orig<object>()),
    // The real helper checks the session's workspace; here it only hands the work its transaction.
    inWorkspace: async (_user: string, _slug: string, fn: (t: typeof tx) => unknown) => fn(tx),
  };
});
vi.mock("@/lib/data/lists", async (orig) => ({
  ...(await orig<object>()),
  removeItem: s.stub(true),
  currentClientId: s.stub(null),
  createList: s.stub("6f1c1a52-6d55-4a8e-9a50-2d7cf0a0c0aa"),
}));
vi.mock("@/lib/data/limits", async (orig) => ({ ...(await orig<object>()), checkListLimit: async () => {}, checkResendLimit: async () => {}, checkClientsAllowed: () => {} }));
vi.mock("@/lib/data/members", async (orig) => ({
  ...(await orig<object>()),
  resendInvitation: s.stub(undefined),
  revokeInvitation: s.stub(undefined),
  changeRole: s.stub(undefined),
  removeMember: s.stub(undefined),
  addClient: s.stub(undefined),
}));
vi.mock("@/lib/data/domains", async (orig) => ({ ...(await orig<object>()), enableDomainJoining: s.stub("acme.org"), disableDomainJoining: s.stub(undefined) }));
vi.mock("@/lib/data/follows", async (orig) => ({ ...(await orig<object>()), unfollowPerson: s.stub("Sen. Pat Lee") }));
vi.mock("@/lib/data/seen", async (orig) => ({ ...(await orig<object>()), markSeen: s.stub(undefined) }));
vi.mock("@/lib/data/conflicts", async (orig) => ({
  ...(await orig<object>()),
  acknowledgeConflict: async () => (s.fail ? "not_admin" : "acknowledged"),
}));
vi.mock("@/lib/data/views", async (orig) => ({ ...(await orig<object>()), clearViews: s.stub(1) }));
vi.mock("@/lib/mcp/oauth", async (orig) => ({ ...(await orig<object>()), oauthHelpers: async () => ({}), revokeAssistant: s.stub(true) }));
vi.mock("@/lib/data/slack", async (orig) => ({
  ...(await orig<object>()),
  connectSlack: s.stub(undefined),
  disableSlack: s.stub(undefined),
  createSlackRule: s.stub(undefined),
}));
vi.mock("@/lib/data/drafts", async (orig) => ({
  ...(await orig<object>()),
  setDetails: s.stub(undefined),
  addComment: s.stub(undefined),
  rebaseDraft: s.stub({ applied: 2, unresolved: [] }),
}));
vi.mock("@/lib/data/reports", async (orig) => ({
  ...(await orig<object>()),
  createReport: s.stub("r1"),
  queueRun: s.stub("run1"),
  deleteReport: s.stub(undefined),
  exportDraft: s.stub("run2"),
}));

const { ActionForm } = await import("@/components/ActionForm");
const { toastNow } = await import("@/components/Toast");
const { IN_PLACE, submitInPlace, withNote } = await import("@/lib/inPlace");
const ws = await import("@/lib/actions/workspace");
const track = await import("@/lib/actions/track");
const { acknowledgeConflictAction } = await import("@/lib/actions/conflicts");
const { clearViewsAction } = await import("@/lib/actions/views");
const { revokeAssistantAction } = await import("@/lib/actions/assistants");
const slack = await import("@/lib/actions/slack");
const drafts = await import("@/lib/actions/drafts");
const reports = await import("@/lib/actions/reports");
const { DOMAIN_COPY, fill } = await import("@/lib/data/domains");
type Settled = import("@/lib/inPlace").Settled;

const LIST = "11111111-2222-4333-8444-555555555555";
const DRAFT = "22222222-3333-4444-8555-666666666666";
const BILL = "33333333-4444-4555-8666-777777777777";
const PERSON = "44444444-5555-4666-8777-888888888888";
const LAYOUT = "/w/acme layout";

type Case = {
  name: string;
  action: (form: FormData) => Promise<Settled>;
  fields: Record<string, string>;
  /** The toast words. */
  done: string;
  /** The words a refusal shows under the form. */
  error: string;
  /** The page the no-script post lands on, and the words it carries there. */
  page: string;
  landing?: { key: "done" | "error" | "toast"; words: string };
  /** What the action refreshes (revalidatePath), so the panels showing the change update. */
  refresh: string[];
  remove?: boolean;
};

const ROLE = "Your role does not allow this change.";
const CASES: Case[] = [
  { name: "remove a bill from a list", action: ws.removeItemAction.bind(null, "acme", LIST, { view: "table" }), fields: { itemId: "i1" }, done: "Removed 1 bill from the list.", error: ROLE, page: `/w/acme/lists/${LIST}`, refresh: [LAYOUT], remove: true },
  { name: "resend an invitation", action: ws.resendAction.bind(null, "acme"), fields: { id: "inv1" }, done: "Invitation sent again", error: ROLE, page: "/w/acme/settings", refresh: [LAYOUT] },
  { name: "revoke an invitation", action: ws.revokeAction.bind(null, "acme"), fields: { id: "inv1" }, done: "Invitation revoked", error: ROLE, page: "/w/acme/settings", refresh: [LAYOUT], remove: true },
  { name: "change a member's role", action: ws.changeRoleAction.bind(null, "acme"), fields: { userId: "u2", role: "viewer" }, done: "Role changed", error: ROLE, page: "/w/acme/settings", refresh: [LAYOUT] },
  { name: "remove a member", action: ws.removeMemberAction.bind(null, "acme"), fields: { userId: "u2" }, done: "Member removed", error: ROLE, page: "/w/acme/settings", refresh: [LAYOUT], remove: true },
  { name: "add a client", action: ws.addClientAction.bind(null, "acme"), fields: { name: "Acme Hospitals" }, done: "Client added", error: ROLE, page: "/w/acme/settings", refresh: [LAYOUT] },
  { name: "turn on domain joining", action: ws.domainJoinAction.bind(null, "acme"), fields: { on: "on" }, done: fill(DOMAIN_COPY.enabled, { domain: "acme.org" }), error: ROLE, page: "/w/acme/settings", refresh: [LAYOUT] },
  { name: "unfollow a legislator", action: track.unfollowFormAction.bind(null, "acme"), fields: { personId: PERSON }, done: "Stopped following Sen. Pat Lee", error: ROLE, page: "/w/acme/people", landing: { key: "done", words: "Stopped following Sen. Pat Lee" }, refresh: [LAYOUT], remove: true },
  { name: "mark all as seen", action: track.markSeenAction.bind(null, "acme"), fields: { kind: "list", targetId: LIST, back: `/w/acme/lists/${LIST}` }, done: "Marked all as seen", error: ROLE, page: `/w/acme/lists/${LIST}`, refresh: [LAYOUT] },
  { name: "acknowledge a conflict", action: acknowledgeConflictAction.bind(null, "acme", 1), fields: { key: "k1" }, done: "Conflict acknowledged", error: "Only owners and admins can acknowledge a conflict", page: "/w/acme/conflicts", refresh: [LAYOUT] },
  { name: "remove a bill from your history", action: clearViewsAction.bind(null, "acme"), fields: { billId: BILL, identifier: "HB 1000" }, done: "Removed HB 1000 from your history", error: "Your history was not changed. Try again.", page: "/w/acme/history", refresh: [LAYOUT], remove: true },
  { name: "revoke an assistant", action: revokeAssistantAction, fields: { grant: "g1" }, done: "The assistant is disconnected. It stops working within a minute.", error: "Something went wrong. Try again.", page: "/account", landing: { key: "toast", words: "revoked" }, refresh: ["/account"], remove: true },
  { name: "connect a Slack channel", action: slack.connectSlackAction.bind(null, "acme"), fields: { channel: "leg", url: "https://hooks.slack.com/x" }, done: "Channel connected", error: ROLE, page: "/w/acme/settings/slack", refresh: ["/w/acme/settings/slack"] },
  { name: "turn off a Slack channel", action: slack.disableSlackAction.bind(null, "acme", "c1"), fields: {}, done: "Channel turned off", error: ROLE, page: "/w/acme/settings/slack", refresh: ["/w/acme/settings/slack"] },
  { name: "save a Slack alert", action: slack.createSlackRuleAction.bind(null, "acme"), fields: { connectionId: "c1", eventType: "vote" }, done: "Alert saved", error: ROLE, page: "/w/acme/settings/slack", refresh: ["/w/acme/settings/slack"] },
  { name: "rename a draft", action: drafts.saveTitleAction.bind(null, "acme", DRAFT), fields: { title: "Strike section 2" }, done: "Title saved", error: ROLE, page: `/w/acme/drafts/${DRAFT}`, refresh: [`/w/acme/drafts/${DRAFT}`] },
  { name: "set a draft's client", action: drafts.saveClientAction.bind(null, "acme", DRAFT), fields: { clientId: "" }, done: "Client saved", error: ROLE, page: `/w/acme/drafts/${DRAFT}`, refresh: [`/w/acme/drafts/${DRAFT}`, LAYOUT] },
  { name: "comment on a draft", action: drafts.addCommentAction.bind(null, "acme", DRAFT), fields: { body: "Looks right" }, done: "Comment added", error: ROLE, page: `/w/acme/drafts/${DRAFT}`, refresh: [`/w/acme/drafts/${DRAFT}`] },
  { name: "move a draft to a new version", action: drafts.rebaseAction.bind(null, "acme", DRAFT), fields: { versionId: BILL }, done: "Moved to the new version, 2 changes carried over", error: ROLE, page: `/w/acme/drafts/${DRAFT}`, refresh: [LAYOUT] },
  { name: "save a report", action: reports.createReportAction.bind(null, "acme"), fields: { name: "Weekly", kind: "bill_status" }, done: "Report saved", error: ROLE, page: "/w/acme/reports", refresh: ["/w/acme/reports"] },
  { name: "run a report", action: reports.runReportAction.bind(null, "acme", "r1"), fields: {}, done: "Report queued. It will be ready below in a minute or two.", error: ROLE, page: "/w/acme/reports", refresh: ["/w/acme/reports"] },
  { name: "delete a report", action: reports.deleteReportAction.bind(null, "acme", "r1"), fields: {}, done: "Report deleted", error: ROLE, page: "/w/acme/reports", refresh: ["/w/acme/reports"], remove: true },
  { name: "export a draft to Word", action: reports.exportDraftAction.bind(null, "acme", DRAFT), fields: {}, done: "Word file queued. It will be listed under Word export in a minute or two.", error: ROLE, page: `/w/acme/drafts/${DRAFT}`, refresh: [`/w/acme/drafts/${DRAFT}`] },
];

const push = vi.fn();

beforeEach(() => {
  harness.reset();
  harness.contexts.set(AppRouterContext, { push, refresh: () => undefined });
  push.mockReset();
  s.fail = false;
  s.redirects = [];
  s.refreshed = [];
});
afterEach(() => vi.restoreAllMocks());

function formData(fields: Record<string, string>): FormData {
  const f = new FormData();
  for (const [k, v] of Object.entries(fields)) f.set(k, v);
  return f;
}

type Props = Parameters<typeof ActionForm>[0];
/** The <form> ActionForm renders now, as React holds it after hydration. */
function shown(props: Props): ReactElement<Record<string, unknown>> {
  return elements(render(ActionForm, props)).find((e) => e.type === "form")!;
}

/** Submit as React does: the form's action inside a transition. Returns the form seen mid-flight. */
async function submit(props: Props, fields: Record<string, string>) {
  let during: ReactElement<Record<string, unknown>> | undefined;
  await transition(async () => {
    const run = shown(props).props.action as (f: FormData) => Promise<void>;
    const done = run(formData(fields));
    during = shown(props);
    await done;
  });
  return { during: during!, after: shown(props) };
}

describe("each mutation updates in place", () => {
  for (const c of CASES) {
    it(`${c.name}: no navigation, the panels refresh, and the toast says so`, async () => {
      const props: Props = { action: c.action, remove: c.remove, children: null };
      const before = toastNow()?.n ?? 0;
      const { during, after } = await submit(props, c.fields);
      expect(s.redirects, "no redirect").toEqual([]);
      expect(push, "no router navigation").not.toHaveBeenCalled();
      // A list removal's toast also carries the Undo button (K-929); every other toast is plain.
      if (c.name === "remove a bill from a list") {
        expect(toastNow()).toMatchObject({ n: before + 1, text: c.done, action: { label: "Undo" } });
      } else {
        expect(toastNow()).toEqual({ n: before + 1, text: c.done });
      }
      for (const r of c.refresh) expect(s.refreshed).toContain(r);
      expect(during.props["data-gone"]).toBe(c.remove ? "" : undefined);
      expect(after.props["data-gone"]).toBeUndefined();
      expect(elements(after).some((e) => e.props.role === "alert")).toBe(false);
    });

    it(`${c.name}: a refusal shows in place and the row comes back`, async () => {
      s.fail = true;
      const props: Props = { action: c.action, remove: c.remove, children: null };
      const before = toastNow();
      const { during, after } = await submit(props, c.fields);
      expect(s.redirects).toEqual([]);
      expect(push).not.toHaveBeenCalled();
      expect(toastNow(), "no success toast").toEqual(before);
      expect(during.props["data-gone"]).toBe(c.remove ? "" : undefined);
      expect(after.props["data-gone"], "rolled back").toBeUndefined();
      const alert = elements(after).find((e) => e.props.role === "alert");
      expect(alert && text(alert)).toBe(c.error);
    });

    it(`${c.name}: without scripts, posts and lands on the same page with the toast`, async () => {
      await expect(c.action(formData(c.fields))).rejects.toThrow("NEXT_REDIRECT");
      expect(s.redirects).toHaveLength(1);
      const url = new URL(s.redirects[0]!, "https://kestrel.test");
      expect(url.pathname).toBe(c.page);
      const landing = c.landing ?? { key: "done", words: c.done };
      expect(url.searchParams.get(landing.key)).toBe(landing.words);
    });
  }
});

describe("a change that makes a new item opens it without a reload", () => {
  it("creating a list moves to the new list through the router, and the tree already has it", async () => {
    const props: Props = { action: ws.createListAction.bind(null, "acme"), children: null };
    await submit(props, { name: "Health" });
    expect(s.redirects).toEqual([]);
    expect(push).toHaveBeenCalledWith("/w/acme/lists/6f1c1a52-6d55-4a8e-9a50-2d7cf0a0c0aa");
    expect(s.refreshed).toContain(LAYOUT);
  });

  it("a refused list stays on the page with its words, and the typed name is kept", async () => {
    const props: Props = { action: ws.createListAction.bind(null, "acme"), children: null };
    const { after } = await submit(props, { name: "" });
    expect(push).not.toHaveBeenCalled();
    expect(text(elements(after).find((e) => e.props.role === "alert"))).toBe("Enter a name for the list");
    // What was typed is held for the layout effect that puts it back after React clears the form.
    expect(harness.slots.some((x) => (x?.value as { typed?: unknown } | null)?.typed)).toBe(true);
  });

  it("without scripts, a new list redirects to it as before", async () => {
    await expect(ws.createListAction("acme", formData({ name: "Health" }))).rejects.toThrow("NEXT_REDIRECT");
    expect(s.redirects).toEqual(["/w/acme/lists/6f1c1a52-6d55-4a8e-9a50-2d7cf0a0c0aa"]);
  });
});

describe("submitInPlace", () => {
  it("marks the form, shows the words, and never navigates on a plain change", async () => {
    const toast = vi.fn();
    const go = vi.fn();
    const seen: FormData[] = [];
    const r = await submitInPlace(async (f) => (seen.push(f), { ok: true, message: "Role changed" }), new FormData(), { toast, go });
    expect(seen[0]!.get(IN_PLACE)).toBe("1");
    expect(r).toEqual({ ok: true, message: "Role changed" });
    expect(toast).toHaveBeenCalledWith("Role changed");
    expect(go).not.toHaveBeenCalled();
  });

  it("turns a failed request into a refusal with the usual words", async () => {
    const toast = vi.fn();
    const r = await submitInPlace(async () => Promise.reject(new TypeError("fetch failed")), new FormData(), { toast, go: vi.fn() });
    expect(r).toEqual({ ok: false, message: "Something went wrong. Try again." });
    expect(toast).not.toHaveBeenCalled();
  });

  it("builds the no-script landing as the actions did", () => {
    expect(withNote("/w/a/settings", { done: "Role changed" })).toBe("/w/a/settings?done=Role%20changed");
    expect(withNote("/w/a/conflicts?page=2", { error: "No" })).toBe("/w/a/conflicts?page=2&error=No");
    expect(withNote("/w/a/drafts/x", { done: "Comment added" }, "#comments")).toBe("/w/a/drafts/x?done=Comment%20added#comments");
  });
});
