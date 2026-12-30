// K-940 fix round: React Server Components cannot serialize an ordinary function passed as a prop
// to a Client Component. Both workspace bill pages passed a factory that returned a bound Server
// Action; Next threw "Functions cannot be passed directly to Client Components" at run time for
// every member. This test uses the TypeScript type checker to walk every prop the two pages give
// each imported Client Component and refuses a callable value that is not a Server Action reference
// (an import from a "use server" module, or a .bind() of one). It also checks SavedViews stays a
// Server Component, which is the preferred fix.
import { join } from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";

const ROOT = join(__dirname, "..");
const PAGES = ["app/w/[ws]/(home)/page.tsx", "app/w/[ws]/lists/[id]/page.tsx"];

const config = ts.readConfigFile(join(ROOT, "tsconfig.json"), ts.sys.readFile);
const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, ROOT);
const program = ts.createProgram(PAGES.map((p) => join(ROOT, p)), parsed.options);
const checker = program.getTypeChecker();

function directive(file: string): "use client" | "use server" | null {
  const sf = program.getSourceFile(file);
  if (!sf) return null;
  for (const stmt of sf.statements) {
    if (ts.isExpressionStatement(stmt) && ts.isStringLiteral(stmt.expression)) {
      if (stmt.expression.text === "use client" || stmt.expression.text === "use server") return stmt.expression.text;
    }
  }
  return null;
}

function resolve(from: string, spec: string): string | null {
  const r = ts.resolveModuleName(spec, from, parsed.options, ts.sys).resolvedModule;
  return r ? r.resolvedFileName : null;
}

type ImportInfo = { target: string | null; kind: "client" | "server" | "plain" };

function importsOf(file: string): Map<string, ImportInfo> {
  const out = new Map<string, ImportInfo>();
  const sf = program.getSourceFile(file);
  if (!sf) return out;
  for (const stmt of sf.statements) {
    if (!ts.isImportDeclaration(stmt) || !ts.isStringLiteral(stmt.moduleSpecifier)) continue;
    const target = resolve(file, stmt.moduleSpecifier.text);
    const d = target ? directive(target) : null;
    const kind = d === "use client" ? "client" : d === "use server" ? "server" : "plain";
    const clause = stmt.importClause;
    if (!clause) continue;
    if (clause.name) out.set(clause.name.text, { target, kind });
    if (clause.namedBindings && ts.isNamedImports(clause.namedBindings)) {
      for (const el of clause.namedBindings.elements) out.set(el.name.text, { target, kind });
    }
  }
  return out;
}

function unwrap(expr: ts.Expression): ts.Expression {
  let e = expr;
  while (
    ts.isParenthesizedExpression(e) ||
    ts.isAsExpression(e) ||
    ts.isSatisfiesExpression(e) ||
    ts.isNonNullExpression(e)
  ) {
    e = e.expression;
  }
  return e;
}

function callable(type: ts.Type): boolean {
  if (type.getCallSignatures().length > 0) return true;
  return type.isUnionOrIntersection() && type.types.some(callable);
}

function violationsOf(file: string): string[] {
  const sf = program.getSourceFile(file);
  if (!sf) return [`${file}: not found`];
  const imports = importsOf(file);
  const out: string[] = [];
  const isServerReference = (e: ts.Expression, seen = new Set<ts.Node>()): boolean => {
    const x = unwrap(e);
    if (ts.isIdentifier(x)) {
      if (imports.get(x.text)?.kind === "server") return true;
      const decl = checker.getSymbolAtLocation(x)?.valueDeclaration;
      if (decl && ts.isVariableDeclaration(decl) && decl.initializer && !seen.has(decl)) {
        seen.add(decl);
        return isServerReference(decl.initializer, seen);
      }
      return false;
    }
    if (ts.isCallExpression(x) && ts.isPropertyAccessExpression(x.expression) && x.expression.name.text === "bind") {
      return isServerReference(x.expression.expression, seen);
    }
    return false;
  };
  const checkValue = (raw: ts.Expression, where: string): void => {
    const e = unwrap(raw);
    if (ts.isObjectLiteralExpression(e)) {
      for (const p of e.properties) {
        if (ts.isPropertyAssignment(p)) checkValue(p.initializer, `${where}.${p.name.getText(sf)}`);
        else if (ts.isShorthandPropertyAssignment(p)) checkValue(p.name, `${where}.${p.name.text}`);
        else if (ts.isSpreadAssignment(p)) checkValue(p.expression, where);
      }
      return;
    }
    if (ts.isArrayLiteralExpression(e)) {
      for (const el of e.elements) checkValue(el, where);
      return;
    }
    if (ts.isConditionalExpression(e)) {
      checkValue(e.whenTrue, where);
      checkValue(e.whenFalse, where);
      return;
    }
    if (
      ts.isBinaryExpression(e) &&
      [ts.SyntaxKind.QuestionQuestionToken, ts.SyntaxKind.BarBarToken, ts.SyntaxKind.AmpersandAmpersandToken].includes(
        e.operatorToken.kind,
      )
    ) {
      checkValue(e.left, where);
      checkValue(e.right, where);
      return;
    }
    if (callable(checker.getTypeAtLocation(e)) && !isServerReference(e)) {
      out.push(`${where}: ${e.getText(sf).slice(0, 120)}`);
    }
  };
  const visit = (node: ts.Node): void => {
    if (ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) {
      const tag = node.tagName;
      const tagName = ts.isIdentifier(tag) ? tag.text : tag.getText(sf);
      const imported = ts.isIdentifier(tag) ? imports.get(tag.text) : undefined;
      if (imported?.kind === "client") {
        for (const attr of node.attributes.properties) {
          if (ts.isJsxAttribute(attr) && attr.initializer && ts.isJsxExpression(attr.initializer)) {
            const expr = attr.initializer.expression;
            if (expr) checkValue(expr, `${file} <${tagName}> ${attr.name.getText(sf)}`);
          }
        }
      }
    }
    ts.forEachChild(node, visit);
  };
  visit(sf);
  return out;
}

describe("props passed to Client Components on the workspace bill pages", () => {
  it("SavedViews is a Server Component, not a Client Component", () => {
    expect(directive(join(ROOT, "components/SavedViews.tsx"))).not.toBe("use client");
  });

  it("pass only serializable data or Server Action references, never an ordinary function", () => {
    const found = PAGES.flatMap((p) => violationsOf(join(ROOT, p)));
    expect(found).toEqual([]);
  });
});
