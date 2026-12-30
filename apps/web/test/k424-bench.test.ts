// K-424 (decision 0482): times searchBillText's statement on the large local sample
// (services/ingest/tests/k424_sample.py) before and after the windowed read. Skipped unless
// K424_BENCH_URL names the sample database; it never runs in `make test`.
//
//   K424_BENCH_URL=postgres://kestrel:kestrel@localhost:55424/k424 \
//   K424_BENCH_OLD=/path/to/the/old/textSearch.ts K424_BENCH_RUNS=5 \
//     npx vitest run test/k424-bench.test.ts
//
// K424_BENCH_ONLY=<name> runs one query (for cold runs after a restart); K424_BENCH_SIDE=old|new
// runs one side. K424_BENCH_CAPS=<candidates>,<phrase> times the new side at other caps than
// CANDIDATES and PHRASE_CANDIDATES, and K424_BENCH_WINDOWS=<n>,<n>,... with other windows than
// WINDOWS, and K424_BENCH_SETTINGS=<set local ...> with more planner settings (K-429, decision
// 0487). Appends to K424_BENCH_OUT (default /tmp/k424-bench.txt), per query and side: rows,
// statement time (ms) for each run, and the shared buffers hit and read in the first run's plan
// (explain analyze, its time first).
import { appendFileSync } from "node:fs";
import { Client } from "pg";
import { describe, expect, it } from "vitest";
import { CANDIDATES, PARSE_SQL, PHRASE_CANDIDATES, WINDOWS, searchSql, textQuery } from "@/lib/data/textSearch";

const url = process.env.K424_BENCH_URL;
const runs = Number(process.env.K424_BENCH_RUNS ?? 3);
const [candidates, phraseCap] = (process.env.K424_BENCH_CAPS ?? `${CANDIDATES},${PHRASE_CANDIDATES}`).split(",").map(Number);
const caps = { candidates: candidates!, phrase: phraseCap! };
const windows = process.env.K424_BENCH_WINDOWS ? process.env.K424_BENCH_WINDOWS.split(",").map(Number) : [...WINDOWS];

// Share of the sample's 465,396 chunks holding the words (loose) and, for a phrase, the phrase.
const QUERIES: Record<string, { q: string; abbr?: string; all?: boolean; stages?: string[] }> = {
  one: { q: "section" }, // 83%
  two: { q: "prior author" }, // 24%, the production example
  twoCommon: { q: "state department" }, // 75%
  phrase: { q: '"public health"' }, // 17.5%
  phraseNever: { q: '"prior author"' }, // words 24%, phrase 0: every loose candidate checked
  medium: { q: "ferguson" }, // 1.5%
  rare: { q: "experiment ferguson" }, // 0.16%
  oneAll: { q: "section", all: true },
  twoState: { q: "prior author", abbr: "k3" }, // one legislature of ten
  phraseState: { q: '"public health"', abbr: "k3" },
  oneStage: { q: "section", stages: ["enacted"] }, // one stage of six
  twoStageState: { q: "prior author", abbr: "k3", stages: ["enacted"] },
  rareStageState: { q: "experiment ferguson", abbr: "k3", stages: ["enacted"] },
};

// The settings searchBillText makes after enable_seqscan (decision 0482).
// K424_BENCH_SETTINGS adds more (K-429).
const NEW_SETTINGS = `set local cpu_tuple_cost = 1; set local effective_io_concurrency = 64; ${process.env.K424_BENCH_SETTINGS ?? ""}`;

type Plan = { "Shared Hit Blocks"?: number; "Shared Read Blocks"?: number; Plans?: Plan[] };

describe.skipIf(!url)("K-424 bench", () => {
  it("times the old and new statements", async () => {
    const c = new Client({ connectionString: url });
    await c.connect();
    const old = process.env.K424_BENCH_OLD
      ? ((await import(/* @vite-ignore */ process.env.K424_BENCH_OLD)) as { searchSql: (p: boolean) => string })
      : null;
    const sides: [string, (p: boolean) => string][] = [["new", (p) => searchSql(p, windows.length, caps)]];
    if (old) sides.unshift(["old", old.searchSql]);
    const only = process.env.K424_BENCH_ONLY;
    const side = process.env.K424_BENCH_SIDE;
    const out: string[] = [];
    const answers = new Map<string, string>();
    try {
      // With K424_BENCH_WARMUP, first a search for a word no text holds, on both sides: after a
      // restart it loads the catalogs and the date indexes' upper pages, as any earlier search in
      // production would have, so the next query's reads are its own.
      const entries = Object.entries(QUERIES);
      if (process.env.K424_BENCH_WARMUP) entries.unshift(["warmup", { q: "zzyzxqk", abbr: only?.endsWith("State") ? "k3" : undefined }]);
      for (const [name, { q, abbr, all, stages }] of entries) {
        if (only && name !== only && name !== "warmup") continue;
        await c.query("begin");
        await c.query("set local enable_seqscan = off");
        const t0 = performance.now();
        const parsed = (await c.query(PARSE_SQL, [textQuery(q), windows, abbr ?? null, null])).rows[0] as {
          q: string;
          phrase: boolean;
          loose: string;
          sessions: string[] | null;
          since: (string | null)[];
        };
        const parseMs = Math.round(performance.now() - t0);
        await c.query("commit");
        for (const [label, sql] of sides) {
          if (side && label !== side) continue;
          const params =
            label === "new"
              ? [parsed.loose, parsed.q, parsed.sessions, !all, stages ?? [], 0, 20, parsed.since]
              : [parsed.loose, parsed.q, abbr ?? null, null, !all, stages ?? [], 0, 20];
          const times: number[] = [];
          let rows = 0;
          // With K424_BENCH_TEXT, the text plan first (the cold one), then the rest.
          if (process.env.K424_BENCH_TEXT && name !== "warmup") {
            await c.query("begin");
            await c.query("set local enable_seqscan = off");
            if (label === "new") await c.query(NEW_SETTINGS);
            const x = await c.query(`explain (analyze, buffers) ${sql(parsed.phrase)}`, params);
            await c.query("commit");
            out.push(x.rows.map((r) => r["QUERY PLAN"]).join("\n"));
          }
          // The plan first, so a cold run's reads show in it; its time is the first figure.
          await c.query("begin");
          await c.query("set local enable_seqscan = off");
          if (label === "new") await c.query(NEW_SETTINGS);
          const e = await c.query(`explain (analyze, buffers, format json) ${sql(parsed.phrase)}`, params);
          await c.query("commit");
          const top = (e.rows[0]["QUERY PLAN"] as { Plan: Plan; "Execution Time": number }[])[0]!;
          const plan = top.Plan;
          times.push(Math.round(top["Execution Time"]));
          for (let i = 0; i < runs; i++) {
            await c.query("begin");
            await c.query("set local statement_timeout = '120s'");
            await c.query("set local enable_seqscan = off");
            if (label === "new") await c.query(NEW_SETTINGS);
            const t0 = performance.now();
            const r = await c.query(sql(parsed.phrase), params);
            times.push(Math.round(performance.now() - t0));
            rows = r.rows.length;
            const prior = answers.get(name);
            const got = JSON.stringify(r.rows);
            if (prior !== undefined && prior !== got) out.push(`${name} ${label}: a different answer`);
            answers.set(name, got);
            await c.query("commit");
          }
          if (name === "warmup") continue;
          out.push(
            `${name.padEnd(12)} ${label} rows=${rows} parse=${parseMs} ms=${times.join(",")} hit=${plan["Shared Hit Blocks"]} read=${plan["Shared Read Blocks"]}`,
          );
        }
      }
    } finally {
      await c.end();
    }
    appendFileSync(process.env.K424_BENCH_OUT ?? "/tmp/k424-bench.txt", `${out.join("\n")}\n`);
    expect(out.length).toBeGreaterThan(0);
  }, 900_000);
});
