// K-470 (decision 0523): two public pages that timed out in production on 2026-12-04.
// - A U.S. House committee page (and the chamber page) worked out the chamber's time zone once per
//   role row: 25,609 House roles, 1.65 s for one query, two such queries a page. The zone is now
//   read once, from the chamber the query is for.
// - A New York member's page read all 15,525 of the member's casts before choosing a page of 25
//   (2.9 s). With no search and no filter, the walk now stops once the page is full.
// The readers run here on a client that records their SQL.
import { readFileSync } from "node:fs";
import type { ClientBase } from "pg";
import { describe, expect, it } from "vitest";
import { chamberMakeup } from "@/lib/data/votePage";

function recorder() {
  const sql: string[] = [];
  const client = {
    query: async (text: string) => {
      sql.push(text);
      if (text.includes("from core.chambers ch")) {
        return {
          rows: [{ id: "us-lower", name: "House", seats: 435, memberTitle: "Representative", termYears: 2, sessionId: "s", sessionName: "119th", asOf: null, adapter: null, timeZone: "America/New_York" }],
        };
      }
      return { rows: [] };
    },
  } as unknown as ClientBase;
  return { sql, reader: { client } };
}

// The zone looked up from each row's own chamber, which runs once per role row.
const PER_ROW = /where tz_c\.id = [a-z]+\.chamber_id/;

describe("the chamber's sitting members", () => {
  it("reads the chamber's time zone once, not once per role", async () => {
    for (const unity of [false, true]) {
      const { sql, reader } = recorder();
      await chamberMakeup(reader, "us-lower", null, { unity });
      const sitting = sql.filter((s) => s.includes("tz_c.id"));
      expect(sitting.length).toBeGreaterThan(0);
      expect(sitting.filter((s) => PER_ROW.test(s))).toEqual([]);
    }
  });
});

describe("a member's vote record", () => {
  const src = readFileSync("lib/data/voteRecord.ts", "utf8");
  const keys = src.slice(src.indexOf("with keys as materialized"), src.indexOf("), page as materialized"));

  it("finds the member's roll calls from the session's, newest first, checking each for a cast", () => {
    expect(keys).toMatch(/exists \(select from core\.vote_casts f where f\.vote_id = v\.id and f\.person_id = \$1\)/);
    expect(keys).not.toMatch(/join core\.vote_casts/);
    expect(keys).toMatch(/order by v\.voted_on desc, v\.voted_at desc nulls last, v\.day_seq desc nulls last, v\.id desc/);
  });

  it("stops at the page's size only when no search or filter can drop a row", () => {
    expect(keys).toMatch(/\$\{unfiltered \? `limit \$\$\{rowParams\.length\}` : ""\}/);
    expect(src).toMatch(/const unfiltered = !query\.q && query\.filter === "all";/);
  });
});
