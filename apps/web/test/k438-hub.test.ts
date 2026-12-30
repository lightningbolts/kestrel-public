// K-438 (decision 0496): the workspace's Durable Object fans a notice out only to the tabs allowed
// to get it, and a notice never carries row data: the message a tab receives has exactly three
// fields, a kind from a closed set, row ids, and the acting tab's id.
import { describe, expect, it } from "vitest";
import { MEMBER_TAG, wire } from "@/lib/live/hub";
import { NOTICE_KINDS, parseEnvelope, parseNotice, type Envelope } from "@/lib/live/notice";
import { End, newHub, notify } from "./k438-fakes";

const USER_A = "aaaaaaaa-0000-4000-8000-000000000001";
const USER_B = "aaaaaaaa-0000-4000-8000-000000000002";
const GUEST_1 = "aaaaaaaa-0000-4000-8000-000000000003";
const GUEST_2 = "aaaaaaaa-0000-4000-8000-000000000004";
const CLIENT_1 = "cccccccc-0000-4000-8000-000000000001";
const CLIENT_2 = "cccccccc-0000-4000-8000-000000000002";
const LIST = "11111111-2222-4333-8444-555555555555";
const BILL = "33333333-4444-4555-8666-777777777777";

function join(hub: ReturnType<typeof newHub>["hub"], user: string, client = ""): End {
  const end = hub.join(user, client);
  if (!(end instanceof End)) throw new Error("not joined");
  return end;
}

describe("the message shape", () => {
  it("keeps only kind, row ids and the tab id, whatever an envelope carries", () => {
    const env = parseEnvelope({
      kind: "list",
      ids: [LIST, "Acme Corp watchlist", 42, { name: "Pat" }],
      actorTab: "tab-0001-abcd",
      audience: { to: "members" },
      name: "Acme Corp watchlist",
      body: "a note's text",
    })!;
    const message = JSON.parse(wire(env));
    expect(Object.keys(message).sort()).toEqual(["actorTab", "ids", "kind"]);
    expect(message).toEqual({ kind: "list", ids: [LIST], actorTab: "tab-0001-abcd" });
  });

  it("refuses a kind outside the closed set, a bad audience, and a tab id that is not one", () => {
    expect(parseEnvelope({ kind: "Bill HB 1000 passed", ids: [], audience: { to: "members" } })).toBeNull();
    expect(parseEnvelope({ kind: "list", ids: [], audience: { to: "everyone" } })).toBeNull();
    expect(parseEnvelope({ kind: "list", ids: [], audience: { to: "client", client: "Acme" } })).toBeNull();
    expect(parseEnvelope({ kind: "list", ids: [], actorTab: "<script>", audience: { to: "members" } })!.actorTab).toBeNull();
    expect(parseNotice("not json")).toBeNull();
    expect(parseNotice(JSON.stringify({ kind: "nope", ids: [] }))).toBeNull();
  });

  it("every kind is a short lower-case word, never data", () => {
    for (const k of NOTICE_KINDS) expect(k).toMatch(/^[a-z]{3,10}$/);
  });

  it("caps the ids", () => {
    const ids = Array.from({ length: 80 }, (_, i) => `11111111-2222-4333-8444-${String(i).padStart(12, "0")}`);
    expect(parseEnvelope({ kind: "track", ids, audience: { to: "members" } })!.ids).toHaveLength(50);
  });
});

describe("the workspace's object", () => {
  it("tags a member's socket as a member and a guest's with their client only", () => {
    const { hub, state } = newHub();
    join(hub, USER_A);
    join(hub, GUEST_1, CLIENT_1);
    expect(state.sockets.map((s) => s.tags)).toEqual([
      [`u:${USER_A}`, MEMBER_TAG],
      [`u:${GUEST_1}`, `c:${CLIENT_1}`],
    ]);
  });

  it("refuses a socket without a proper scope", async () => {
    const { hub } = newHub();
    expect(hub.join("someone", "")).toBe("bad scope");
    expect(hub.join(USER_A, "Acme")).toBe("bad scope");
    const res = await hub.fetch(new Request("https://live/connect", { headers: { upgrade: "websocket" } }));
    expect(res.status).toBe(400);
  });

  it("sends a members notice to members only, never to a client guest", async () => {
    const { hub } = newHub();
    const a = join(hub, USER_A);
    const b = join(hub, USER_B);
    const g1 = join(hub, GUEST_1, CLIENT_1);
    const env: Envelope = { kind: "track", ids: [LIST, BILL], actorTab: null, audience: { to: "members" } };
    expect(await (await notify(hub, env)).json()).toEqual({ sent: 2 });
    expect(a.received).toHaveLength(1);
    expect(b.received).toHaveLength(1);
    expect(g1.received).toHaveLength(0);
  });

  it("sends a client's notice to members and that client's guests, not another client's", async () => {
    const { hub } = newHub();
    const a = join(hub, USER_A);
    const g1 = join(hub, GUEST_1, CLIENT_1);
    const g2 = join(hub, GUEST_2, CLIENT_2);
    await notify(hub, { kind: "position", ids: [BILL], actorTab: null, audience: { to: "client", client: CLIENT_1 } });
    expect(a.received).toHaveLength(1);
    expect(g1.received).toHaveLength(1);
    expect(g2.received).toHaveLength(0);
  });

  it("sends a user's own notice to that user's tabs only", async () => {
    const { hub } = newHub();
    const a1 = join(hub, USER_A);
    const a2 = join(hub, USER_A);
    const b = join(hub, USER_B);
    await notify(hub, { kind: "inbox", ids: [], actorTab: null, audience: { to: "self", user: USER_A } });
    expect([a1.received.length, a2.received.length, b.received.length]).toEqual([1, 1, 0]);
  });

  it("refuses a notice that is not one, and skips a closed socket", async () => {
    const { hub } = newHub();
    const a = join(hub, USER_A);
    const b = join(hub, USER_B);
    b.close();
    expect((await notify(hub, { kind: "list", ids: [], audience: { to: "nobody" } })).status).toBe(400);
    expect(await (await notify(hub, { kind: "list", ids: [], actorTab: null, audience: { to: "members" } })).json()).toEqual({ sent: 1 });
    expect(a.received).toHaveLength(1);
  });

  it("answers no other path", async () => {
    const { hub } = newHub();
    expect((await hub.fetch(new Request("https://live/anything"))).status).toBe(404);
    expect((await hub.fetch(new Request("https://live/notify"))).status).toBe(404);
  });
});
