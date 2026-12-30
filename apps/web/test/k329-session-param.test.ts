// K-329: a session with spaces reaches the bill routes still escaped, and the lookup matches the
// stored identifier exactly, so every California special-session bill was a 404 in production
// (/bills/ca/20252026%20Special%20Session%201/abx1-1, 2026-12-01). The routes now undo the escape
// before the shape check and the lookup. No database: the read records what it was asked.
import { describe, expect, it, vi } from "vitest";

const asked = vi.hoisted(() => ({ params: [] as unknown[][] }));
vi.mock("@/lib/cache", async (orig) => {
  const real = await orig<typeof import("@/lib/cache")>();
  return {
    ...real,
    sharedRead: async (_key: unknown, read: (client: unknown) => Promise<unknown>) =>
      read({
        query: async (sql: string, params: unknown[]) => {
          // K-413: the legislature list, read before any bill lookup.
          if (/select abbr from core\.jurisdictions/.test(sql)) return { rows: [{ abbr: "ca" }] };
          asked.params.push(params);
          return { rows: [] };
        },
      }),
  };
});

import { sessionParam } from "@/lib/billRoute";
import { parseBillFilters } from "@/lib/bill-filters";
import { billTermRedirect, loadBill } from "@/lib/data/pageLoads";

describe("sessionParam", () => {
  it("undoes the escape of a session with spaces", () => {
    expect(sessionParam("20252026%20Special%20Session%201")).toBe("20252026 Special Session 1");
    expect(sessionParam("20252026 Special Session 1")).toBe("20252026 Special Session 1");
    expect(sessionParam("2025-2026")).toBe("2025-2026");
  });

  it("keeps a malformed escape as it came", () => {
    expect(sessionParam("2025%E0%A4%A")).toBe("2025%E0%A4%A");
  });
});

describe("bill routes", () => {
  it("look up the stored identifier for an escaped session", async () => {
    asked.params = [];
    await loadBill("ca", "20252026%20Special%20Session%201", "abx1-1");
    expect(asked.params[0]).toEqual(["ca", "20252026 Special Session 1", "ABX1", 1]);
    asked.params = [];
    await billTermRedirect("ca", "20252026%20Special%20Session%201", "abx1-2", "", {});
    expect(asked.params[0]?.[1]).toBe("20252026 Special Session 1");
  });
});

describe("the /bills session filter", () => {
  it("keeps a session with spaces, as the session menu offers it", () => {
    const { filters } = parseBillFilters({ state: "ca", session: "20252026 Special Session 1" });
    expect(filters.session).toBe("20252026 Special Session 1");
    expect(parseBillFilters({ state: "wa", session: "2025-2026" }).filters.session).toBe("2025-2026");
    expect(parseBillFilters({ state: "wa", session: "../etc" }).filters.session).toBeNull();
    expect(parseBillFilters({ state: "wa", session: "x".repeat(81) }).filters.session).toBeNull();
  });
});
