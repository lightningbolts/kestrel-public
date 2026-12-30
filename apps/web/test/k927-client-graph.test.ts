// K-927: the browser loads the on-device assistant, so nothing it imports at run time may reach the
// database. `next build` failed with "Can't resolve 'fs'" when it did.
import { existsSync, readdirSync, readFileSync, statSync } from "node:fs";
import { dirname, join, relative, resolve } from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const web = resolve(__dirname, "..");

function file(base: string): string | null {
  for (const path of [base, `${base}.ts`, `${base}.tsx`, join(base, "index.ts")]) {
    if (existsSync(path) && statSync(path).isFile()) return path;
  }
  return null;
}

/** The modules a file loads at run time, after TypeScript has dropped its type-only imports. */
function imports(path: string): string[] {
  const js = ts.transpileModule(readFileSync(path, "utf8"), {
    fileName: path,
    compilerOptions: { module: ts.ModuleKind.ESNext, target: ts.ScriptTarget.ESNext, jsx: ts.JsxEmit.Preserve },
  }).outputText;
  return ts.preProcessFile(js, true, true).importedFiles.map((f) => f.fileName);
}

function graph(entries: string[]): string[] {
  const seen = new Set<string>();
  const queue = [...entries];
  while (queue.length > 0) {
    const path = queue.pop()!;
    if (seen.has(path)) continue;
    seen.add(path);
    for (const name of imports(path)) {
      if (!name.startsWith(".") && !name.startsWith("@/")) continue;
      const next = file(name.startsWith("@/") ? join(web, name.slice(2)) : resolve(dirname(path), name));
      if (next && /\.tsx?$/.test(next)) queue.push(next);
    }
  }
  return [...seen].map((p) => relative(web, p));
}

describe("the on-device assistant's import graph (K-927)", () => {
  it("never reaches the database", () => {
    const dir = join(web, "lib/assistant/onDevice");
    const reached = graph(readdirSync(dir).map((f) => join(dir, f)));
    expect(reached).toContain("lib/assistant/onDevice/digest.ts");
    expect(reached).toContain("lib/stages.ts");
    expect(reached.filter((p) => /^lib\/db(\/|\.ts)/.test(p))).toEqual([]);
  });
});
