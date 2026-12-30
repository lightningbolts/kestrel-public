// K-17 Done when: the generated amendment lines for a test draft match the page and line numbers
// in the printed bill.
//
// The drafts edit HB 1128 (2025-26) as the worker stores it: each version's sections and printed
// line table come from `bases.json`, which services/ingest/tests/text/test_sections.py keeps
// equal to what the worker computes from the recorded PDFs. The expected lines live in
// `amendment_cases.json`; the same Python test checks every cited page and line against the
// printed PDF itself, through pypdf's plain text mode, so the numbers here are the printed ones.
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { changes, diff, tokens } from "@/lib/amend/diff";
import { amendmentLines, type BaseSection, type PrintedLine } from "@/lib/amend/language";
import { rebaseSection } from "@/lib/amend/rebase";

const DIR = "../../../services/ingest/tests/fixtures/wa_text/2025-26/1128/";

function load<T>(name: string): T {
  return JSON.parse(readFileSync(fileURLToPath(new URL(DIR + name, import.meta.url)), "utf8")) as T;
}

type Bases = {
  versions: {
    key: string;
    sections: { ordinal: number; heading: string; char_start: number; body: string }[];
    lines: [number, number, number, number][];
  }[];
};
type Cases = {
  cases: {
    name: string;
    version: string;
    section: number;
    find: string;
    replace: string;
    expected: { text: string; page: number; line: number }[];
  }[];
};

const bases = load<Bases>("bases.json");
const { cases } = load<Cases>("amendment_cases.json");

function base(key: string): { sections: BaseSection[]; lines: PrintedLine[] } {
  const v = bases.versions.find((x) => x.key === key)!;
  return {
    sections: v.sections.map((s) => ({
      id: `${key}#${s.ordinal}`,
      ordinal: s.ordinal,
      heading: s.heading,
      body: s.body,
      charStart: s.char_start,
    })),
    lines: v.lines.map(([page, line, charStart, charEnd]) => ({ page, line, charStart, charEnd })),
  };
}

function edit(sections: BaseSection[], ordinal: number, find: string, replace: string, into: Record<string, string>) {
  const s = sections.find((x) => x.ordinal === ordinal)!;
  const current = into[s.id] ?? s.body;
  expect(current.split(find)).toHaveLength(2);
  into[s.id] = current.replace(find, replace);
}

describe("amendment lines for HB 1128", () => {
  it.each(cases.map((c) => [c.name, c] as const))("%s", (_name, c) => {
    const { sections, lines } = base(c.version);
    const edited: Record<string, string> = {};
    edit(sections, c.section, c.find, c.replace, edited);
    const out = amendmentLines(sections, lines, edited);
    expect(out.map((l) => l.text)).toEqual(c.expected.map((e) => e.text));
    expect(out.map((l) => [l.page, l.line])).toEqual(c.expected.map((e) => [e.page, e.line]));
  });

  it("writes one draft's lines in bill order, one per change", () => {
    // Every second substitute case at once, in one draft. Cases that touch the same text
    // (the two long strikes in subsection (2) and (3), and the hearing strike) still apply,
    // because each find is unique in the section as edited so far.
    const { sections, lines } = base("1128-S2");
    const mine = cases.filter((c) => c.version === "1128-S2");
    const edited: Record<string, string> = {};
    for (const c of mine) edit(sections, c.section, c.find, c.replace, edited);
    const out = amendmentLines(sections, lines, edited);
    const expected = mine.flatMap((c) => c.expected);
    const order = (e: { page: number; line: number }) => e.page * 1000 + e.line;
    expect(out.map((l) => l.text).sort()).toEqual(expected.map((e) => e.text).sort());
    // Bill order: page and line never go backwards within a section, and sections go in order.
    const keys = out.map((l) => [sections.find((s) => s.id === l.sectionId)!.ordinal, order(l)] as const);
    expect(keys).toEqual([...keys].sort((a, b) => a[0] - b[0] || a[1] - b[1]));
  });

  it("ignores changes in spacing and line breaks inside a paragraph", () => {
    const { sections, lines } = base("1128-S2");
    const s = sections.find((x) => x.ordinal === 3)!;
    const edited = { [s.id]: s.body.replace("small business of 15", "small  business of\t15") };
    expect(amendmentLines(sections, lines, edited)).toEqual([]);
  });

  it("joins changes that only whitespace separates", () => {
    const a = "no employer with fewer than 10 employees until 2030 may";
    const b = "no employer with fewer than 25 workers through 2032 may";
    expect(changes(a, b)).toEqual([
      { start: 28, end: 51, deleted: "10 employees until 2030", inserted: "25 workers through 2032" },
    ]);
  });

  it("diffs long sections with Myers and gets the same changes as the table", () => {
    // Above 2,000 tokens a side the diff switches algorithms; both give a shortest edit script.
    const { sections } = base("1128-S2");
    const body = sections.map((s) => s.body).join("\n");
    const long = Array.from({ length: 4 }, () => body).join("\n");
    expect(tokens(long).length).toBeGreaterThan(4000);
    const edited = long
      .replace("affirmative vote of six", "affirmative vote of seven")
      .replace(/workforce standards board/g, (m, at: number) => (at > long.length / 2 ? "workforce council" : m));
    const segs = diff(long, edited);
    expect(segs.filter(([op]) => op !== "+").map(([, t]) => t).join("").replace(/\s+/g, " ")).toBe(
      long.replace(/\s+/g, " "),
    );
    expect(segs.filter(([op]) => op !== "-").map(([, t]) => t).join("")).toBe(edited);
    const found = changes(long, edited);
    expect(found[0]).toMatchObject({ deleted: "six", inserted: "seven" });
    expect(found.slice(1).every((c) => c.deleted === "standards board" && c.inserted === "council")).toBe(true);
    expect(found.length).toBeGreaterThan(2);
  });

  it("strikes whole words and whole bracketed numbers", () => {
    expect(changes("under subsection (10) of", "under subsection (25) of")).toEqual([
      { start: 17, end: 21, deleted: "(10)", inserted: "(25)" },
    ]);
    expect(changes("the employee shall", "the employees shall")).toEqual([
      { start: 4, end: 12, deleted: "employee", inserted: "employees" },
    ]);
  });
});

describe("rebasing a draft onto a new version", () => {
  it("replays changes that still apply and lists the ones that do not", () => {
    // A change drafted on the substitute, replayed onto the second substitute. Section 3 of
    // both creates the board; the six-member vote survives, and the hearing text was rewritten.
    const sub = base("1128-S").sections.find((s) => s.ordinal === 3)!;
    const next = base("1128-S2").sections.find((s) => s.ordinal === 3)!;
    let edited = sub.body.replace("affirmative vote of six board", "affirmative vote of seven board");
    edited = edited.replace("hold public hearings", "hold open public hearings");
    const result = rebaseSection(sub.body, edited, next.body);
    expect(result.applied).toBe(2);
    expect(result.text).toContain("affirmative vote of seven board");
    expect(result.text).toContain("hold open public hearings");
    expect(result.unresolved).toEqual([]);

    const gone = sub.body.replace(/\(6\) The affirmative vote[^\n]*/, "(6) Struck.");
    const missing = rebaseSection(sub.body, gone, "A different section entirely.");
    expect(missing.applied).toBe(0);
    expect(missing.unresolved).toHaveLength(1);
    expect(missing.text).toBe("A different section entirely.");
  });
});
