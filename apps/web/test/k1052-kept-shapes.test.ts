// K-1052 (decision 0920): entries in lib/kept.ts outlive a release, so a kind whose value changes
// shape needs a new number in SHAPES, or new code is handed what old code kept.
//
// This reads the type of every kept value with the TypeScript compiler and compares it, spelled out
// in full, with test/k1052-kept-shapes.json. To change a shape: raise the kind's number in SHAPES,
// then run this file once with KESTREL_RECORD_SHAPES=1. It will not record a new shape under an old
// number.
import { readFileSync, writeFileSync } from "node:fs";
import path from "node:path";
import ts from "typescript";
import { describe, expect, it } from "vitest";
import { SHAPES } from "@/lib/kept";

type Shapes = Record<string, { number: number; shape: string }>;
const ROOT = path.resolve(__dirname, "..");
const RECORD = path.join(__dirname, "k1052-kept-shapes.json");

/** A type spelled out to its last field, with fields and choices in a fixed order. */
function spell(checker: ts.TypeChecker, type: ts.Type, above: readonly ts.Type[] = []): string {
  const next = (t: ts.Type) => spell(checker, t, [...above, type]);
  if (above.includes(type)) return "(itself)";
  if (type.isUnion()) return [...new Set(type.types.map(next))].sort().join(" | ");
  if (type.isIntersection()) {
    // A plain object, whatever it was put together from.
    if (type.types.every((t) => !(t.flags & ts.TypeFlags.Object))) return checker.typeToString(type);
  } else if (!(type.flags & ts.TypeFlags.Object)) return checker.typeToString(type, undefined, ts.TypeFormatFlags.NoTruncation);
  if (type.symbol?.name === "Date") return "Date";
  if (checker.isTupleType(type)) return `[${checker.getTypeArguments(type as ts.TypeReference).map(next).join(", ")}]`;
  if (checker.isArrayType(type)) return `(${next(checker.getTypeArguments(type as ts.TypeReference)[0]!)})[]`;
  const fields = checker.getPropertiesOfType(type).map((field) => {
    const optional = field.flags & ts.SymbolFlags.Optional ? "?" : "";
    return `${field.name}${optional}: ${next(checker.getTypeOfSymbol(field))}`;
  });
  const index = checker.getIndexInfosOfType(type).map((info) => `[${checker.typeToString(info.keyType)}]: ${next(info.type)}`);
  return `{ ${[...index, ...fields.sort()].join("; ")} }`;
}

function shapesNow(): Shapes {
  const config = ts.readConfigFile(path.join(ROOT, "tsconfig.json"), ts.sys.readFile).config as { compilerOptions: object };
  const { options } = ts.convertCompilerOptionsFromJson(config.compilerOptions, ROOT);
  const file = path.join(ROOT, "lib/kept.ts");
  const program = ts.createProgram([file], { ...options, incremental: false, noEmit: true });
  const checker = program.getTypeChecker();
  const source = program.getSourceFile(file)!;
  const alias = source.statements.find((s): s is ts.TypeAliasDeclaration => ts.isTypeAliasDeclaration(s) && s.name.text === "KeptValues")!;
  return Object.fromEntries(
    checker.getPropertiesOfType(checker.getTypeFromTypeNode(alias.type)).map((kind) => [
      kind.name,
      { number: SHAPES[kind.name as keyof typeof SHAPES], shape: spell(checker, checker.getTypeOfSymbol(kind)) },
    ]),
  );
}

/** What is wrong, if anything: a shape changed under its old number, or a number not yet recorded. */
function problems(now: Shapes, recorded: Shapes): string[] {
  return Object.entries(now).flatMap(([kind, { number, shape }]) => {
    const old = recorded[kind];
    if (old && old.shape !== shape && number <= old.number)
      return [`"${kind}" holds something else now: raise its number in SHAPES (lib/kept.ts) above ${old.number}`];
    if (!old || old.number !== number || old.shape !== shape) return [`"${kind}" is not recorded: run this file with KESTREL_RECORD_SHAPES=1`];
    return [];
  });
}

describe("the shapes of kept entries", () => {
  it("change only with their number", { timeout: 120_000 }, () => {
    const now = shapesNow();
    expect(Object.keys(now).sort()).toEqual(Object.keys(SHAPES).sort());
    // A type the compiler could not resolve would hide every later change to it.
    for (const [kind, { shape }] of Object.entries(now)) expect(shape, kind).not.toMatch(/(^|: |\()any\b/);
    let recorded = JSON.parse(readFileSync(RECORD, "utf8")) as Shapes;
    if (process.env.KESTREL_RECORD_SHAPES === "1" && !problems(now, recorded).some((p) => p.includes("raise its number"))) {
      writeFileSync(RECORD, `${JSON.stringify(now, null, 2)}\n`);
      recorded = now;
    }
    expect(problems(now, recorded)).toEqual([]);
  });

  it("are refused when a field is added under the old number, and accepted under a new one once recorded", () => {
    const old: Shapes = { "law-tree": { number: 1, shape: "{ a: string }" } };
    const added = (number: number): Shapes => ({ "law-tree": { number, shape: "{ a: string; b: string }" } });
    expect(problems(old, old)).toEqual([]);
    expect(problems(added(1), old)[0]).toContain("raise its number");
    expect(problems(added(2), old)[0]).toContain("not recorded");
    expect(problems(added(2), added(2))).toEqual([]);
  });
});
