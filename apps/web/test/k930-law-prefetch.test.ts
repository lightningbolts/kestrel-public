// K-930 (decision 0831): a list of statutes, or a bill's text, never prefetches the statute pages it
// links to. A long list made dozens of /law/<state>/<cite> requests that the reader's next click
// cancelled, and each filled the data cache. Every <Link> in these files whose address is not a
// fixed word or an in-page anchor must say prefetch={false}.
import fs from "node:fs";
import path from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const root = path.resolve(__dirname, "..");
const FILES = [
  "components/LawViews.tsx",
  "components/Statutes.tsx",
  "components/BillText.tsx",
  "components/BillCodeChanges.tsx",
  "app/(public)/law/[state]/page.tsx",
  "app/(public)/law/[state]/[cite]/page.tsx",
];

function linksWithoutPrefetchOff(file: string): string[] {
  const source = ts.createSourceFile(file, fs.readFileSync(path.join(root, file), "utf8"), ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX);
  const found: string[] = [];
  const visit = (node: ts.Node) => {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && node.tagName.getText(source) === "Link") {
      const attrs = node.attributes.properties.filter(ts.isJsxAttribute);
      const href = attrs.find((a) => a.name.getText(source) === "href")?.initializer;
      const fixed =
        href !== undefined &&
        (ts.isStringLiteral(href) || (ts.isJsxExpression(href) && !!href.expression && ts.isStringLiteralLike(href.expression)));
      const off = attrs.some(
        (a) =>
          a.name.getText(source) === "prefetch" &&
          a.initializer !== undefined &&
          ts.isJsxExpression(a.initializer) &&
          a.initializer.expression?.kind === ts.SyntaxKind.FalseKeyword,
      );
      if (!fixed && !off) found.push(`${file}:${source.getLineAndCharacterOfPosition(node.getStart(source)).line + 1}`);
    }
    ts.forEachChild(node, visit);
  };
  visit(source);
  return found;
}

describe("statute links", () => {
  it.each(FILES)("%s prefetches nothing", (file) => {
    expect(linksWithoutPrefetchOff(file)).toEqual([]);
  });
});
