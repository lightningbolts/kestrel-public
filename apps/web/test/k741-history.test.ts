// K-741: threadPage counts the user's threads only on a full first page. A short first page and
// every cursor page are below the cap by construction, so they answer nearCap false without the
// count (finding 4). The response shape is unchanged.
import type { ClientBase } from "pg";
import { describe, expect, it } from "vitest";
import { NEAR_CAP, THREAD_PAGE, threadPage } from "@/lib/assistant/history";

const row = (n: number) => ({
  id: `00000000-0000-7000-8000-${String(n).padStart(12, "0")}`,
  title: `thread ${n}`,
  updatedAt: new Date(2026, 11, 11, 12, 0, n).toISOString(),
  messageCount: 0,
  workspaceId: null,
});

/** A client that answers the page query with `rows` and the count query with `count`. */
function fake(rows: unknown[], count = NEAR_CAP + 100) {
  const calls: string[] = [];
  const client = {
    query: async (text: string) => {
      calls.push(text);
      return { rows: /count\(\*\)/.test(text) ? [{ n: count }] : rows };
    },
  } as unknown as ClientBase;
  return { client, calls };
}

const counts = (calls: string[]) => calls.filter((sql) => /count\(\*\)/.test(sql)).length;

describe("threadPage's nearCap count", () => {
  it("counts a full first page", async () => {
    const { client, calls } = fake(Array.from({ length: THREAD_PAGE + 1 }, (_, i) => row(i)));
    const page = await threadPage(client, "user-1", null);
    expect(counts(calls)).toBe(1);
    expect(page.nearCap).toBe(true);
    expect(page.threads).toHaveLength(THREAD_PAGE);
    expect(page.next).not.toBeNull();
  });

  it("does not count a short first page, and says nearCap is false", async () => {
    const { client, calls } = fake(Array.from({ length: THREAD_PAGE - 1 }, (_, i) => row(i)));
    const page = await threadPage(client, "user-1", null);
    expect(counts(calls)).toBe(0);
    expect(page.nearCap).toBe(false);
    expect(page.threads).toHaveLength(THREAD_PAGE - 1);
    expect(page.next).toBeNull();
  });

  it("does not count a cursor page", async () => {
    const { client, calls } = fake(Array.from({ length: THREAD_PAGE + 1 }, (_, i) => row(i)));
    const page = await threadPage(client, "user-1", { updatedAt: "2026-12-11T12:00:00.000Z", id: row(0).id });
    expect(counts(calls)).toBe(0);
    expect(page.nearCap).toBe(false);
    expect(page.next).not.toBeNull();
  });
});
