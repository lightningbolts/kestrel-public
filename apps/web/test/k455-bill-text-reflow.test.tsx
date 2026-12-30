// K-455 (decision 0513): the public bill text page, the version comparison, and search passages
// show the bill text without the printer's line-end hyphens, cleaned on read the way the drafting
// page cleans it (lib/text/reflow.ts, K-452). The stored rows never change. A Congress-style broken
// word is joined, a Washington-style compound at a line end keeps its hyphen, paragraph anchors
// and search marks stay on the right characters, and a hyphen alone is never a change. Core rows
// are written as the superuser, standing in for the worker.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { BillText, paragraphs } from "@/components/BillText";
import { billVersions, versionDiff, versionText, type Hunk } from "@/lib/data/versions";
import { START, STOP, textPassages } from "@/lib/data/textSearch";
import { cleanHunks, cleanMarked, mergeJoins, storedOffset } from "@/lib/text/reflowView";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
const ids: Record<string, string> = {};

/** Printed lines joined as pdf_lines.extract joins them: no space after a line-end hyphen. */
function printed(lines: string[], at = 0) {
  let text = "";
  const starts: number[] = [];
  const ends: number[] = [];
  lines.forEach((l, i) => {
    if (i > 0 && !lines[i - 1]!.endsWith("-")) text += " ";
    starts.push(at + text.length);
    text += l;
    ends.push(at + text.length);
  });
  return { text, starts, ends };
}

// Congress: words broken by syllable at a line end, in two paragraphs of one section.
const US_LINES = [
  "SEC. 2. The House of Representa-",
  "tives shall regulate commerce with foreign nations, for the appropria-",
  "tions bill.",
];
const US = printed(US_LINES);
const US_PARA2 = "\nThe Senate shall concur in the authoriza-";
const US_TAIL = "tion of funds.";
const US_STORED = `${US.text}${US_PARA2}${US_TAIL}`;
const US_CLEAN =
  "SEC. 2. The House of Representatives shall regulate commerce with foreign nations, for the appropriations bill.\n" +
  "The Senate shall concur in the authorization of funds.";

// Washington: a real compound broken at a line end keeps its hyphen.
const WA_LINES = ["Sec. 1. The department shall provide assistance to low-", "income households."];
const WA = printed(WA_LINES);

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  const bill = core.bills[0]!.id;
  for (const [i, label] of ["Introduced", "Reported", "Washington"].entries()) {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date,
                                       text_sha256, text_object_key, page_count)
       values ($1, $2, $3, $4, $5, $6, '\\x00', $7, 1) returning id`,
      [bill, `r-${t}-${i}`, label, 10 + i, `https://example.test/r${i}.pdf`, `2026-0${i + 1}-15`, `text/${t}-r${i}.txt`],
    );
    ids[label] = r.rows[0]!.id;
  }
  // Introduced: the Congress section, with its printed lines.
  const para2 = printed([US_PARA2.slice(1), US_TAIL], US.text.length + 1);
  expect(US_STORED.slice(para2.starts[0]!, para2.ends[1]!)).toBe(US_PARA2.slice(1) + US_TAIL);
  await c.query(
    `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
     values ($1, 1, 'SEC. 2.', $2, 0, $3)`,
    [ids.Introduced, US_STORED, US_STORED.length],
  );
  await c.query(
    `insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
     values ($1, $2, $3, $4, $5)`,
    [ids.Introduced, [1, 1, 1, 1, 1], [1, 2, 3, 4, 5], [...US.starts, ...para2.starts], [...US.ends, ...para2.ends]],
  );
  // Reported: the same section reprinted with no broken words, and one real change.
  const reported = US_CLEAN.replace("foreign", "domestic").replace("bill.", "act.");
  await c.query(
    `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
     values ($1, 1, 'SEC. 2.', $2, 0, $3)`,
    [ids.Reported, reported, reported.length],
  );
  // Washington: one section with its printed lines.
  await c.query(
    `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
     values ($1, 1, 'Sec. 1.', $2, 0, $3)`,
    [ids.Washington, WA.text, WA.text.length],
  );
  await c.query(
    `insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
     values ($1, $2, $3, $4, $5)`,
    [ids.Washington, [1, 1], [1, 2], WA.starts, WA.ends],
  );
  // The worker's stored diff of the stored texts (kestrel_ingest.text.diff): one change is only a
  // printer's hyphen, one is real, and one mixes the two.
  const hunks: Hunk[] = [
    {
      segments: [["=", "SEC. 2. The House of "], ["-", "Representa-tives"], ["+", "Representatives"], ["=", " shall regulate"]],
      old_at: [1, 1],
      new_at: [1, 1],
    },
    {
      segments: [["=", "commerce with "], ["-", "foreign"], ["+", "domestic"], ["=", " nations, for the "]],
      old_at: [1, 2],
      new_at: [1, 1],
    },
    { segments: [["=", "for the "], ["-", "appropria-tions bill"], ["+", "appropriations act"], ["=", "."]], old_at: [1, 2], new_at: [1, 1] },
  ];
  // Words as the worker counts them (\w+): added 1 + 1 + 2, removed 2 + 1 + 3.
  await c.query(
    `insert into core.bill_version_diffs (from_version_id, to_version_id, diff_version, words_added, words_removed, hunks)
     values ($1, $2, 'k12-v2', 4, 6, $3)`,
    [ids.Introduced, ids.Reported, JSON.stringify(hunks)],
  );
});

afterAll(async () => {
  await c.end();
  await cleanup(t);
});

const reader = () => ({ client: c });

describe("bill text page", () => {
  it("prints a Congress section with its broken words joined, and the stored row unchanged", async () => {
    const bill = core.bills[0]!.id;
    const text = (await versionText(reader(), bill, ids.Introduced!))!;
    expect(text.sections.map((s) => s.body)).toEqual([US_CLEAN]);
    // The limit and the count of characters shown are the stored text's.
    expect(text.shownChars).toBe(US_STORED.length);
    expect(text.totalChars).toBe(US_STORED.length);
    const versions = await billVersions(reader(), bill);
    const html = renderToStaticMarkup(
      <BillText versions={versions} version={versions.find((v) => v.id === ids.Introduced)!} text={text} />,
    );
    expect(html).toContain("The House of Representatives shall regulate");
    expect(html).toContain("authorization of funds");
    expect(html).not.toContain("Representa-tives");
    const stored = await c.query("select body from core.bill_version_sections where version_id = $1", [ids.Introduced]);
    expect(stored.rows[0].body).toBe(US_STORED);
  });

  it("keeps each paragraph's anchor at its offset in the stored text", async () => {
    const text = (await versionText(reader(), core.bills[0]!.id, ids.Introduced!))!;
    const s = text.sections[0]!;
    const paras = paragraphs(s.body, s.charStart, s.removed);
    // The second paragraph starts after two removed hyphens; its anchor is the stored offset the
    // cited summaries link to (K-72).
    expect(paras.map(([, at]) => at)).toEqual([0, US.text.length + 1]);
    expect(US_STORED.slice(paras[1]![1])).toBe(US_PARA2.slice(1) + US_TAIL);
    const html = renderToStaticMarkup(
      <BillText versions={[]} version={(await billVersions(reader(), core.bills[0]!.id))[0]!} text={text} />,
    );
    expect(html).toContain(`id="at-${US.text.length + 1}"`);
  });

  it("keeps a Washington compound's hyphen at a line end", async () => {
    const text = (await versionText(reader(), core.bills[0]!.id, ids.Washington!))!;
    expect(text.sections[0]!.body).toBe("Sec. 1. The department shall provide assistance to low-income households.");
    expect(text.sections[0]!.removed).toBeUndefined();
  });

  it("cuts a long version at a stored paragraph break, counting stored characters", async () => {
    const limit = US.text.length + 5;
    const text = (await versionText(reader(), core.bills[0]!.id, ids.Introduced!, limit))!;
    expect(text.sections[0]!.body).toBe(US_CLEAN.slice(0, US_CLEAN.indexOf("\n")));
    expect(text.shownChars).toBe(US.text.length);
  });
});

describe("version comparison", () => {
  it("drops a change that is only a printer's hyphen and trims one that mixes it in", async () => {
    const diff = (await versionDiff(reader(), core.bills[0]!.id, ids.Introduced!, ids.Reported!))!;
    expect(diff.hunks.map((h) => h.segments)).toEqual([
      [["=", "commerce with "], ["-", "foreign"], ["+", "domestic"], ["=", " nations, for the "]],
      [["=", "for the appropriations "], ["-", "bill"], ["+", "act"], ["=", "."]],
    ]);
    expect([diff.wordsAdded, diff.wordsRemoved]).toEqual([2, 2]);
  });

  it("keeps a hyphen one section joins and another keeps", () => {
    const joins = mergeJoins([
      { body: "low-income", joins: [] },
      { body: "x", joins: [{ from: "low-income", to: "lowincome" }] },
      { body: "y", joins: [{ from: "assist-ance", to: "assistance" }] },
    ]);
    expect(joins).toEqual([{ from: "assist-ance", to: "assistance" }]);
  });

  it("leaves a change cleaning does not touch as the worker stored it", () => {
    const h: Hunk = { segments: [["=", "a "], ["-", "b"], ["+", "c"], ["-", "d"]], old_at: null, new_at: null };
    expect(cleanHunks([h], [{ from: "x-y", to: "xy" }], []).hunks).toEqual([h]);
  });
});

describe("search passages", () => {
  it("lands a match after a removed hyphen on its own word", async () => {
    const passages = await textPassages(reader(), "regulate commerce", [
      { versionId: ids.Introduced!, charStart: 0, charEnd: US_STORED.length },
    ]);
    const p = passages.get(ids.Introduced!)!;
    expect(p.text).toContain("Representatives");
    expect(p.text).not.toContain("Representa-tives");
    const marked = [...p.text.matchAll(new RegExp(`${START}([^${STOP}]*)${STOP}`, "g"))].map((m) => m[1]);
    expect(marked).toEqual(["regulate", "commerce"]);
  });

  it("moves a mark inside a joined word with the characters it marked", () => {
    const joins = [{ from: "Representa-tives", to: "Representatives" }];
    expect(cleanMarked(`House of Representa-${START}tives${STOP} shall`, joins, START + STOP)).toBe(
      `House of Representa${START}tives${STOP} shall`,
    );
    expect(cleanMarked(`Representa-tives ${START}shall${STOP}`, joins, START + STOP)).toBe(
      `Representatives ${START}shall${STOP}`,
    );
    expect(storedOffset([10], 10)).toBe(11);
    expect(storedOffset([10], 9)).toBe(9);
  });
});

describe("read cost", () => {
  it("reads only the lines that end in a hyphen, and stays fast on a 200,000-character version", async () => {
    // About 3,000 printed lines in 300 sections, a broken word every eighth line.
    const sections: { body: string; start: number }[] = [];
    const starts: number[] = [];
    const ends: number[] = [];
    let at = 0;
    for (let s = 0; s < 300; s++) {
      const lines: string[] = [];
      for (let l = 0; l < 10; l++) {
        const n = s * 10 + l;
        lines.push(n % 8 === 7 && l < 9 ? `(${n}) the Secretary shall make an appropria-` : `tions to carry out paragraph ${n} of this section, and`);
      }
      const p = printed(lines, at);
      sections.push({ body: p.text, start: at });
      starts.push(...p.starts);
      ends.push(...p.ends);
      at += p.text.length + 1;
    }
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, text_sha256, text_object_key)
       values ($1, $2, 'Large', 20, 'https://example.test/large.pdf', '\\x00', 'text/large') returning id`,
      [core.bills[0]!.id, `r-${t}-large`],
    );
    const v = r.rows[0]!.id;
    await c.query(
      `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
       select $1, o::smallint, 'SEC. ' || o, b, s, s + length(b) from unnest($2::text[], $3::int[]) with ordinality u(b, s, o)`,
      [v, sections.map((s) => s.body), sections.map((s) => s.start)],
    );
    await c.query(
      `insert into core.bill_version_line_maps (version_id, pages, lines, char_starts, char_ends)
       values ($1, $2, $3, $4, $5)`,
      [v, starts.map((_, i) => 1 + Math.floor(i / 25)), starts.map((_, i) => 1 + (i % 25)), starts, ends],
    );
    const time = async () => {
      const t0 = performance.now();
      const text = await versionText(reader(), core.bills[0]!.id, v);
      return { ms: performance.now() - t0, text: text! };
    };
    await time(); // warm
    const runs = [await time(), await time(), await time()];
    const ms = Math.min(...runs.map((x) => x.ms));
    const body = runs[0]!.text.sections.map((s) => s.body).join("\n");
    expect(body.includes("appropria-")).toBe(false);
    expect(body).toContain("appropriations to carry out");
    // The line rows read: one per broken word (and per hyphen), not one per printed line.
    const read = await c.query<{ n: string }>(
      `select count(*) as n from core.bill_version_lines l where l.version_id = $1
          and l.char_end - 1 = any(select s.char_start + p - 1 from core.bill_version_sections s,
                                          generate_series(1, length(s.body)) p
                                    where s.version_id = $1 and substr(s.body, p, 1) = '-')`,
      [v],
    );
    expect(Number(read.rows[0]!.n)).toBeLessThan(starts.length / 5);
    // The stored read alone, for comparison.
    const t1 = performance.now();
    await c.query(`select body, char_start from core.bill_version_sections where version_id = $1 order by ordinal`, [v]);
    const plain = performance.now() - t1;
    // Measured locally: see decision 0513. A generous ceiling, so a slow machine does not fail it.
    console.log(
      `k455 versionText on ${at} characters, ${starts.length} lines, ${read.rows[0]!.n} line rows read: ` +
        `${ms.toFixed(1)} ms (stored read alone ${plain.toFixed(1)} ms)`,
    );
    expect(ms).toBeLessThan(1500);
  });
});
