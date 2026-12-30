// K-452: the drafting page shows bill text without the printer's line-end hyphens, keeps real
// hyphens and paragraph breaks, and still cites the printed page and line of every change.
//
// `k452-line-end-hyphens.json` holds three versions as the worker stores them (sections and the
// printed line table), made by `pdf_lines.extract_text` and `sections.split` from recorded PDFs in
// services/ingest/tests/fixtures: a Congress bill (GPO breaks words by syllable), a New York bill
// (the same), and a Washington session law (its line-end hyphens are all real compounds).
import { readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { describe, expect, it } from "vitest";
import { changeCount } from "@/lib/amend/diff";
import { amendmentLines, type BaseSection, type PrintedLine } from "@/lib/amend/language";
import { rebaseSection } from "@/lib/amend/rebase";
import { reflowBase, rejoin, sectionJoins, type LineSpan } from "@/lib/text/reflow";

type Fixture = {
  versions: {
    key: string;
    sections: { ordinal: number; heading: string; char_start: number; body: string }[];
    lines: [number, number, number, number][];
  }[];
};

const fixture = JSON.parse(
  readFileSync(fileURLToPath(new URL("./fixtures/k452-line-end-hyphens.json", import.meta.url)), "utf8"),
) as Fixture;

function raw(key: string): { sections: BaseSection[]; lines: PrintedLine[] } {
  const v = fixture.versions.find((x) => x.key === key)!;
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

/** A body built from printed lines the way pdf_lines.extract joins them, with its line table. */
function printed(lines: string[], start = 0): { body: string; lines: LineSpan[] } {
  let body = "";
  const spans: LineSpan[] = [];
  for (const text of lines) {
    const indented = text.startsWith("  ");
    const t = text.trim();
    if (body) body += indented ? "\n" : body.endsWith("-") ? "" : " ";
    spans.push({ charStart: start + body.length, charEnd: start + body.length + t.length });
    body += t;
  }
  return { body, lines: spans };
}

function clean(lines: string[]): string {
  const p = printed(lines);
  return rejoin(p.body, sectionJoins(p.body, 0, p.lines));
}

describe("cleaning line-end hyphens", () => {
  it("rejoins a word the printer broke at a line end", () => {
    expect(
      clean([
        "Sec. 2. Funds are au-",
        "thorized for this sec-",
        "tion of the act, as provided in this section, and as authorized.",
      ]),
    ).toBe("Sec. 2. Funds are authorized for this section of the act, as provided in this section, and as authorized.");
  });

  it("keeps a hyphen inside a line and a compound broken at a line end", () => {
    const text = clean([
      "Sec. 1. A self-insured employer, a low-",
      "income household, and a self-",
      "employed person of Puget-",
      "Sound in subsections 1-",
      "2 are covered.",
    ]);
    expect(text).toBe(
      "Sec. 1. A self-insured employer, a low-income household, and a self-employed person of Puget-Sound in subsections 1-2 are covered.",
    );
  });

  it("keeps the hyphen when the section writes the word with one", () => {
    expect(clean(["The trade-exposed facility and other trade-", "exposed facilities."])).toBe(
      "The trade-exposed facility and other trade-exposed facilities.",
    );
  });

  it("keeps the hyphen when in doubt and rejoins when the printer breaks words", () => {
    // No evidence either way: the hyphen stays.
    expect(clean(["The man-", "nerisms are listed."])).toBe("The man-nerisms are listed.");
    // The same words where another break in the section is plainly the printer's.
    expect(clean(["The man-", "nerisms and assist-", "ance are listed."])).toBe(
      "The mannerisms and assistance are listed.",
    );
  });

  it("takes out the space older text left after a line-end hyphen", () => {
    const p = { body: "the sec- tion and the low- income rate", lines: [] as LineSpan[] };
    p.lines = [
      { charStart: 0, charEnd: 8 },
      { charStart: 9, charEnd: 26 },
      { charStart: 27, charEnd: 38 },
    ];
    expect(rejoin(p.body, sectionJoins(p.body, 0, p.lines))).toBe("the section and the low-income rate");
  });

  it("takes out the newline text read line by line keeps after a line-end hyphen (K-458)", () => {
    // S. 3392 as stored: every printed line ends in a newline, "ac-" / "tivities" among them.
    const body = "such as river ac-\ntivities, mountain\nbiking, and an institu-\ntion of higher\nlearning for the\nDepart-\n(a) next";
    const lines: LineSpan[] = [];
    for (let at = 0; at <= body.length; ) {
      const end = body.indexOf("\n", at);
      const stop = end < 0 ? body.length : end;
      lines.push({ charStart: at, charEnd: stop });
      at = stop + 1;
    }
    // "-tion" is a suffix (rule 5), so the section breaks words and "ac-" / "tivities" joins too
    // (rule 7); "Depart-" before "(a)" keeps its newline, which may end a paragraph.
    expect(rejoin(body, sectionJoins(body, 0, lines))).toBe(
      "such as river activities, mountain\nbiking, and an institution of higher\nlearning for the\nDepart-\n(a) next",
    );
  });

  it("keeps a compound's hyphen and takes out the break after it (K-459)", () => {
    // S. 3392: "bed-and-" / "breakfast" read as a new paragraph, because the kept hyphen's rewrite
    // started inside the word and never matched.
    for (const sep of ["\n", " "]) {
      const body = `such as bed-and-${sep}breakfast inns, and the sec-${sep}tion`;
      const h = body.indexOf("-" + sep);
      const t = body.lastIndexOf("-" + sep);
      const lines: LineSpan[] = [
        { charStart: 0, charEnd: h + 1 },
        { charStart: h + 2, charEnd: t + 1 },
        { charStart: t + 2, charEnd: body.length },
      ];
      expect(rejoin(body, sectionJoins(body, 0, lines))).toBe("such as bed-and-breakfast inns, and the section");
    }
  });

  it("keeps paragraph and subsection breaks", () => {
    const text = clean([
      "  NEW SECTION. Sec. 4. (1) The depart-",
      "ment shall adopt rules.",
      "  (a) The department may",
      "act.",
      "  (2) Sec. 2. of this act applies.",
    ]);
    expect(text).toBe(
      "NEW SECTION. Sec. 4. (1) The department shall adopt rules.\n(a) The department may act.\n(2) Sec. 2. of this act applies.",
    );
  });

  it("is idempotent", () => {
    for (const v of fixture.versions) {
      const { sections, lines } = raw(v.key);
      for (const s of reflowBase(sections, lines).sections) {
        expect(rejoin(s.body, s.joins)).toBe(s.body);
        expect(rejoin(rejoin(sections.find((x) => x.id === s.id)!.body, s.joins), s.joins)).toBe(s.body);
      }
    }
  });

  it("cleans the recorded bills: syllable breaks go, Washington's compounds stay", () => {
    const body = (key: string) =>
      reflowBase(raw(key).sections, raw(key).lines)
        .sections.map((s) => s.body)
        .join("\n");
    const us = body("117hr9426ih");
    for (const w of ["assistance", "involving", "mannerisms", "costumes"]) expect(us).toContain(w);
    expect(us).not.toMatch(/assist-ance|involv-ing|man-nerisms|cos-tumes/);
    const ny = body("ny-S1234");
    for (const w of ["governor", "president", "thirtieth", "nineteen"]) expect(ny).toContain(w);
    expect(ny).not.toMatch(/gover-nor|pres-ident|thirti-eth|nine-teen|thir-tieth/);
    const wa = body("wa-6246");
    expect(wa).toBe(raw("wa-6246").sections.map((s) => s.body).join("\n"));
    expect(wa).toContain("emissions-intensive, trade-exposed");
  });

  it("moves the printed lines with the text", () => {
    const { sections, lines } = raw("117hr9426ih");
    const flowed = reflowBase(sections, lines);
    const s = flowed.sections[0]!;
    // Every printed line's text in the cleaned body is the printed line, its break hyphen aside.
    const at = (l: PrintedLine) => s.body.slice(l.charStart - s.charStart, l.charEnd - s.charStart);
    const before = (l: PrintedLine) => sections[0]!.body.slice(l.charStart - sections[0]!.charStart, l.charEnd - sections[0]!.charStart);
    const inside = flowed.lines.filter((l) => l.charStart >= s.charStart && l.charEnd <= s.charStart + s.body.length);
    expect(inside.length).toBeGreaterThan(5);
    inside.forEach((l) => {
      const i = flowed.lines.indexOf(l);
      expect(at(l)).toBe(before(lines[i]!).replace(/(\p{L})-$/u, "$1"));
    });
  });
});

describe("the draft on cleaned text", () => {
  it("counts no change in an untouched section, or in one saved from the stored text", () => {
    for (const v of fixture.versions) {
      const { sections, lines } = raw(v.key);
      const flowed = reflowBase(sections, lines);
      for (const s of flowed.sections) {
        const stored = sections.find((x) => x.id === s.id)!.body;
        expect(changeCount(s.body, s.body)).toBe(0);
        // A draft saved before K-452 holds the stored text; it opens as no change.
        expect(changeCount(s.body, rejoin(stored, s.joins))).toBe(0);
      }
      const old = Object.fromEntries(sections.map((s) => [s.id, s.body]));
      expect(amendmentLines(flowed.sections, flowed.lines, old)).toEqual([]);
    }
  });

  it("cites the same printed lines as the stored text did", () => {
    // Each edit, made once on the stored text (the path before K-452) and once on the cleaned
    // text, gives amendment lines on the same page and line, and the same words apart from the
    // break hyphen.
    const edits: [string, number, string, string][] = [
      ["117hr9426ih", 1, "foreign assist-ance to any", "foreign assist-ance to every"],
      ["117hr9426ih", 1, "demonstrations involv-ing drag", "demonstrations involv-ing costumed drag"],
      ["117hr9426ih", 1, "gendered man-nerisms or", "gendered man-nerisms and"],
      ["117hr9426ih", 1, "gendered cos-tumes.", "gendered cos-tumes or wigs."],
      ["ny-S1234", 1, "by the gover-nor with", "by the gover-nor alone with"],
      ["ny-S1234", 1, "be the pres-ident of", "be the acting pres-ident of"],
      ["wa-6246", 1, "emissions-intensive", "energy-intensive"],
    ];
    let hyphenated = 0;
    for (const [key, ordinal, find, replace] of edits) {
      const { sections, lines } = raw(key);
      const s = sections.find((x) => x.ordinal === ordinal)!;
      expect(s.body.includes(find)).toBe(true);
      const before = amendmentLines(sections, lines, { [s.id]: s.body.replace(find, replace) });
      const flowed = reflowBase(sections, lines);
      const c = flowed.sections.find((x) => x.id === s.id)!;
      const after = amendmentLines(flowed.sections, flowed.lines, {
        [s.id]: rejoin(s.body.replace(find, replace), c.joins),
      });
      expect(after.length).toBeGreaterThan(0);
      expect(after.map((l) => [l.page, l.line])).toEqual(before.map((l) => [l.page, l.line]));
      expect(after.map((l) => l.text)).toEqual(before.map((l) => rejoin(l.text, c.joins)));
      if (before.some((l) => /\p{L}-\p{L}/u.test(l.text)) && key !== "wa-6246") hyphenated++;
    }
    expect(hyphenated).toBeGreaterThan(2); // the anchors did cross line-end breaks
  });

  it("cites the line of the anchor's last letter across a cleaned break", () => {
    const p = printed(["  Sec. 1. Funds are au-", "thorized for the program as authorized by law."], 0);
    const lines: PrintedLine[] = p.lines.map((l, i) => ({ ...l, page: 1, line: i + 1 }));
    const flowed = reflowBase([{ id: "s", ordinal: 1, heading: "Sec. 1.", body: p.body, charStart: 0 }], lines);
    const s = flowed.sections[0]!;
    expect(s.body).toBe("Sec. 1. Funds are authorized for the program as authorized by law.");
    const out = amendmentLines(flowed.sections, flowed.lines, { s: s.body.replace("authorized for", "authorized under") });
    expect(out.map((l) => [l.page, l.line, l.text])).toEqual([
      [1, 2, 'On page 1, line 2, after "are authorized" strike "for" and insert "under"'],
    ]);
    const first = amendmentLines(flowed.sections, flowed.lines, { s: s.body.replace("Funds are", "Funds now are") });
    expect(first.map((l) => [l.line, l.text])).toEqual([[1, 'On page 1, line 1, after "1. Funds" insert "now"']]);
  });

  it("rebases on cleaned text with no change from the line breaks", () => {
    const { sections, lines } = raw("ny-S1234");
    const flowed = reflowBase(sections, lines).sections[0]!;
    const edited = rejoin(sections[0]!.body.replace("by the gover-nor with", "by the gover-nor alone with"), flowed.joins);
    const r = rebaseSection(flowed.body, edited, flowed.body);
    expect(r).toMatchObject({ applied: 1, unresolved: [] });
    expect(r.text).toBe(edited);
  });
});
