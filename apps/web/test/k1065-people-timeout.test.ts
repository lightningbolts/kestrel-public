import { describe, expect, it } from "vitest";
import { peopleFeed, peopleNewCount, PEOPLE_READ_TIMEOUT } from "@/lib/data/follows";
import { STATEMENT_TIMEOUT, type WorkspaceTx } from "@/lib/db";

/** A transaction that records what it is sent and answers each read from `answer`. */
function fake(answer: (text: string) => unknown[]) {
  const sent: string[] = [];
  const query = async (text: string) => {
    sent.push(text);
    return { rows: answer(text) };
  };
  return { sent, tx: { ws: { id: "w", userId: "u" }, client: { query } } as unknown as WorkspaceTx };
}
const RAISE = `set local statement_timeout = '${PEOPLE_READ_TIMEOUT}'`;
const RESTORE = `set local statement_timeout = '${STATEMENT_TIMEOUT}'`;

describe("K-1065: the followed people's reads have time for a cold start", () => {
  it("raises the ceiling before each feed read and restores it after", async () => {
    const { sent, tx } = fake(() => []);
    await peopleFeed(tx);
    // The newest events, then the newest roll calls and every sponsorship, then every cast (K-1066).
    expect(sent).toHaveLength(7);
    expect([sent[0], sent[2], sent[3], sent[6]]).toEqual([RAISE, RESTORE, RAISE, RESTORE]);
  });

  it("does the same for the exact count, and leaves the dot's quick answer at the default", async () => {
    const exact = fake(() => [{ n: 4 }]);
    expect(await peopleNewCount(exact.tx)).toBe(4);
    expect([exact.sent[0], exact.sent.at(-1)]).toEqual([RAISE, RESTORE]);
    const dot = fake(() => [{ any: true, cut: true }]);
    expect(await peopleNewCount(dot.tx, 1)).toBe(1);
    expect(dot.sent).toHaveLength(1);
  });
});
