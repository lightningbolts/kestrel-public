// K-930 (decision 0831): the search dialog (28 kB) is not in the first load of any page. The keyboard
// component, which every page carries, reaches it only through a dynamic import.
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const file = path.resolve(__dirname, "../components/Keyboard.tsx");
const source = ts.createSourceFile(file, fs.readFileSync(file, "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);

describe("Keyboard.tsx", () => {
  it("imports the search dialog dynamically, never statically", () => {
    const staticImports = source.statements
      .filter(ts.isImportDeclaration)
      .map((d) => (d.moduleSpecifier as ts.StringLiteral).text);
    expect(staticImports.filter((s) => s.includes("SearchDialog"))).toEqual([]);
    const dynamicImports: string[] = [];
    const visit = (n: ts.Node) => {
      if (ts.isCallExpression(n) && n.expression.kind === ts.SyntaxKind.ImportKeyword && ts.isStringLiteral(n.arguments[0]!)) {
        dynamicImports.push(n.arguments[0].text);
      }
      ts.forEachChild(n, visit);
    };
    visit(source);
    expect(dynamicImports).toContain("./SearchDialog");
  });
});
