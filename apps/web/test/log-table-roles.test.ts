// On phones a .t.log table is laid out as stacked lines (globals.css), and some browsers stop
// exposing native table semantics once CSS replaces the table layout. Every .t.log table therefore
// carries explicit ARIA table roles on each element, so screen readers keep row and column
// navigation (decision 0047).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join, relative } from "node:path";
import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..");
const ROLES: Record<string, string> = { table: "table", thead: "rowgroup", tbody: "rowgroup", tr: "row", th: "columnheader", td: "cell" };

function walk(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const full = join(dir, name);
    return statSync(full).isDirectory() ? walk(full) : /\.tsx$/.test(name) ? [full] : [];
  });
}

const tables = ["app", "components"].flatMap((d) => walk(join(ROOT, d))).flatMap((f) => {
  const src = readFileSync(f, "utf8");
  return [...src.matchAll(/<table[^>]*className="t log"[^>]*>[\s\S]*?<\/table>/g)].map((m, i) => ({
    name: `${relative(ROOT, f)} #${i + 1}`,
    body: m[0],
  }));
});

describe(".t.log tables", () => {
  it("exist", () => {
    expect(tables.length).toBeGreaterThan(0);
  });

  it.each(tables.map((t) => [t.name, t.body]))("%s gives every table element its role", (_name, body) => {
    const missing = [...body.matchAll(/<(table|thead|tbody|tr|th|td)(?=[\s>/])([^>]*)>/g)]
      .filter(([, tag, attrs]) => !attrs!.includes(`role="${ROLES[tag!]}"`))
      .map(([whole]) => whole);
    expect(missing).toEqual([]);
  });
});
