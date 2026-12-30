// K-1180: a bill's roll calls reach the assistant with each member's party, against a real database.
import { afterAll, beforeAll, expect, it } from "vitest";
import { admin, makeCore, makeUser, tag, type Core } from "./fixtures";
import { memoryKV } from "@/lib/mcp/kv";
import { memoryMcpLimiter } from "@/lib/mcp/oauth";
import { kvUsage } from "@/lib/mcp/usage";
import { runReadTool, type AssistantToolDeps } from "@/lib/assistant/tools";

let core: Core;
let user: string;
const t = tag();
beforeAll(async () => {
  core = await makeCore(t);
  user = (await makeUser(t, "Vera")).id;
});
afterAll(async () => {
  const c = await admin();
  await c.query("delete from app.users where id = $1", [user]);
  await c.end();
});

it("names who broke with their party, an Aye as well as a Nay, without asking for every Aye", async () => {
  const kv = memoryKV();
  const deps = { userId: user, tier: "team", origin: "https://k.test", shared: async () => { throw new Error("paid reads as the user"); }, kv, usage: kvUsage(kv), limiter: memoryMcpLimiter(), dbBusy: async () => false, guestRead: true } as unknown as AssistantToolDeps;
  const got = await runReadTool("get_vote", { bill_id: core.bills[0]!.id }, deps);
  expect(got).toMatchObject({ ok: true });
  const [call] = (got as { value: { roll_calls: Record<string, unknown>[] } }).value.roll_calls;
  // Two of three Republicans voted Nay, so Park's Aye is the break.
  expect(call!.broke_with_party).toEqual(["Park (Republican, 9): Aye"]);
  expect(call!.Nay).toEqual(["Diaz (Republican, 12)", "Fox (Republican, 7)"]);
  expect(call).not.toHaveProperty("Aye");
  expect(call!.by_party).toContainEqual({ party: "Democratic", counts: { Aye: 2, Excused: 1 }, majority: "Aye" });
});
