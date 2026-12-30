// K-1100: the sponsors of the broadest topic get the time to finish once, so they can be kept; the
// search has as long as the counts' own, and the other reads keep the shorter limit.
import type { ClientBase } from "pg";
import { expect, it } from "vitest";
import { matchedIds, topicOrgs, topicSponsors, topicTestimony, type MatchedBills } from "@/lib/data/topicPeople";

const bills: MatchedBills = { ids: ["b1"], places: ["wa"], introduced: [null], enacted: [false] };
const limit = async (read: (client: ClientBase) => Promise<unknown>) => {
  const asked: string[] = [];
  await read({ query: async (sql: string) => (asked.push(sql), { rows: [{}] }) } as unknown as ClientBase);
  // Set for this transaction only, and before the read itself.
  return /^set local statement_timeout = '(\d+)s'/.exec(asked[0]!)?.[1];
};

it("gives the sponsors 25 seconds, the search the 18 the counts have (K-1101), and every other read 12", async () => {
  expect(await limit((c) => topicSponsors(c, bills))).toBe("25");
  expect(await limit((c) => matchedIds(c, "health"))).toBe("18");
  expect(await limit((c) => topicOrgs(c, bills))).toBe("12");
  expect(await limit((c) => topicTestimony(c, bills))).toBe("12");
});
