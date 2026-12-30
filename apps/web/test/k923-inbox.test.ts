import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { GET, POST } from "@/app/api/inbox/route";
import { currentUserId } from "@/lib/auth";
import { inboxWithUnread, markAllReadWithWorkspaces, markReadAndCount, markUnreadAndCount } from "@/lib/data/inbox";
import { fetchInbox, postMarkAllRead, postMarkRead, postMarkUnread } from "@/lib/inboxClient";
import { sendToSelf } from "@/lib/live/notify";

vi.mock("@/lib/auth", () => ({ currentUserId: vi.fn() }));
vi.mock("@/lib/data/inbox", () => ({
  inboxWithUnread: vi.fn(),
  markReadAndCount: vi.fn(),
  markUnreadAndCount: vi.fn(),
  markAllReadWithWorkspaces: vi.fn(),
}));
vi.mock("@/lib/live/notify", () => ({ sendToSelf: vi.fn() }));

beforeEach(() => {
  vi.mocked(currentUserId).mockResolvedValue("u1");
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.clearAllMocks();
});

// Run the client against the real handlers without a browser or database.
function connect() {
  const request = vi.fn(async (url: string, init: RequestInit) => {
    const response = init.method === "POST" ? await POST(new Request("https://example.org" + url, init)) : await GET();
    expect(response.headers.get("cache-control")).toBe("private, no-store");
    return response;
  });
  vi.stubGlobal("fetch", request);
  return request;
}

it("loads the signed-in user's inbox without caching", async () => {
  const request = connect();
  const inbox = { items: [], unread: 0 };
  vi.mocked(inboxWithUnread).mockResolvedValueOnce(inbox);
  expect(await fetchInbox()).toEqual(inbox);
  expect(request).toHaveBeenCalledWith("/api/inbox", { cache: "no-store" });
  expect(inboxWithUnread).toHaveBeenCalledWith("u1");
});

it.each([
  ["read", postMarkRead, markReadAndCount],
  ["unread", postMarkUnread, markUnreadAndCount],
  ["read_all", postMarkAllRead, markAllReadWithWorkspaces],
] as const)("keeps %s alive during navigation and notifies the user's workspaces", async (action, post, mark) => {
  const request = connect();
  const unread = action === "read_all" ? 0 : 2;
  vi.mocked(mark).mockResolvedValueOnce({ unread, workspaceIds: ["w1"] });
  expect(await post("42")).toBe(unread);
  expect(request).toHaveBeenCalledWith("/api/inbox", expect.objectContaining({ method: "POST", keepalive: true }));
  expect(JSON.parse(String(request.mock.calls[0]![1].body))).toEqual(action === "read_all" ? { action } : { action, id: "42" });
  expect(mark).toHaveBeenCalledWith("u1", ...(action === "read_all" ? [] : ["42"]));
  expect(sendToSelf).toHaveBeenCalledWith("u1", "inbox", ["w1"]);
});

it("returns JSON 401 before reading the body and lets the bell handle an expired session", async () => {
  connect();
  vi.mocked(currentUserId).mockResolvedValue(null);
  for (const response of [await GET(), await POST(new Request("https://example.org/api/inbox", { method: "POST" }))]) {
    expect(response.status).toBe(401);
    expect(await response.json()).toHaveProperty("error");
  }
  expect(await fetchInbox()).toBeNull();
  expect(await postMarkAllRead()).toBeNull();
  expect(inboxWithUnread).not.toHaveBeenCalled();
  expect(markAllReadWithWorkspaces).not.toHaveBeenCalled();
  expect(sendToSelf).not.toHaveBeenCalled();
});

it.each([{ action: "read" }, { action: "unread" }, { action: "other" }])("rejects invalid marks without clearing the inbox", async (body) => {
  const response = await POST(new Request("https://example.org/api/inbox", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  }));
  expect(response.status).toBe(400);
  expect(markAllReadWithWorkspaces).not.toHaveBeenCalled();
  expect(sendToSelf).not.toHaveBeenCalled();
});
