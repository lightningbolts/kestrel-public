// K-925 (decision 0826): perRequest is a memo keyed by the Worker's per-invocation ExecutionContext,
// and nothing under app/ or lib/ may import cache from React again.
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";
import { beforeEach, describe, expect, it, vi } from "vitest";

const state = vi.hoisted(() => ({ ctx: null as object | null }));
vi.mock("@opennextjs/cloudflare", () => ({
  getCloudflareContext: () => {
    if (!state.ctx) throw new Error("no context");
    return { ctx: state.ctx };
  },
}));

import { argsKey, perRequest } from "@/lib/requestCache";

beforeEach(() => {
  state.ctx = {};
});

describe("perRequest", () => {
  it("shares one call per context and arguments", async () => {
    const fn = vi.fn(async (a: string) => a.toUpperCase());
    const memo = perRequest(fn);
    expect(await memo("x")).toBe("X");
    expect(await memo("x")).toBe("X");
    await memo("y");
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("shares an in-flight promise", async () => {
    let release!: (v: number) => void;
    const fn = vi.fn(() => new Promise<number>((r) => (release = r)));
    const memo = perRequest(fn);
    const first = memo();
    const second = memo();
    expect(first).toBe(second);
    release(7);
    expect(await first).toBe(7);
    expect(fn).toHaveBeenCalledTimes(1);
  });

  it("starts fresh for another context", async () => {
    const fn = vi.fn(async () => ({}));
    const memo = perRequest(fn);
    const one = await memo();
    state.ctx = {};
    const two = await memo();
    expect(one).not.toBe(two);
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("does not memoize without a context", async () => {
    state.ctx = null;
    const fn = vi.fn(async () => 1);
    const memo = perRequest(fn);
    await memo();
    await memo();
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("drops a rejected promise, so a failure is not replayed", async () => {
    const fn = vi.fn<() => Promise<string>>().mockRejectedValueOnce(new Error("boom")).mockResolvedValue("ok");
    const memo = perRequest(fn);
    await expect(memo()).rejects.toThrow("boom");
    expect(await memo()).toBe("ok");
    expect(await memo()).toBe("ok");
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("does not memoize a synchronous throw", () => {
    const fn = vi.fn<() => string>().mockImplementationOnce(() => {
      throw new Error("sync");
    });
    fn.mockReturnValue("fine");
    const memo = perRequest(fn);
    expect(() => memo()).toThrow("sync");
    expect(memo()).toBe("fine");
  });

  it("does not memoize when an argument is not a primitive", () => {
    const fn = vi.fn((o: { a: number }) => o.a);
    const memo = perRequest(fn);
    memo({ a: 1 });
    memo({ a: 1 });
    expect(fn).toHaveBeenCalledTimes(2);
  });

  it("keeps each function's results apart", async () => {
    const a = perRequest(async () => "a");
    const b = perRequest(async () => "b");
    expect(await a()).toBe("a");
    expect(await b()).toBe("b");
  });
});

describe("argsKey", () => {
  it("has no collisions between look-alike argument lists", () => {
    const lists: unknown[][] = [
      ["a", "b"],
      ["a\0b"],
      ["a,b"],
      ['a","b'],
      [null],
      [undefined],
      ["null"],
      ["undefined"],
      [0],
      ["0"],
      [false],
      ["false"],
      [1n],
      [1],
      ["1"],
      [],
      [""],
      ["", ""],
      [-0],
    ];
    const keys = lists.map((l) => argsKey(l));
    expect(new Set(keys).size).toBe(lists.length);
  });
});

describe("guard", () => {
  const root = path.resolve(__dirname, "..");
  const files: string[] = [];
  const walk = (dir: string) => {
    for (const e of fs.readdirSync(dir, { withFileTypes: true })) {
      const p = path.join(dir, e.name);
      if (e.isDirectory()) {
        if (e.name !== "node_modules") walk(p);
      } else if (/\.(ts|tsx|mts|js|jsx)$/.test(e.name)) files.push(p);
    }
  };
  walk(path.join(root, "app"));
  walk(path.join(root, "lib"));

  it("scans the source", () => {
    expect(files.length).toBeGreaterThan(100);
  });

  it("finds no use of React's cache under app or lib", () => {
    const offenders = files.filter((f) => usesReactCache(fs.readFileSync(f, "utf8")));
    expect(offenders.map((f) => path.relative(root, f))).toEqual([]);
  });
});

/** True when the source reaches `cache` from "react" by any import, namespace, require, or destructuring. */
function usesReactCache(source: string): boolean {
  const sf = ts.createSourceFile("source.tsx", source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const isReact = (n: ts.Node | undefined) => !!n && ts.isStringLiteralLike(n) && n.text === "react";
  const unwrap = (e: ts.Expression): ts.Expression =>
    ts.isParenthesizedExpression(e) || ts.isAwaitExpression(e) || ts.isAsExpression(e) || ts.isNonNullExpression(e) ? unwrap(e.expression) : e;
  const loadsReact = (e: ts.Expression): boolean => {
    const c = unwrap(e);
    return (
      ts.isCallExpression(c) &&
      (c.expression.kind === ts.SyntaxKind.ImportKeyword || (ts.isIdentifier(c.expression) && c.expression.text === "require")) &&
      isReact(c.arguments[0])
    );
  };
  // Names that hold the whole module: `import React`, `import * as R`, `import R = require("react")`.
  const spaces = new Set<string>();
  const isSpace = (e: ts.Expression) => {
    const c = unwrap(e);
    return (ts.isIdentifier(c) && spaces.has(c.text)) || loadsReact(c);
  };
  for (const s of sf.statements) {
    if (ts.isImportDeclaration(s) && isReact(s.moduleSpecifier)) {
      const clause = s.importClause;
      if (clause?.name) spaces.add(clause.name.text);
      const bindings = clause?.namedBindings;
      if (bindings && ts.isNamespaceImport(bindings)) spaces.add(bindings.name.text);
    } else if (ts.isImportEqualsDeclaration(s) && ts.isExternalModuleReference(s.moduleReference) && isReact(s.moduleReference.expression)) {
      spaces.add(s.name.text);
    }
  }
  let found = false;
  const visit = (n: ts.Node) => {
    if (found) return;
    if (ts.isImportDeclaration(n) && isReact(n.moduleSpecifier)) {
      const bindings = n.importClause?.namedBindings;
      if (bindings && ts.isNamedImports(bindings) && bindings.elements.some((el) => (el.propertyName ?? el.name).text === "cache")) found = true;
    } else if (ts.isExportDeclaration(n) && isReact(n.moduleSpecifier)) {
      const clause = n.exportClause;
      if (!clause || (ts.isNamedExports(clause) && clause.elements.some((el) => (el.propertyName ?? el.name).text === "cache"))) found = true;
    } else if (ts.isPropertyAccessExpression(n)) {
      if (n.name.text === "cache" && isSpace(n.expression)) found = true;
    } else if (ts.isElementAccessExpression(n)) {
      if (ts.isStringLiteralLike(n.argumentExpression) && n.argumentExpression.text === "cache" && isSpace(n.expression)) found = true;
    } else if (ts.isVariableDeclaration(n) && n.initializer && ts.isObjectBindingPattern(n.name) && isSpace(n.initializer)) {
      if (n.name.elements.some((el) => ((el.propertyName ?? el.name) as ts.Identifier | ts.StringLiteral).text === "cache")) found = true;
    }
    ts.forEachChild(n, visit);
  };
  visit(sf);
  return found;
}

describe("guard parser", () => {
  const bad: Record<string, string> = {
    "named import": `import { cache } from "react";`,
    "named import with others": `import { useState, cache as memo } from 'react';`,
    "type-position default plus named": `import React, { cache } from "react";`,
    "multi-line named import": `import {\n  use,\n  cache,\n} from "react";`,
    "namespace import": `import * as R from "react";\nexport const f = R.cache(() => 1);`,
    "default import member call": `import React from "react";\nexport const f = React.cache(() => 1);`,
    "default import element access": `import React from "react";\nexport const f = React["cache"](() => 1);`,
    "destructured namespace": `import * as R from "react";\nconst { cache } = R;`,
    "re-export": `export { cache } from "react";`,
    "export star": `export * from "react";`,
    "require member": `const c = require("react").cache;`,
    "require destructure": `const { cache } = require("react");`,
    "import equals": `import R = require("react");\nR.cache(() => 1);`,
    "dynamic import": `const c = (await import("react")).cache;`,
  };
  const good: Record<string, string> = {
    "hooks only": `import { useState, useEffect } from "react";`,
    "namespace without cache": `import * as React from "react";\nReact.useState(0);`,
    "own cache name": `import { cache } from "@/lib/cache";`,
    "member of something else": `import React from "react";\nconst x = {} as { cache: number };\nx.cache;`,
    "text in a string": `const s = 'import { cache } from "react"';`,
    "comment": `// import { cache } from "react"`,
  };
  for (const [name, source] of Object.entries(bad)) {
    it(`catches ${name}`, () => expect(usesReactCache(source)).toBe(true));
  }
  for (const [name, source] of Object.entries(good)) {
    it(`allows ${name}`, () => expect(usesReactCache(source)).toBe(false));
  }
});
