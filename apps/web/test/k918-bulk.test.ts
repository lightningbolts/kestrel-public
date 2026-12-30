import { expect, it, vi } from "vitest";
import { addBills } from "@/lib/data/lists";
import type { WorkspaceTx } from "@/lib/db";

function workspace(plan = "team", count = 0) {
  const query = vi.fn(async (sql: string, params: unknown[]) => {
    if (sql.includes("from app.watchlists l")) return { rows: [{ id: "list", clientId: null }] };
    if (sql.includes("from core.jurisdictions")) return { rows: [{ abbr: "wa" }] };
    if (sql.includes("pg_advisory")) return { rows: [] };
    if (sql.includes("count(distinct bill_id)")) return { rows: [{ count, present: [] }] };
    // Followed and listed rules share the allowance (K-944); this workspace has none.
    if (sql.includes("from app.rule_follows")) return { rows: [{ count: 0, present: 0 }] };
    if (sql.includes("from app.watchlist_items")) return { rows: count ? [{ id: "1" }] : [] };
    if (sql.includes("regexp_replace")) {
      expect(params[1]).toContain("HJRA");
      return { rows: [{ compact: "HJRA", id: "letter", identifier: "HJR A" }] };
    }
    if (sql.includes("from core.bills")) {
      expect(sql).toMatch(/start_date desc nulls last fetch first 1 row with ties/);
      return { rows: (params[2] as number[]).flatMap((n, idx) => {
        if (!n) return [];
        const bill = { idx, id: String(n), identifier: "HB " + n };
        return n === 999 ? [bill, { ...bill, id: "tie" }] : [bill];
      }) };
    }
    if (sql.includes("insert into app.watchlist_items")) {
      expect(sql).toContain("insert into app.audit_log");
      return { rows: (params[2] as string[]).filter(id => !count || id !== "1").map(id => ({ id })) };
    }
    throw new Error(sql);
  });
  const tx = { ws: { id: "ws", userId: "user", plan }, client: { query } } as unknown as WorkspaceTx;
  return { query, paste: (text: string) => addBills(tx, "list", "wa", text) };
}

it("keeps spaced identifiers intact and separates aliases, tied sessions, misses and display forms", async () => {
  const { paste } = workspace();
  const result = await paste("HB 1001; ESHB 1001, HB 999\nunknown; H.J.R. A");
  expect(result.added).toEqual(["HB 1001", "HJR A"]);
  expect(result.duplicate).toEqual(["ESHB 1001"]);
  expect(result.ambiguous).toEqual(["HB 999"]);
  expect(result.unresolved).toEqual(["unknown"]);
  expect(result.error).toContain("HB 999");
});

it("limits the whole paste under one lock, preserving existing bills and the unprocessed tail", async () => {
  const { query, paste } = workspace("public", 1);
  const inputs = Array.from({ length: 202 }, (_, i) => "HB " + (i + 1));
  const result = await paste(inputs.join(","));
  expect(result.already).toEqual(["HB 1"]);
  expect(result.added).toEqual(inputs.slice(1, 25));
  expect(result.overLimit).toEqual(inputs.slice(25, 200));
  expect(result.truncated).toEqual(inputs.slice(200));
  expect(result.error).toContain("200");
  expect(query.mock.calls.filter(([sql]) => sql.includes("pg_advisory"))).toHaveLength(1);
  expect(query.mock.calls.length).toBeLessThanOrEqual(8);
});
