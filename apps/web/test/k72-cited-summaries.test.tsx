// K-72 (spec section 18 B11, design spec "Cited summary", decision 0251): each sentence of a cited
// summary ends with a line reference that opens the text page at the paragraph holding its lines;
// a Spanish version sits behind "En español" with the same references; a summary whose every
// sentence was dropped says "Not available" with the official text; a Spanish row is never shown
// as a summary of its own. Core rows are written as the superuser, standing in for the worker.
import { renderToStaticMarkup } from "react-dom/server";
import type { Client } from "pg";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import { BillText } from "@/components/BillText";
import { lineReference } from "@/components/CitedSummary";
import { plainSummaries } from "@/components/PlainSummary";
import { LengthPanel, summaryChoices } from "@/components/SummaryLengths";
import { billSummaries, billVersions, versionText, type Version } from "@/lib/data/versions";
import { admin, cleanup, makeCore, tag, type Core } from "./fixtures";

const t = tag();
let core: Core;
let c: Client;
const ids: Record<string, string> = {};

// The clean text: a title, then section 1 with two paragraphs.
const TITLE = "AN ACT Relating to eviction notices.";
const SEC1 = "Sec. 1. A landlord must serve notice by certified mail.\nThe notice must state the rent owed, up to $2,500.";
const TEXT = `${TITLE}\n${SEC1}`;
const SEC1_AT = TITLE.length + 1;
const PARA2_AT = SEC1_AT + SEC1.indexOf("\n") + 1;

const EN = ["Landlords must serve notice by certified mail.", "The notice states the rent owed, up to $2,500."];
const ES = ["Los arrendadores deben notificar por correo certificado.", "El aviso indica la renta adeudada, hasta $2,500."];

beforeAll(async () => {
  core = await makeCore(t);
  c = await admin();
  const bill = core.bills[0]!.id;
  for (const [i, label] of ["Original Bill", "Substitute"].entries()) {
    const r = await c.query<{ id: string }>(
      `insert into core.bill_versions (bill_id, source_version_key, version_label, ordinal, url, version_date,
                                       text_sha256, text_object_key, page_count)
       values ($1, $2, $3, $4, $5, $6, '\\x00', $7, 1) returning id`,
      [bill, `c-${t}-${i}`, label, 10 + i, `https://example.test/c${i}.pdf`, `2026-0${i + 1}-15`, `text/${t}-c${i}.txt`],
    );
    ids[label] = r.rows[0]!.id;
  }
  const v = ids["Original Bill"]!;
  await c.query(
    `insert into core.bill_version_sections (version_id, ordinal, heading, body, char_start, char_end)
     values ($1, 1, 'AN ACT', $2, 0, $3), ($1, 2, 'Sec. 1.', $4, $5, $6)`,
    [v, TITLE, TITLE.length, SEC1, SEC1_AT, TEXT.length],
  );
  // English and Spanish, cited; printed page 1, lines 2 and 3 are the section's two paragraphs.
  const saved = await c.query<{ id: string; language: string }>(
    `insert into core.summaries (version_id, style, language, cited, prompt_version, model, body, created_at)
     values ($1, 'plain', 'en', true, 'k72-v1', 'gemini-test', $2, '2026-02-01T18:00:00Z'),
            ($1, 'plain', 'es', true, 'k72-v1', 'gemini-test', $3, '2026-02-01T18:01:00Z'),
            ($4, 'plain', 'en', true, 'k72-v1', 'gemini-test', '', '2026-02-20T18:00:00Z'),
            ($4, 'plain', 'es', true, 'k72-v1', 'gemini-test', '', '2026-02-20T18:01:00Z')
     returning id, language`,
    [v, EN.join(" "), ES.join(" "), ids["Substitute"]],
  );
  const [en, es] = saved.rows;
  for (const [sid, bodies] of [
    [en!.id, EN],
    [es!.id, ES],
  ] as const) {
    await c.query(
      `insert into core.summary_sentences (summary_id, ordinal, body, first_line, last_line, page_start, line_start,
                                           page_end, line_end, char_start, char_end)
       values ($1, 1, $2, 2, 2, 1, 2, 1, 2, $4, $5), ($1, 2, $3, 3, 3, 1, 3, 1, 3, $6, $7)`,
      [sid, bodies[0], bodies[1], SEC1_AT, PARA2_AT - 1, PARA2_AT, TEXT.length],
    );
  }
});

afterAll(async () => {
  await c.query("delete from core.summaries where version_id = any($1)", [Object.values(ids)]);
  await c.end();
  await cleanup(t);
});

const reader = () => ({ client: c });

describe("cited summaries", () => {
  it("reads the English summary with its sentences, sections, and Spanish version", async () => {
    const all = await billSummaries(reader(), core.bills[0]!.id);
    // One plain summary per version: the Spanish rows ride on the English ones.
    expect(all.filter((s) => s.style === "plain")).toHaveLength(2);
    const s = plainSummaries(all).get(ids["Original Bill"]!)!;
    expect(s.body).toBe(EN.join(" "));
    expect(s.sentences!.map((x) => [x.body, x.heading, x.at, x.lineStart])).toEqual([
      [EN[0], "Sec. 1.", SEC1_AT, 2],
      [EN[1], "Sec. 1.", PARA2_AT, 3],
    ]);
    expect(s.spanish!.map((x) => [x.body, x.at])).toEqual([
      [ES[0], SEC1_AT],
      [ES[1], PARA2_AT],
    ]);
    expect(lineReference(s.sentences![0]!)).toBe("Sec. 1, line 2");
    expect(lineReference({ ...s.sentences![0]!, lineEnd: 9 })).toBe("Sec. 1, lines 2–9");
    expect(lineReference({ ...s.sentences![0]!, pageEnd: 2, lineEnd: 4 }, "es")).toBe("Sec. 1, página 1 línea 2 a página 2 línea 4");
  });

  it("links each sentence to the paragraph of the text that holds its lines", async () => {
    const bill = core.bills[0]!.id;
    const versions = await billVersions(reader(), bill);
    const v = versions.find((x) => x.label === "Original Bill") as Version;
    const summary = plainSummaries(await billSummaries(reader(), bill)).get(v.id)!;
    const text = await versionText(reader(), bill, v.id);
    const html = renderToStaticMarkup(<BillText versions={versions} version={v} text={text} summary={summary} />);
    // Every reference opens an anchor the text carries, at the cited paragraph.
    for (const at of [SEC1_AT, PARA2_AT]) {
      expect(html).toContain(`href="#at-${at}"`);
      expect(html).toContain(`id="at-${at}"`);
    }
    expect(html).toMatch(new RegExp(`id="at-${PARA2_AT}">The notice must state the rent owed`));
    expect(html).toContain("(Sec. 1, line 3)");
    // The Spanish switch, with the same references.
    expect(html).toContain('<details class="cited-es" lang="es"><summary>En español</summary>');
    expect(html).toContain(ES[1]);
    expect(html).toContain("(Sec. 1, línea 3)");
  });

  it("on the bill page, opens the text page on the summarized version", async () => {
    const bill = core.bills[0]!.id;
    const versions = await billVersions(reader(), bill);
    const v = versions.find((x) => x.label === "Original Bill") as Version;
    const picked = summaryChoices(versions.filter((x) => x.id === v.id), await billSummaries(reader(), bill), [])!;
    const html = renderToStaticMarkup(
      <LengthPanel choice={picked.choices[0]!} version={v} textHref={`/bills/wa/2027-28/x/text?version=${v.id}`} />,
    );
    expect(html).toContain(`href="/bills/wa/2027-28/x/text?version=${v.id}#at-${PARA2_AT}"`);
  });

  it("says Not available, with the official text, when every sentence was dropped", async () => {
    const bill = core.bills[0]!.id;
    const versions = await billVersions(reader(), bill);
    const v = versions.find((x) => x.label === "Substitute") as Version;
    const summary = plainSummaries(await billSummaries(reader(), bill)).get(v.id)!;
    expect(summary.sentences).toEqual([]);
    const html = renderToStaticMarkup(<BillText versions={versions} version={v} text={null} summary={summary} />);
    expect(html).toContain("Not available.");
    expect(html).toContain('<a href="https://example.test/c1.pdf">Read the official text</a>');
    expect(html).not.toContain("En español");
  });
});
