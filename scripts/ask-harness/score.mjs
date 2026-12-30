#!/usr/bin/env node
// K-817: scores a run of runner.js against questions.json.
//   node scripts/ask-harness/score.mjs results.json [questions.json] [--tier=hard|base]
// Prints one line per question and a pass count; exits 1 when any question fails.
import "./runner.js";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const args = process.argv.slice(2);
const tier = args.find(arg => arg.startsWith("--tier="))?.slice(7);
const [resultsPath, questionsPath = join(dirname(fileURLToPath(import.meta.url)), "questions.json")] = args.filter(arg => !arg.startsWith("--tier="));
if (!resultsPath) { console.error("usage: score.mjs results.json [questions.json] [--tier=hard|base]"); process.exit(2); }
const { questions } = JSON.parse(readFileSync(questionsPath, "utf8"));
const results = JSON.parse(readFileSync(resultsPath, "utf8"));
const byId = new Map(results.map((r) => [r.id, r]));

const { score, turns } = globalThis.askHarnessScoring;
export { score };
const cases = turns(questions.filter(q => !tier || (q.tier ?? "base") === tier));
if (!cases.length) { console.error("No matching questions"); process.exit(2); }

let passed = 0;
for (const q of cases) {
  const r = byId.get(q.id);
  const reasons = score(q, r);
  if (!reasons.length) passed += 1;
  const calls = r?.calls?.map((c) => `${c.name}${c.ok ? "" : "✗"}`).join(" → ") || "no calls";
  console.log(`${reasons.length ? "FAIL" : "pass"}  ${q.id.padEnd(13)} ${String(r?.seconds ?? "-").padStart(3)}s  ${r?.mode ?? "-"} ${r?.model ?? "-"}  ${calls}`);
  for (const reason of reasons) console.log(`        ${reason}`);
}
console.log(`\n${passed} of ${cases.length} passed`);
process.exit(passed === cases.length ? 0 : 1);
